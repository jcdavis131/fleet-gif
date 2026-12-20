# docs-site

One self-contained page: [`index.html`](index.html). No scripts, no
trackers, no external assets — CSS is inline, and the demo GIFs load
by relative path (`../assets/demo.gif`, `../assets/flowchart.gif`), so
the page only works inside the repo layout (or a deploy that preserves
it). Links to docs/examples are likewise repo-relative.

## Preview locally

```sh
# From the repo root — any static server, or just open the file:
python3 -m http.server 8000
# then visit http://localhost:8000/docs-site/
```

Opening `docs-site/index.html` via `file://` also works; the relative
GIF/doc links resolve against the checkout.

## Deploy (owner decision, not done)

Nothing is deployed. Options, in increasing machinery:

1. **GitHub Pages from repo root** (Settings → Pages → deploy from
   branch, `/ (root)`): the site lands at
   `https://jcdavis131.github.io/fleet-gif/docs-site/` and every
   relative link keeps working. Note this also publishes the rest of
   the repo tree as static files (it is already public source).
2. **GitHub Pages via Actions**: upload an artifact containing
   `docs-site/`, `assets/`, `docs/`, `examples/`, and `README.md`
   preserving layout. More control, one workflow to maintain.
3. **Any static host**: same artifact as (2).

Whichever is chosen, keep the layout: flattening `index.html` to a
site root without `assets/` beside it breaks the GIFs. If the page
ever moves, update the `../` prefixes in the same change.

## Honesty rules for this page

- Demo GIFs/fixtures are synthetic and labelled synthetic on the page.
- Install channels that are prepared but unpublished (crates.io,
  Homebrew) are labelled **not published yet**; flip the label only in
  the change that actually publishes (see `packaging/README.md`).
- No human-comprehension claim until the 3-second test is run
  (`docs/THREE-SECOND-TEST.md`).
