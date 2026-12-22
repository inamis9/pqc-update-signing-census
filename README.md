# PQC Update-Signing Census

**Headline: of 967 active auto-updating Mac apps, 0 sign their updates with a post-quantum algorithm, and 288 (29.8%) have no EdDSA signature on their newest release: 141 use legacy DSA only and 147 carry no signature in the feed at all.**

Key findings (all from [`data/2026-12-19_census-aggregates_v02.json`](data/2026-12-19_census-aggregates_v02.json)):

- **0 of 967** active apps show any post-quantum signature in their appcast. That is the baseline to measure against.
- **678 of 967 (70.1%)** use EdDSA, alone (561) or alongside legacy DSA (117). Weighted by 365-day Homebrew installs, that is about 85% of what people run.
- **141 apps (14.6%)** still sign with DSA only, and **147 (15.2%)** have no signature in the feed, so roughly 3 in 10 apps have a classical upgrade to finish before a post-quantum one.

A census of how auto-updating macOS apps sign their updates, and a baseline for the move to post-quantum signatures.

The census covers every Homebrew cask that updates through a [Sparkle](https://sparkle-project.org/) appcast. For each feed, it records how the newest release is signed.

- **Dashboard:** https://inamis9.github.io/pqc-update-signing-census/
- **Write-up:** [WRITEUP.md](WRITEUP.md)

## Results

Census date: 2026-12-19. Scope: 1,020 casks, of which 967 are active apps with a readable feed.

| Newest release signed with | Apps | Share |
| --- | ---: | ---: |
| EdDSA (Ed25519) | 561 | 58.0% |
| EdDSA + DSA | 117 | 12.1% |
| DSA only | 141 | 14.6% |
| No signature in feed | 147 | 15.2% |
| Other | 1 | 0.1% |
| Post-quantum | 0 | 0.0% |

The full counts are in [`data/2026-12-19_census-aggregates_v02.json`](data/2026-12-19_census-aggregates_v02.json), including the top-100, top-500 and install-weighted breakdowns.

## Requirements

- Python 3 (standard library only; tested on 3.14)
- `curl`
- `git` (only for `code/track.py`)

## Usage

Run the scripts in this order. Each one refuses to overwrite an existing output file.

```sh
# 1. Find casks with a Sparkle livecheck
python -I code/extract_sparkle.py <cask-dir> <cask.json> <analytics.json> sparkle_casks.csv

# 2. Resolve version-templated feed URLs
python -I code/resolve_templates.py sparkle_casks.csv <cask.json> rb_cache/ resolved.csv

# 3. Fetch feeds (run once per input CSV)
python -I code/fetch_classify.py sparkle_casks.csv raw/ fetch.csv
python -I code/fetch_classify.py resolved.csv raw_templated/ fetch_templated.csv

# 4. Classify the newest release in each saved feed
python -I code/classify.py fetch.csv raw/ results.csv
python -I code/classify.py fetch_templated.csv raw_templated/ results_templated.csv

# 5. Merge and aggregate
python -I code/combine_census.py results.csv results_templated.csv combined.csv aggregates.json

# 6. Build the dashboard
python -I code/make_dashboard.py aggregates.json dashboard.html
```

Step 1 needs a checkout of [homebrew-cask](https://github.com/Homebrew/homebrew-cask), the [cask API dump](https://formulae.brew.sh/api/cask.json) and the 365-day install analytics.

`code/pinned_keys.py` is optional. For top apps distributed as zip files, it reads the Sparkle public key from the app's `Info.plist` using HTTP range requests, then checks it against the feed.

## Methodology

- **Newest release:** chosen by `sparkle:version`, then `pubDate`.
- **Active:** fetched successfully, and not deprecated or disabled in Homebrew.
- **Signature type:** taken from the `sparkle:edSignature` and `sparkle:dsaSignature` attributes on the newest item.
- **Templated URLs:** feed URLs that contain version placeholders are resolved from Homebrew's cask metadata. Where a value depends on architecture, the Apple silicon value is used.

## Data collection

- At most 4 concurrent requests, one per host at a time, and at least 3 seconds between requests to the same host.
- Retries only on HTTP 429, 5xx or connection failure, with backoff of 15 s and 45 s. `Retry-After` is honored.
- Requests use the User-Agent `Sparkle/2 census-research (non-commercial survey of update signing)`.
- Refusals such as HTTP 403 are recorded and not retried.
- Only aggregate results are published. The repository contains no per-app data.

## Limitations

- Coverage is limited to Homebrew casks that use Sparkle. Mac App Store apps and apps with other updaters are not included.
- Homebrew install counts are a proxy for popularity, not a count of users.
- "No signature in feed" describes the appcast only. The app may verify updates by other means, such as Apple code signing.
- The census reflects a single day. Feeds change.
- The classifier looks for the signature attribute names anywhere in the newest feed item, including commented-out text. Checked against all 16,265 saved items, this matters for exactly one app (a commented-out DSA line in `arkiwi`'s newest item, which is counted as DSA-only), so it moves the totals by at most one app.
- The 967 active apps also include one with an unrecognised signature attribute, so the EdDSA (678) and no-EdDSA (288) groups add up to 966.

## License

Code is released under the [MIT License](LICENSE). Data, dashboard and write-up are released under [CC BY 4.0](LICENSE-data.md).
