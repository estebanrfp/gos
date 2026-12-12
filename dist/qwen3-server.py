"""
Qwen3 Voice Server — TTS (voice cloning) + ASR (speech recognition).
Runs on port 8890. OpenAI-compatible endpoints.
TTS: Streams PCM chunks as generated. Pre-caches voice references.
ASR: OpenAI-compatible /v1/audio/transcriptions endpoint.
"""

import os, io, time, warnings, asyncio, threading, queue
os.environ["TOKENIZERS_PARALLELISM"] = "false"
warnings.filterwarnings("ignore")

from fastapi import FastAPI, Request, UploadFile, File, Form
from fastapi.responses import StreamingResponse, JSONResponse
import uvicorn
import numpy as np

MODEL = None
ASR_MODEL = None
# One model per job, both Qwen3 1.7B — see REQUIRED_MLX_MODELS in local.js.

# Two MLX generations touching the Metal device at once segfault the process in
# mlx::core::metal::Device::end_encoding — reproduced three times, always the
# same stack, always with a second generation in flight. It kills the reply
# mid-sentence and costs ~10s to the auto-restart, so the device gets a lock.
#
# It is NOT held by the streaming endpoint's generator. That was tried and
# deadlocked: a barge-in abandons the generator mid-yield, still holding the
# lock, and every request after it waits forever. Generation runs in a worker
# thread that always reaches its release, and the generator only drains the
# queue it fills — so an abandoned client can no longer strand the device.
MLX_LOCK = threading.Lock()
MODEL_PATH = os.environ.get("QWEN3_TTS_MODEL", os.path.expanduser("~/.genos/models/Qwen3-TTS-12Hz-1.7B-Base-8bit"))
ASR_MODEL_PATH = os.environ.get("QWEN3_ASR_MODEL", os.path.expanduser("~/.genos/models/Qwen3-ASR-1.7B-8bit"))
VOICES_DIR = os.environ.get("QWEN3_TTS_VOICES", "voices")

# Pre-cached voice data: { name: { wav_path, ref_text } }
VOICE_CACHE = {}

app = FastAPI(title="Qwen3-TTS Server")


@app.on_event("startup")
async def load():
    global MODEL, ASR_MODEL
    from mlx_audio.tts.utils import load_model
    print(f"[qwen3-tts] Loading TTS: {MODEL_PATH}")
    t0 = time.time()
    MODEL = load_model(MODEL_PATH)
    print(f"[qwen3-tts] TTS loaded in {time.time()-t0:.1f}s")

    if os.path.isdir(ASR_MODEL_PATH):
        from mlx_audio.stt.utils import load_model as load_stt
        print(f"[qwen3-asr] Loading ASR: {ASR_MODEL_PATH}")
        t1 = time.time()
        ASR_MODEL = load_stt(ASR_MODEL_PATH)
        print(f"[qwen3-asr] ASR loaded in {time.time()-t1:.1f}s")
    else:
        print(f"[qwen3-asr] ASR model not found at {ASR_MODEL_PATH}, skipping")

    # Pre-cache all voice references
    if os.path.isdir(VOICES_DIR):
        for f in os.listdir(VOICES_DIR):
            if not f.endswith(".wav"):
                continue
            name = f.replace(".wav", "")
            wav_path = os.path.join(VOICES_DIR, f)
            txt_path = os.path.join(VOICES_DIR, f"{name}.txt")
            ref_text = "."
            if os.path.exists(txt_path):
                with open(txt_path, "r") as tf:
                    ref_text = tf.read().strip() or "."
            VOICE_CACHE[name] = {"wav_path": wav_path, "ref_text": ref_text}
            print(f"[qwen3-tts] cached voice: {name}")
    print(f"[qwen3-tts] {len(VOICE_CACHE)} voices cached")

    # Warm-up: generate once and throw it away. Loading the model is not the
    # whole cost — the Metal kernels compile on the FIRST generation and stay
    # cached for the life of the process, so without this the operator's first
    # sentence pays for it. Measured over 562 live syntheses: 205ms median,
    # but up to 1940ms on the first one after a boot, which is exactly the turn
    # that feels worst. A second here spares that.
    seed = VOICE_CACHE.get(os.environ.get("QWEN3_TTS_WARM_VOICE", "nyx")) or next(iter(VOICE_CACHE.values()), None)
    if MODEL and seed:
        t0 = time.time()
        try:
            # A realistic-length sentence, not a single word: some kernels are
            # compiled per sequence shape, so warming on "Hola." left the first
            # real request paying 632ms of the ~205ms steady state.
            for _ in MODEL.generate(text="Hola, ¿qué tal? Vamos a ver qué tal suena esto hoy.",
                                    voice="af_heart", ref_audio=seed["wav_path"],
                                    ref_text=seed["ref_text"], speed=1.0, stream=True,
                                    streaming_interval=0.20, verbose=False):
                pass
            print(f"[qwen3-tts] warm-up in {time.time()-t0:.1f}s — Metal kernels compiled")
        except Exception as e:
            print(f"[qwen3-tts] warm-up skipped: {e}")

    if ASR_MODEL:
        # Same reasoning for speech-in: the first transcription would otherwise
        # pay the compile, and it sits on the critical path of a SIP turn.
        import tempfile, wave
        t0 = time.time()
        try:
            from mlx_audio.stt.generate import generate_transcription
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                with wave.open(tmp.name, "wb") as w:
                    w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
                    w.writeframes(b"\x00\x00" * 16000)
            generate_transcription(model=ASR_MODEL, audio=tmp.name, verbose=False)
            os.unlink(tmp.name)
            print(f"[qwen3-asr] warm-up in {time.time()-t0:.1f}s")
        except Exception as e:
            print(f"[qwen3-asr] warm-up skipped: {e}")

@app.get("/v1/audio/voices")
async def list_voices():
    return {"voices": sorted(VOICE_CACHE.keys())}

@app.post("/reload")
async def reload_voices():
    """Re-scan VOICES_DIR into VOICE_CACHE — no model reload. Lets the voice
    editor add/remove seeds without restarting the server."""
    if not os.path.isdir(VOICES_DIR):
        return JSONResponse({"error": f"voices dir not found: {VOICES_DIR}"}, status_code=404)
    fresh = {}
    for f in os.listdir(VOICES_DIR):
        if not f.endswith(".wav"):
            continue
        name = f[:-4]
        txt_path = os.path.join(VOICES_DIR, f"{name}.txt")
        ref_text = "."
        if os.path.exists(txt_path):
            with open(txt_path, "r") as tf:
                ref_text = tf.read().strip() or "."
        fresh[name] = {"wav_path": os.path.join(VOICES_DIR, f), "ref_text": ref_text}
    VOICE_CACHE.clear()
    VOICE_CACHE.update(fresh)
    print(f"[qwen3-tts] reloaded {len(VOICE_CACHE)} voices")
    return {"ok": True, "cached": len(VOICE_CACHE)}

@app.post("/v1/audio/speech")
async def speech(request: Request):
    """OpenAI-compatible TTS with real streaming voice cloning."""
    import mlx.core as mx

    body = await request.json()
    text = body.get("input", "")
    voice = body.get("voice", "reference")
    response_format = body.get("response_format", "wav")
    speed = body.get("speed", 1.0)

    if not text.strip():
        # Diagnostic: log what was actually received so we can trace empty-input bugs
        sample = repr(text[:200]) if text else "<empty>"
        print(f"[qwen3-tts] 400 rejected · voice={voice!r} len={len(text)} content={sample}")
        return JSONResponse({"error": "No input text"}, status_code=400)

    cached = VOICE_CACHE.get(voice)
    # Emotional seeds are optional per voice: nyx_sad missing → base nyx serves.
    # Agents without variants keep working untouched.
    if not cached and "_" in voice:
        base = voice.rsplit("_", 1)[0]
        cached = VOICE_CACHE.get(base)
        if cached:
            print(f"[qwen3-tts] voice {voice!r} not cached, falling back to {base!r}")
            voice = base
    if not cached:
        print(f"[qwen3-tts] 404 voice not found · voice={voice!r} available={sorted(VOICE_CACHE.keys())}")
        return JSONResponse({"error": f"Voice '{voice}' not found"}, status_code=404)

    t0 = time.time()

    if response_format == "pcm":
        # Real streaming — yield PCM chunks as model generates them
        chunks = queue.Queue()          # unbounded: a whole reply is <1 MB, and a
                                        # bounded one could block the producer
                                        # while it holds the lock — the very
                                        # thing this design exists to prevent.
        state = {"samples": 0, "done": False}

        def produce():
            try:
                with MLX_LOCK:
                    results = MODEL.generate(
                        text=text, voice="af_heart",
                        ref_audio=cached["wav_path"], ref_text=cached["ref_text"],
                        speed=speed, stream=True, streaming_interval=0.20,
                        verbose=False
                    )
                    for result in results:
                        if state["done"]:       # client gone — stop early, free the device
                            break
                        audio = result.audio if hasattr(result, 'audio') else result
                        if audio is None:
                            continue
                        if isinstance(audio, mx.array):
                            samples = np.array(audio.tolist(), dtype=np.float32).flatten()
                        else:
                            samples = np.array(audio, dtype=np.float32).flatten()
                        pcm16 = (np.clip(samples, -1, 1) * 32767).astype(np.int16)
                        state["samples"] += len(pcm16)
                        chunks.put(pcm16.tobytes())
            except Exception as e:
                print(f"[qwen3-tts] stream error: {e}")
            finally:
                chunks.put(None)

        threading.Thread(target=produce, daemon=True).start()

        def pcm_stream():
            try:
                while True:
                    chunk = chunks.get()
                    if chunk is None:
                        break
                    yield chunk
            finally:
                state["done"] = True
                elapsed = time.time() - t0
                print(f"[qwen3-tts] '{voice}' {len(text)} chars → {state['samples']} samples in {elapsed:.1f}s")

        return StreamingResponse(pcm_stream(), media_type="audio/pcm")
    else:
        # Non-streaming WAV
        from mlx_audio.tts.generate import generate_audio
        import shutil
        temp_dir = f"temp_{int(time.time() * 1000)}"
        try:
            with MLX_LOCK:
                generate_audio(
                    model=MODEL, text=text,
                    ref_audio=cached["wav_path"], ref_text=cached["ref_text"],
                    speed=speed, output_path=temp_dir, verbose=False
                )
            output_file = os.path.join(temp_dir, "audio_000.wav")
            if not os.path.exists(output_file):
                return JSONResponse({"error": "Generation failed"}, status_code=500)
            with open(output_file, "rb") as f:
                audio_data = f.read()
            shutil.rmtree(temp_dir, ignore_errors=True)
            elapsed = time.time() - t0
            print(f"[qwen3-tts] '{voice}' {len(text)} chars → {len(audio_data)} bytes in {elapsed:.1f}s")
            return StreamingResponse(io.BytesIO(audio_data), media_type="audio/wav")
        except Exception as e:
            if os.path.exists(temp_dir):
                shutil.rmtree(temp_dir, ignore_errors=True)
            return JSONResponse({"error": str(e)}, status_code=500)

@app.post("/v1/audio/transcriptions")
async def transcriptions(file: UploadFile = File(...), model: str = Form("qwen3-asr"), language: str = Form(None)):
    """OpenAI-compatible STT endpoint — Whisper drop-in replacement."""
    if not ASR_MODEL:
        return JSONResponse({"error": "ASR model not loaded"}, status_code=503)

    from mlx_audio.stt.generate import generate_transcription
    import tempfile, shutil

    t0 = time.time()
    # Save uploaded audio to temp file
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    try:
        content = await file.read()
        tmp.write(content)
        tmp.close()

        # Off the event loop: generate_transcription blocks, and while it ran
        # inline nothing else on this server could be served.
        def run():
            with MLX_LOCK:
                return generate_transcription(model=ASR_MODEL, audio=tmp.name, verbose=False)
        result = await asyncio.to_thread(run)
        elapsed = time.time() - t0

        # Extract text from result
        text = ""
        if isinstance(result, str):
            text = result
        elif isinstance(result, dict):
            text = result.get("text", "")
        elif hasattr(result, 'text'):
            text = result.text
        else:
            text = str(result)

        print(f"[qwen3-asr] {len(content)} bytes → '{text[:60]}...' in {elapsed*1000:.0f}ms")
        return {"text": text.strip()}
    except Exception as e:
        print(f"[qwen3-asr] error: {e}")
        return JSONResponse({"error": str(e)}, status_code=500)
    finally:
        os.unlink(tmp.name)

@app.get("/v1/models")
async def models():
    models_list = [{"id": "qwen3-tts", "object": "model", "owned_by": "qwen"}]
    if ASR_MODEL:
        models_list.append({"id": "qwen3-asr", "object": "model", "owned_by": "qwen"})
    return {"object": "list", "data": models_list}

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8890)
