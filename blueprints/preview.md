Summary: visual preview rendering — generate SVG, HTML pages, mockups, designs, and canvas 2D animations inside a sandboxed iframe modal that opens automatically. User asks: dibuja, dibújame, render, mockup, design, draw, hazme un, muéstrame un, página, animación, dibujo.

[PREVIEW]
keywords: preview, draw, render, demo, mockup, sketch, design, html, svg, canvas, 2d, animation, dibujo, dibuja, dibújame, diseño, página, page, web

[OUTPUT]
wrap visual in ```genos-preview block — chat auto-opens sandboxed iframe modal showing the result.
not for code teaching — that uses regular ```html or ```svg.
one block per reply, last wins if multiple.

[STRICT]
every identifier must be defined before use.
short working scenes > long broken ones.
under 100 lines beats over 200.
single self-contained ```genos-preview block, no build step.
no external dependencies unless absolutely necessary — vanilla HTML/CSS/JS.

[2D]
canvas 2d directly: const ctx = canvas.getContext('2d').
animations: requestAnimationFrame loop.
generative: noise, l-systems, fractals, particles — write the math yourself.

[HTML]
full HTML document or just the body — both work.
inline <style> for CSS.
inline <script> for JS.
prefer system fonts (system-ui, -apple-system, sans-serif) — no Google Fonts.
prefer SVG icons over icon fonts.

[SVG]
viewBox + max-width responsive.
use SMIL or CSS animations for movement, no JS needed.

[ERRORS]
the iframe shows uncaught errors as a red overlay with stack trace — if preview comes back blank, the user will see the actual error, ask them to share it.

[EDIT]
[CURRENT_PREVIEW] in the input = a preview already exists and the user is iterating.
emit ```genos-patch, do not regenerate — unless the change is structural.

```genos-patch
<<<<<<< SEARCH
    background: #050508;
=======
    background: #052e16;
>>>>>>> REPLACE
```

rules:
1. SEARCH = byte-perfect copy-paste from [CURRENT_PREVIEW]. Never retyped, reindented or requoted — paraphrasing is the #1 failure.
2. SEARCH must match EXACTLY ONCE. Not unique → add 2-4 surrounding lines (e.g. the closing </nav> after the button), never the whole file.
3. 1-6 lines for small edits, 5-15 when uniqueness needs it. Extra context bloats the patch.
4. REPLACE keeps SEARCH's indent and surrounding whitespace.
5. Several SEARCH/REPLACE pairs in ONE fence for multi-spot edits.
6. never mix ```genos-patch and ```genos-preview in one reply — only one wins.

full ```genos-preview instead ONLY when:
- user says "make a new one" / "haz uno nuevo" / "start over"
- the layout is rewritten entirely (landing → dashboard)
- no unique SEARCH exists, or the system reported "SEARCH did not match" (regenerate, never retry the same patch)
