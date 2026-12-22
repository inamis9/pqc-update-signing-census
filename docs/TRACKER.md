# Weekly tracker

The tracker re-runs the Sparkle update-signing census once a week and stores one aggregate data point per run. The workflow is `.github/workflows/track.yml` ("Weekly tracker"); the logic is `code/track.py` and `code/make_tracker_page.py`.

## Schedule

- Runs automatically every Monday at 06:00 UTC (`cron: "0 6 * * 1"`).
- Can be run by hand: Actions tab, "Weekly tracker", "Run workflow" (or `gh workflow run "Weekly tracker"`).
- A run takes a few minutes. Runs are serialised (`concurrency: tracker`), so two runs never write at once.

## What each run does

1. Downloads the Homebrew cask list, the 365-day install analytics and the cask files.
2. Extracts each cask's Sparkle feed URL, fetches the feeds, and classifies the newest release in each feed.
3. Writes two files under `data/tracker/` and rebuilds `docs/tracker/index.html`.
4. Commits and pushes only if something changed. GitHub Pages then republishes the tracker page.

The run aborts without writing if the secret is missing, if fewer than 700 casks are active, if more than 25% of feeds fail to download, or if any cask name appears in an output file.

## What is stored

| File | Contents |
| --- | --- |
| `data/tracker/YYYY-MM-DD_tracker-aggregates_vNN.json` | Counts only: active casks, class counts, top-100 counts, install-weighted shares, HTTPS counts, transitions since the last run. |
| `data/tracker/YYYY-MM-DD_tracker-state_vNN.json` | A map of keyed hash id to signature class, used next week to count transitions. |

The ids are the first 16 hex characters of HMAC-SHA256 over the cask token, keyed with the repository secret `TRACKER_HMAC_KEY`. Raw cask tokens and app names are never written. Without the key, the ids cannot be reversed or matched to apps by guessing names. Keep the same key from week to week: if it is changed, the next run cannot match last week's ids, and transitions for that run will be wrong. Never print or commit the key. Existing files are never overwritten; each run takes the next free `vNN`.

`2026-12-19_tracker-aggregates_v00.json` is the week-0 baseline taken from the census. The first real run (2026-12-22) produced `v01` of both files: 969 active casks, 0 with ML-DSA.

## Adding a trend chart once 4 or more weeks exist

`code/make_tracker_page.py` already reads every `*_tracker-aggregates_v*.json` in `data/tracker`, sorted by date, so a trend chart needs only a new section in that script.

1. Wait until there are at least 4 weekly aggregate files after the baseline, so the line has enough points to mean anything.
2. In `make_tracker_page.py`, collect from each file the date, `classes` (the keys are the class labels), and `install_weighted.by_class[class].share`.
3. Draw one line per class with date on the x axis. Use class counts (or install share) on the y axis. Follow the existing page style: the script already defines the class order, labels and CSS colours in one list, so reuse that list and keep the same colours as the table.
4. Emit the chart as inline SVG in the generated HTML, so the page stays a single static file with no external scripts, and give each line a text label and a table fallback for accessibility.
5. Show only the ML-DSA classes prominently, since those are the ones expected to move. The line will be flat at zero until adoption starts, and that is itself the finding.
6. Run `python -I code/make_tracker_page.py` locally, open `docs/tracker/index.html`, then commit. The next scheduled run rebuilds the page with the chart included.
