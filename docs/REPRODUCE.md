# Reproducing the census

The code is standard-library Python 3 plus `curl` (and `git` for the tracker). There is nothing to `pip install`; see [`requirements.txt`](../requirements.txt).

## Reproduce in 3 commands

This rebuilds the published dashboard and tracker page from the published aggregate data. It is offline, takes under a second, and needs no key.

```sh
git clone https://github.com/inamis9/pqc-update-signing-census && cd pqc-update-signing-census
python -I code/make_dashboard.py data/2026-12-19_census-aggregates_v02.json dashboard.html
python -I code/make_tracker_page.py --out tracker.html
```

Check: `dashboard.html` is byte-identical to `docs/index.html`, and `tracker.html` to `docs/tracker/index.html` (`cmp dashboard.html docs/index.html`). On Windows without `cmp`, use `fc /b`. Both scripts refuse to overwrite an existing output, so use new file names on each run.

Optional sanity check: `python -I code/test_appcast_check.py` runs 37 tests (36 run, 1 skipped) in about 0.1 s.

## Prerequisites

| Need | Why | Version verified |
| --- | --- | --- |
| Python 3 | all scripts | 3.14.11 |
| `curl` on PATH | fetching feeds and files (`fetch_classify.py`, `pinned_keys.py`, `track.py`) | 8.23.0 |
| `git` | `track.py` only (shallow clone of homebrew-cask) | 2.56.1 |
| Network access | re-running the census or tracker | n/a |
| `TRACKER_HMAC_KEY` env var | `track.py` only (see below) | n/a |

Always run scripts with `python -I`. Isolated mode ignores environment variables and the current directory, so a stray file cannot shadow a module. `track.py` re-adds its own folder to the path, so it works the same way.

## Re-running the full census from scratch

This re-collects the data. Results will differ from the published numbers, because feeds change and the census reflects a single day (2026-12-19).

Inputs for step 1: a checkout of [homebrew-cask](https://github.com/Homebrew/homebrew-cask), the [cask API dump](https://formulae.brew.sh/api/cask.json), and the [365-day install analytics](https://formulae.brew.sh/api/analytics/cask-install/365d.json).

```sh
python -I code/extract_sparkle.py <cask-dir> cask.json analytics.json sparkle_casks.csv
python -I code/resolve_templates.py sparkle_casks.csv cask.json rb_cache/ resolved.csv
python -I code/fetch_classify.py sparkle_casks.csv raw/ fetch.csv
python -I code/fetch_classify.py resolved.csv raw_templated/ fetch_templated.csv
python -I code/classify.py fetch.csv raw/ results.csv
python -I code/classify.py fetch_templated.csv raw_templated/ results_templated.csv
python -I code/combine_census.py results.csv results_templated.csv combined.csv aggregates.json
python -I code/make_dashboard.py aggregates.json dashboard.html
```

Every script refuses to overwrite an existing output file. `rb_cache/` must be new or empty.

Expected outputs:

| Step | Output |
| --- | --- |
| extract_sparkle | `sparkle_casks.csv`, one row per cask with a Sparkle livecheck (about 1,020 casks in the published run) |
| resolve_templates | `resolved.csv`, plus cached `.rb` files in `rb_cache/` |
| fetch_classify | `raw/` (saved feeds) and `fetch.csv` (HTTP status per feed) |
| classify | `results.csv` and `results_templated.csv` |
| combine_census | `combined.csv` (per-app, keep private) and `aggregates.json` (counts only) |
| make_dashboard | `dashboard.html` |

Only `aggregates.json` and the dashboard are meant to be published. The per-app CSVs contain app names and feed URLs.

Runtime: the fetch step dominates. It is rate-limited by design (at most 4 concurrent requests, one per host at a time, at least 3 s between requests to the same host), so roughly 1,000 feeds take on the order of tens of minutes to an hour or more depending on host mix. `resolve_templates.py` makes one request per second for each cask that needs its `.rb` source. All other steps finish in seconds. These full-run timings are estimates from the throttling settings; they were not measured here.

## Checking a single app's feed

```sh
python -I code/appcast_check.py <feed-url-or-local-file> [--app /Applications/Foo.app] [--json]
```

It reads the feed and classifies the signing. It does not verify any signature. Exit codes: 0 = EdDSA + ML-DSA, 1 = EdDSA, 2 = DSA only, 3 = no signature, 4 = usage or fetch error. A local file works with no network.

## Optional: pinned keys

```sh
python -I code/pinned_keys.py <results.csv> <results_templated.csv> <raw_dir> <raw_templated_dir> <cache_dir> <out.csv> [--dry-run]
```

For the top 50 apps distributed as zips, reads the pinned public key from `Info.plist` with HTTP range requests (at most 5 MB per app, 50 MB per run, at least 2 s between requests). Use `--dry-run` first: it prints the plan and makes no requests. Key values are never written to the output.

## The weekly tracker (`code/track.py`)

`track.py` re-runs the whole pipeline and writes one counts-only data point to `data/tracker/`. Then `make_tracker_page.py` rebuilds `docs/tracker/index.html`.

```sh
TRACKER_HMAC_KEY=<secret> python -I code/track.py --dry-run      # prints aggregates, writes nothing
TRACKER_HMAC_KEY=<secret> python -I code/track.py                 # writes into data/tracker/
python -I code/make_tracker_page.py
```

- `TRACKER_HMAC_KEY` is a secret you choose; it is not issued by any service. It is used to HMAC cask tokens so week-to-week transitions can be computed without storing app names. Use the same key every week, or transitions cannot be matched. Keep it out of the repo. If it is unset the script stops before fetching anything.
- Safety stops: fewer than 700 active casks, more than 25% of feeds failing, or a cask token appearing in an output file. `--limit N` runs a small test on the N most-installed casks. `--cask-dir DIR` reuses a local homebrew-cask checkout instead of cloning.
- It never overwrites a data file; it writes the next free `vNN`.
- A real run is network-heavy (full census fetch). Run it at most weekly.

## What was verified (Python 3.14.11, Windows 11)

- `python -I code/test_appcast_check.py`: 37 tests, OK, 1 skipped.
- `make_dashboard.py` on `data/2026-12-19_census-aggregates_v02.json`: output byte-identical to `docs/index.html`; a second run to the same path is refused.
- `make_tracker_page.py` with defaults: output byte-identical to `docs/tracker/index.html`.
- `appcast_check.py` on a local sample feed: correct classification and exit code.
- `track.py --dry-run` without the key: stops with the expected error, before any fetch.

Not verified here: the full network pipeline (extract through combine), `pinned_keys.py`, and a keyed `track.py` run. These need many rate-limited requests and, for the tracker, a key.
