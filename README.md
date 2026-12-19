# PQC Update-Signing Census

How do auto-updating macOS apps sign their updates, and does any of them use a post-quantum signature? This project measures that for Homebrew casks that update through [Sparkle](https://sparkle-project.org/) appcasts. It classifies how the newest release in each feed is signed (EdDSA, legacy DSA, both, or none) and counts any post-quantum signatures.

Interactive summary: `docs/index.html` (a single self-contained page, no JavaScript, no network requests). Write-up: `WRITEUP.md`.

## Headline numbers (census of 2026-12-19)

- 1,020 casks with a Sparkle feed; **967** are active apps with a readable feed (not deprecated, not disabled, feed fetched and parsed).
- **0** post-quantum or hash-based signatures (ML-DSA, SLH-DSA, SPHINCS+, Dilithium, Falcon, XMSS, LMS).
- Newest release in the feed is signed with:
  - **EdDSA in 70.1%** of the 967 (678 apps; 561 EdDSA only, 117 EdDSA plus a legacy DSA signature),
  - **DSA only in 14.6%** (141 apps), the legacy scheme Sparkle has deprecated,
  - **no signature in the feed in 15.2%** (147 apps),
  - one app with a non-standard signature attribute (0.1%).

All counts, definitions and the install-weighted view are in `data/2026-12-19_census-aggregates_v02.json`. Percentages above are shares of the 967 active apps; the JSON also gives them per unique feed (964) and for the top 100 and top 500 apps by install count.

## What is published, and what is not

Only aggregates are published. There are no per-app tables, no app or vendor names, no cask tokens and no feed URLs in this repository. The code here can regenerate the per-app tables locally from public sources.

## Reproduce

Python 3, standard library only, plus `curl` on PATH. Run every script with `python -I`. No script overwrites an output file, so pass a new file name each time.

1. `python -I code/extract_sparkle.py <cask dir> <cask.json> <analytics.json> <sparkle_casks.csv>`
   Finds casks whose livecheck uses a Sparkle appcast. Needs a checkout of the Homebrew cask repository, the Homebrew cask API dump (`cask.json`) and the 365-day install analytics dump.
2. `python -I code/resolve_templates.py <sparkle_casks.csv> <cask-api.json> <rb cache dir> <resolved.csv>`
   Turns version-templated feed URLs into concrete ones. Downloads only cask `.rb` files, at one request per second; it fetches no appcast.
3. `python -I code/fetch_classify.py <casks.csv> <raw dir> <fetch.csv>`
   Fetches each feed politely and saves it raw. Run it on both the literal CSV (step 1) and the resolved CSV (step 2), each with its own raw dir. Optional `--only <tokens.txt>` limits it to listed casks.
4. `python -I code/classify.py <fetch.csv> <raw dir> <results.csv>`
   Classifies the newest release in each saved feed, offline. This is the census result. (`fetch_classify.py` also writes a quick classification, but it labels the newest release differently; use `classify.py`.)
5. `python -I code/combine_census.py <results.csv> <templated_results.csv> <combined.csv> <aggregates.json>`
   Merges the literal and templated results, marks active casks and duplicate feeds, and writes the counts-only aggregates JSON.
6. `python -I code/make_dashboard.py <aggregates.json> <out.html>`
   Builds the self-contained dashboard from the aggregates only. Example using the published file:
   `python -I code/make_dashboard.py data/2026-12-19_census-aggregates_v02.json dashboard.html`
7. Optional: `python -I code/pinned_keys.py <results.csv> <templated_results.csv> <raw dir> <raw templated dir> <cache dir> <out.csv>`
   Compares the key pinned inside each top-50 app with how its feed signs, using HTTP range requests (it reads a few KB of each download, not the whole app). Key values are never written to the output.

Per-app outputs (steps 1 to 5 and 7) stay on your machine. `data/raw/` is gitignored.

## Ethics

- **Polite fetching.** At most 4 requests in flight overall, never two at once to the same host, and at least 3 seconds between request starts to the same host. HTTP 429, 5xx and connection failures are retried at most twice, after 15 s and 45 s (a `Retry-After` of up to 120 s is honoured). Template resolution runs at one request per second; the pinned-key check is sequential, at least 2 seconds apart, and capped at 5 MB per app and 50 MB per run.
- **Honest User-Agent.** Requests identify themselves as `Sparkle/2 census-research (non-commercial survey of update signing)`.
- **403 and similar refusals are respected.** A 403 (or 402, 404, 500) is recorded as a failure and not retried or worked around. The failure counts by status are in the aggregates JSON.
- **Aggregates only.** No per-app or per-vendor results are published.
- **Vendors are told first.** Any vendor-specific finding is sent privately to that vendor before anything is published.
- Data used is public: Homebrew's public cask list and analytics, and appcasts the vendors serve to every client.

## Limitations

- Coverage is Homebrew casks with a Sparkle livecheck. It is not every macOS app, and not apps that update some other way (Mac App Store, custom updaters, Electron updaters).
- Install counts are Homebrew analytics, a proxy for popularity and not a count of users.
- "No signature in the feed" means the newest item in the appcast carries no EdDSA or DSA signature attribute. The app may still be protected in some other way, and this census does not evaluate that.
- Post-quantum detection works on attribute and element names that contain "signature" and match known post-quantum scheme names. A post-quantum signature carried under a name without "signature" would be missed. Values are not inspected.
- The newest release is chosen by `sparkle:version`, then `pubDate`, then file order. Odd feeds can be misjudged.
- The app-side key check covers only the top 50 apps, and only those that ship as a zip.
- A snapshot of one day (2026-12-19); feeds change.

## License

The license choice is provisional and may change before a final release.

- Code (`code/`): MIT, see `LICENSE`.
- Data, dashboard and write-up (`data/`, `docs/index.html`, `WRITEUP.md`): CC BY 4.0, see `LICENSE-data.md`.
