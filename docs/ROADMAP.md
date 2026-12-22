# Roadmap: extending the census beyond Sparkle on macOS

Written 2026-12-21. Facts below were checked with web searches on that date. Anything marked **[UNVERIFIED]** could not be confirmed from a source I could open and should be checked before it is published.

## Where the project stands

- The census covers Homebrew casks whose livecheck points at a Sparkle appcast: 967 active apps, 0 with a post-quantum signature (see `README.md`).
- The weekly tracker (`code/track.py`, `.github/workflows/track.yml`) already re-runs the pipeline and recognises `EdDSA + ML-DSA` and `ML-DSA only` classes, so the project is set up to detect the first adopter.
- The README's own stated limitation is the scope: "Coverage is limited to Homebrew casks that use Sparkle." All three options below attack that limitation.

## What the web check found

| Topic | Finding | Source |
| --- | --- | --- |
| WinSparkle | Supports Ed25519 via `sparkle:edSignature` and legacy DSA; DSA is described as deprecated. The EdDSA detail came from a third-party index of the repo, not the official README. | https://github.com/vslavik/winsparkle , https://awesome.ecosyste.ms/projects/github.com%2Fvslavik%2Fwinsparkle |
| NetSparkle (.NET) | Exists as a Sparkle-compatible updater for Windows; signing details not checked. **[UNVERIFIED]** | https://github.com/sixcolors/netsparkle |
| MSIX | Packages must be signed with a code-signing certificate; the block map holds a hash per 64 KB block, so Windows checks signer and tampering. This is X.509/Authenticode, not an appcast key. | https://learn.microsoft.com/en-us/windows/msix/package/signing-package-overview |
| Velopack | The release feed `releases.{channel}.json` is how the update manager finds releases; entries carry SHA1/SHA256 checksums. Docs say Velopack signs its own binaries during packaging. Whether the update package itself carries a separate signature was **not confirmed**. | https://docs.velopack.io/distributing/overview , https://docs.velopack.io/packaging/signing |
| Squirrel.Windows | Search returned nothing usable. **[UNVERIFIED]** | none |
| RHEL / RPM | RHEL 10.1 has a technology preview of post-quantum RPM signing (hybrid ML-DSA-87 + Ed448, RPMv6 alongside RPMv4). RHEL 9.7+ can verify with the multisig DNF plugin. Not for production. | https://developers.redhat.com/articles/2025/10/07/signing-rpm-packages-using-quantum-resistant-cryptography , https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/9/html/security_hardening/verifying-rpm-packages-with-post-quantum-signatures_security-hardening |
| Fedora | A change proposal moves the default OpenPGP verifier to Sequoia-PGP, partly to enable PQ signing; still a proposal. | https://fedoraproject.org/wiki/Changes/Sequoia_openpgpverify |
| OpenPGP PQC | `draft-ietf-openpgp-pqc` (ML-DSA with ECC, plus SLH-DSA). Status is inconsistent across sources; one calls it RFC 9980. Confirm before citing as an RFC. | https://datatracker.ietf.org/doc/draft-ietf-openpgp-pqc/ |
| Debian / apt | apt verifies with Sequoia `sqv` by default; SHA-1 signatures rejected from 2026-02-01. No evidence found of PQ signing in apt. | https://lists.debian.org/debian-devel/2025/11/msg00156.html , https://github.com/openresty/openresty/issues/1072 |
| Sparkle and PQ | The write-up says Sparkle's maintainers proposed ML-DSA verified alongside EdDSA. I could not find that discussion in a search. **[UNVERIFIED]**. Check https://github.com/sparkle-project/Sparkle/discussions and link the exact thread, or soften the wording in `WRITEUP.md`. | none |
| Hybrid debate | A June 2026 Bernstein paper argues against Ed25519 + ML-DSA hybrid signing. Relevant if Sparkle adopts a hybrid. | https://cr.yp.to/papers/mldsa-20260601.pdf |
| Composite ML-DSA | IETF LAMPS composite signature drafts exist for X.509 (ML-DSA with Ed25519/Ed448/ECDSA/RSA). | https://datatracker.ietf.org/doc/draft-ietf-lamps-pq-composite-sigs/16/ |

Two claims in `WRITEUP.md` also lack a citation: the NIST transition guidance "published in October 2026" **[UNVERIFIED by me]**, and the Sparkle ML-DSA proposal above. Add links or soften.

## Ranked options

### 1. Non-Sparkle updaters inside the same Homebrew cask set (recommended)

**Idea.** Use the same cask data to classify the rest of the macOS updater landscape: casks whose livecheck uses `strategy :electron_builder`, `:github_latest`, `:header_match`, `:json`, `:page_match`, and so on, plus casks with no livecheck updater. Report what share of apps have any signed update feed at all, and which mechanism protects the rest.

- **Feasibility: high.** `code/extract_sparkle.py` already walks the cask `.rb` files and the cask API dump. Adding a generalised "updater type" column is a small change. Electron apps using electron-builder publish `latest-mac.yml`, which is a plain-text feed that is simple to fetch. Its contents (a SHA-512 hash, no signature) are my recollection **[UNVERIFIED]**; confirm on a few real feeds first.
- **Data sources.** Homebrew cask API and `.rb` files (already used), 365-day install analytics (already used), each app's own feed (fetched with the existing polite fetcher), plus the app's `Info.plist` or `app.asar` metadata for a spot check.
- **Effort.** About 2 to 4 weeks part-time. Roughly 1 week for the updater-type classification, 1 week for feed fetching and parsing of the top two or three non-Sparkle types, 1 week for aggregates, dashboard and write-up.
- **Risks.** (a) Many non-Sparkle apps rely on Apple code signing plus HTTPS, so "no signature in feed" will be very common; the finding is architectural and needs careful wording so it is not read as "insecure". (b) Livecheck metadata describes how Homebrew detects versions, which can differ from how the app updates itself. State this limit explicitly. (c) Larger fetch count means more politeness load; keep the existing rate limits.
- **First prototype measures.**
  1. Share of all active casks by livecheck strategy, install-weighted and unweighted.
  2. For electron-builder casks, share of `latest-mac.yml` feeds that contain any signature field versus hash only, on the top 50 by installs.
  3. Overlap check: how many casks in the Sparkle set also appear under another strategy (sanity check on classification).
  4. Fetch success rate, to size the full run.

### 2. Linux package-repository signing census

**Idea.** Measure which signature algorithms and key types protect Linux repositories (apt `InRelease`/`Release.gpg`, RPM repo metadata and package signatures, Flatpak/OSTree), and track the first appearance of PQ or hybrid keys. This is where PQ signing is furthest along: RHEL 10.1 has a technology preview and Fedora has a proposal in progress (sources above).

- **Feasibility: medium.** Key and signature algorithm data is easy to read from public repos with `gpg --list-packets` or Sequoia. The hard part is choosing a population: there is no single index like the cask set.
- **Data sources.** Debian and Ubuntu mirrors; Fedora and CentOS Stream/RHEL-compatible mirrors; Flathub remote metadata; popular third-party repos taken from a defined list (for example vendors' install instructions, or the apt/yum sources documented by the top packages in an existing index). The population definition is the main research decision.
- **Effort.** About 4 to 6 weeks part-time. Population design 1 to 2 weeks, fetch and parse tooling 2 weeks, analysis and write-up 1 to 2 weeks.
- **Risks.** (a) Population bias: any list of third-party repos is a convenience sample. (b) Distro vendors, not app developers, hold most keys, so the "authenticity deadline" story differs: a handful of keys cover millions of installs, so counts are less informative than for 967 independent developers. (c) The SHA-1 cutoff in 2026 means some repos changed recently; results will be time-sensitive. (d) Status of the OpenPGP PQC RFC is unclear in sources **[UNVERIFIED]**.
- **First prototype measures.** For Debian stable, Ubuntu LTS, Fedora, RHEL-compatible and Flathub: the signing key algorithm and size, hash algorithm, and key creation and expiry dates; then the same for a hand-picked sample of 30 third-party repos. Flag any hybrid or ML-DSA key.

### 3. Windows updater census (WinSparkle, NetSparkle, Velopack, MSIX)

**Idea.** Repeat the Sparkle-style appcast census for Windows apps that use Sparkle-compatible feeds (WinSparkle, NetSparkle), and describe how Squirrel, Velopack and MSIX protect updates.

- **Feasibility: low to medium.** WinSparkle and NetSparkle reuse the `sparkle:edSignature` / `sparkle:dsaSignature` attributes, so `classify.py` would work unchanged. The problem is discovery: Windows has no equivalent of Homebrew's livecheck field. Candidate sources are winget-pkgs manifests, Scoop buckets (their `checkver` field sometimes points at an appcast) and GitHub code search for `sparkle:edSignature`. None gives a clean, unbiased list **[UNVERIFIED how many feeds each would yield]**. For Squirrel, Velopack and MSIX, protection is mostly Authenticode or X.509 signing of installers, which is a different measurement from feed signatures.
- **Data sources.** `microsoft/winget-pkgs`, Scoop buckets, GitHub code search, each project's documentation (links above).
- **Effort.** About 6 to 8 weeks part-time, mostly spent on discovery and on deciding what to count for non-appcast updaters.
- **Risks.** (a) Discovery bias and a small sample. (b) Mixing two different mechanisms (feed signature versus Authenticode) in one table would mislead. (c) Code search results depend on GitHub rate limits and terms. (d) The Velopack and Squirrel behaviour is not confirmed from primary sources.
- **First prototype measures.** Number of distinct WinSparkle/NetSparkle feeds findable via winget and Scoop; classification of those feeds with the existing `classify.py`; the share still on DSA-only, for comparison with macOS's 14.6%.

## Recommendation

Do **Option 1** first.

1. It is the cheapest: the fetcher, politeness rules, classifier, tracker and dashboard already exist, and the same cask data and install weights apply.
2. It fixes the weakest sentence in the README, that coverage is limited to Sparkle, and it uses the same install-weighted comparison, so the new numbers are directly comparable to the headline table.
3. It stays inside a population with a clean, reproducible definition, which keeps the method defensible. Options 2 and 3 both depend on a hand-built population, which is where most of their risk sits.
4. It sets up Option 2 afterwards: once the updater-type column exists, the write-up can say what share of apps are outside any signed-feed scheme, and Linux repositories become the natural "where is PQ actually shipping" companion study.

Before starting, spend an hour fixing the two unsourced claims in `WRITEUP.md` (Sparkle ML-DSA proposal, NIST October 2026 guidance), since reviewers will check them.
