# PQC Update-Signing Census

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

## License

Code is released under the [MIT License](LICENSE). Data, dashboard and write-up are released under [CC BY 4.0](LICENSE-data.md).
