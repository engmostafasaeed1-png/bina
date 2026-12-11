# Home: module photos and portfolio statistics (short design)

Approved by the user on 2026-12-12.

## Intent

The All modules page (the launchpad, `components/home/Launchpad.tsx`) reads as a plain grid of
icons. The user wants it to look like a modern construction product: a real photo on each
module tile, and statistics at the top of the home screen.

## Goals

- Each of the 13 module tiles shows a real, modern construction photo that fits the module.
- A statistics strip above the role chooser: four figures and a schedule-health chart, from
  the same portfolio data as the Portfolio page, so the numbers always agree.

## Non-goals / anti-goals

- No new backend endpoint; no paid AI calls.
- No hot-linking: photos are stored in the app, so the page doesn't depend on another site.
- No photos with logos, brands or recognisable faces.
- No statistics for someone who can't read the portfolio. They see the page as it is today.

## Approaches

1. **Photo banner on each tile, stats strip reusing the Portfolio's data and components.**
   This is the chosen approach.
2. Photo as the full tile background with the text over a scrim. Rejected: text over busy
   photos hurts contrast, and the module descriptions get long in Arabic.
3. New compact stats endpoint. Rejected: `GET /overview/portfolio/table` already gives
   everything needed, and Portfolio already derives its figures from it.

## Design

- **Photos**
  - Pexels License photos (free for commercial use, no attribution needed), one per module.
  - Resized to 640 px wide WebP in `frontend/public/modules/<key>.webp`.
  - Authors and links are listed in `frontend/public/modules/CREDITS.md`.
- **Tile layout**
  - A 16:9 photo banner at the top of each tile.
  - The icon and the "For your role" / "Not licensed" badge sit over the banner.
  - A locked tile shows its photo in greyscale.
  - The photos are decorative (`alt=""`): the tile's name and description already say what it is.
- **Statistics strip**
  - Shown when the user's home is the portfolio (`homeFor` gives `portfolio`).
  - It loads the portfolio table from the shared cache (`CACHE_KEYS`), the same source the
    Portfolio page uses.
  - It shows four KPI cards: projects, behind schedule, over budget, waiting.
  - It shows the schedule-health bar.
  - It has a link to the Portfolio.
  - It shows a skeleton while loading. If the data fails to load, the strip is hidden.

## Left to the builder

The exact photo for each module, picked from Pexels search results.
