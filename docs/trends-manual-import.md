# Google Trends: manual CSV import

Use this when `gta6fx ingest trends` cannot reach Google Trends (blocked, rate-limited,
or the web endpoints change). It stores the same data: 0–100 interest for the 50
states + DC, for one game and one window.

## Windows to export

| Game | Window | Search term (topic) | Date range |
|------|--------|---------------------|------------|
| GTA6 | `pre`  | Grand Theft Auto VI — *Video game* (topic) | 2026-09-24 to 2026-11-18 |
| GTA6 | `post` | Grand Theft Auto VI — *Video game* (topic) | 2026-11-19 to the last complete Saturday (at most 2027-02-10) |
| GTAV | `pre`  | Grand Theft Auto V — *Video game* (topic) | 2013-07-23 to 2013-09-16 |
| GTAV | `post` | Grand Theft Auto V — *Video game* (topic) | 2013-09-17 to 2013-12-09 |

`gta6fx ingest trends` prints the exact range for each window (`pending` windows are not
ready yet). If the topic is not offered, use the search term `GTA 6` / `GTA 5` and say so
in the PR or run notes.

## Export steps

1. Open https://trends.google.com/trends/explore.
2. In the search box, type the game name and pick the entry labelled **Video game**
   (the topic, not "Search term").
3. Set the location to **United States**.
4. Open the time selector, choose **Custom time range**, and enter the dates from the
   table above.
5. Leave **All categories** and **Web Search** as they are.
6. Scroll to **Interest by subregion**. Make sure the dropdown says **Subregion**
   (states), not Metro or City.
7. Click the download icon (⤓) on that panel. You get a CSV, usually `geoMap.csv`.
8. Import it:

   ```bash
   uv run gta6fx ingest trends --from-csv ~/Downloads/geoMap.csv --game GTAV --window post
   ```

## What the importer accepts

- Optional preamble lines such as `Category: All categories` and blank lines
- A header row whose first cell is `Region`
- One row per state, by full name (`District of Columbia` included)
- Values `0`–`100`; `<1` is stored as 0; an empty value means **no data** and is stored as
  null. Null states are excluded from the exposure z-scores, never treated as 0.
- States missing from the file are stored as null.

An import replaces the stored values for that game and window and writes a
`source_freshness` row (`google_trends:<GAME>:<window>`), the same as a live fetch.
