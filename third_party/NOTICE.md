# Third-party notices

## market-lab

Source: https://github.com/heysanjeevv/market-lab

License: MIT, `third_party/market-lab/LICENSE` (verbatim).

Adopted as **ideas only**, reimplemented in this repository's stdlib/paper-only
style. No code from market-lab was copied verbatim into `src/`:

- **Swing Lab structure**: pre-declared strategy grid and R-multiple outcome
  reporting with MFE and multiple exit rules (`src/fno/swinglab.py`). Donor
  files: `lab/engine.py`, `lab/strategies.py`.
- **Sector Map / relative strength**: ranking Nifty sector indices against the
  benchmark from one published index-close file (`src/fno/sector.py`). Donor
  files: `sx/market.py`, `sx/universe.py`, `web/sector.html`.
- **Visual style**: dark-card layout, momentum accent colours and sector chips
  on the flux page (`src/fno/panel.py`). Donor files: `web/*.html`.

market-lab is a local dashboard using numpy/pandas and a localhost server;
none of that runtime was brought into fno, which remains stateless, stdlib-only
in production and served as a static Cloudflare Pages page.
