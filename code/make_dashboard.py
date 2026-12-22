"""Build the single-file HTML page (a short research note) from the census aggregates JSON.

Usage (run with -I, stdlib only):
    python -I code/make_dashboard.py <aggregates.json> <output.html> [--forbidden <names.txt>]

--forbidden <names.txt> is optional: a text file with one name per line (case-insensitive). If any
name appears in the generated page, the build aborts and nothing is written. Without it the check is
skipped. Keep that file outside the repo if the names are sensitive.

Output is one self-contained HTML file: inline CSS, one inline SVG chart, no JavaScript,
no external fonts/images/network requests. It contains aggregates only (no app,
vendor or token names, no feed URLs). All numbers come from the JSON at
build time. Refuses to overwrite an existing output file.
"""
import html
import json
import os
import sys
from datetime import date

SPARKLE_ISSUE_URL = "https://github.com/sparkle-project/Sparkle/issues/2970"
FIPS204_URL = "https://csrc.nist.gov/pubs/fips/204/final"
REPO_URL = "https://github.com/inamis9/pqc-update-signing-census"

# Fixed category order: (json key, display label)
CATS = [
    ("EdDSA", "EdDSA"),
    ("EdDSA + legacy DSA", "EdDSA + DSA"),
    ("DSA only (legacy)", "DSA only"),
    ("no signature in feed", "No signature"),
    ("other signature attribute", "Other"),
]
DSA_ONLY = "DSA only (legacy)"

# Optional privacy guard: names read from --forbidden <path>, checked against the output at build.
FORBIDDEN = []


def escape_html(s):
    """Make any value safe to place inside HTML text or an attribute."""
    return html.escape(str(s), quote=True)


def fmt_int(n):
    return f"{int(n):,}"


def tenths_lrm(values):
    """Largest-remainder rounding to 0.1%: returns ints (tenths of a percent) summing to 1000."""
    total = float(sum(values))
    if total <= 0:
        return [0] * len(values)
    exact = [v / total * 1000.0 for v in values]
    floors = [int(x) for x in exact]
    rem = 1000 - sum(floors)
    order = sorted(range(len(values)), key=lambda i: (exact[i] - floors[i], -i), reverse=True)
    for i in order[:rem]:
        floors[i] += 1
    return floors


def format_percent(t):
    """Format tenths of a percent (e.g. 298) as text (e.g. '29.8%')."""
    return f"{t / 10:.1f}%"


def counts_for(d):
    return [float(d.get(k, 0)) for k, _ in CATS]


def format_app_count(n):
    """'1 app' or '967 apps', with thousands separators."""
    return f"{fmt_int(n)} app" + ("" if n == 1 else "s")


# ---------------------------------------------------------------- the one chart
def bar_chart_svg(rows, aria, label_w=125, bar_w=300, bar_h=14, pitch=28, top=6):
    """Plain horizontal bars, one per row. rows: list of (label, count, tenths, highlight)."""
    width = label_w + bar_w + 150
    height = top * 2 + len(rows) * pitch
    parts = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{escape_html(aria)}" class="chart">']
    for r, (label, count, t, hl) in enumerate(rows):
        y = top + r * pitch
        mid = y + bar_h / 2 + 4.5
        w = t / 1000.0 * bar_w
        if count > 0:
            w = max(w, 1.5)  # keep a tiny non-zero share visible
        parts.append(f'<text x="{label_w - 10}" y="{mid}" text-anchor="end">{escape_html(label)}</text>')
        cls = "hl" if hl else "bar"
        parts.append(f'<rect x="{label_w}" y="{y}" width="{w:.2f}" height="{bar_h}" class="{cls}"></rect>')
        parts.append(f'<text x="{label_w + bar_w + 12}" y="{mid}" class="val">{format_app_count(count)}, {format_percent(t)}</text>')
    parts.append("</svg>")
    return "\n".join(parts)


# ------------------------------------------------------------------- build
def build(agg, agg_name):
    totals = agg["totals"]
    n_active = totals["active"]

    all_active = agg["newest_sig_active_casks"]
    top500 = agg["newest_sig_top500_active_by_installs"]
    top100 = agg["newest_sig_top100_active_by_installs"]
    iw = agg["newest_sig_install_weighted_active"]
    iw_shares = {k: v["share"] for k, v in iw["by_sig"].items()}
    iw_installs = {k: v["installs_365d"] for k, v in iw["by_sig"].items()}

    # Sanity: every label must be a known category and each group must add up to its total
    known = {k for k, _ in CATS}
    groups = [
        ("newest_sig_active_casks", all_active, n_active),
        ("newest_sig_top100_active_by_installs", top100, 100),
        ("newest_sig_top500_active_by_installs", top500, 500),
        ("newest_sig_install_weighted_active (installs)", iw_installs, iw["total_installs_365d"]),
    ]
    for gname, d, expected in groups:
        unknown = sorted(set(d) - known)
        if unknown:
            raise SystemExit(f"{gname}: unknown signature labels {unknown}; add them to CATS")
        if round(sum(d.values())) != expected:
            raise SystemExit(f"{gname} sums to {sum(d.values())}, expected {expected}")
    census_date = agg["generated"]

    # One list of tenths per column; each sums to 1000 (100.0%)
    cols = [
        counts_for(all_active),
        counts_for(top500),
        counts_for(top100),
        counts_for(iw_shares),
    ]
    tenths = [tenths_lrm(c) for c in cols]
    for t in tenths:
        assert sum(t) == 1000
    all_t = tenths[0]
    idx = {k: i for i, (k, _) in enumerate(CATS)}
    n_dsa = all_active.get(DSA_ONLY, 0)
    p_eddsa = format_percent(all_t[idx["EdDSA"]] + all_t[idx["EdDSA + legacy DSA"]])
    p_dsa = format_percent(all_t[idx[DSA_ONLY]])
    p_none = format_percent(all_t[idx["no signature in feed"]])
    pq = agg["post_quantum_signatures"]
    pq_text = "none" if pq == 0 else fmt_int(pq)

    headline = (
        f"Of the {fmt_int(n_active)} apps, <strong>{pq_text}</strong> use a post-quantum signature. "
        f"{p_eddsa} sign with EdDSA, {p_dsa} still use only the older DSA, "
        f"and {p_none} don't sign the feed at all."
    )

    # The chart: all apps, one bar per category
    chart_rows = [
        (name, int(all_active.get(k, 0)), all_t[i], k == DSA_ONLY)
        for i, (k, name) in enumerate(CATS)
    ]
    chart = bar_chart_svg(
        chart_rows,
        aria="Share of apps by signature type of the newest release: "
        + "; ".join(f"{name} {format_app_count(c)}, {format_percent(t)}" for name, c, t, _ in chart_rows),
    )

    # Table 1: percentages only
    head = "<tr><th scope='col'>Signature</th><th scope='col'>All apps</th><th scope='col'>Top 500</th><th scope='col'>Top 100</th><th scope='col'>Weighted by installs</th></tr>"
    body = "".join(
        f"<tr><th scope='row'>{escape_html(name)}</th>"
        + "".join(f"<td>{format_percent(t[i])}</td>" for t in tenths)
        + "</tr>"
        for i, (_, name) in enumerate(CATS)
    )
    table = (
        "<table><caption>Table 1. Share of apps by signature type of the newest release.</caption>"
        f"<thead>{head}</thead><tbody>{body}</tbody></table>"
        f"<p class=\"note\">Columns are all {fmt_int(n_active)} apps, the 500 and the 100 most installed, "
        f"and all apps weighted by Homebrew installs ({fmt_int(iw['total_installs_365d'])} in the last 365 days).</p>"
    )

    # HTTPS: one sentence
    fh, eh = agg["feed_https_active"], agg["enclosure_https_active"]
    f_t = tenths_lrm([float(fh.get(k, 0)) for k in ("true", "false", "unknown")])
    e_t = tenths_lrm([float(eh.get(k, 0)) for k in ("true", "false", "unknown")])
    https = (
        f"The update feed uses HTTPS for {fmt_int(fh['true'])} of {fmt_int(n_active)} apps ({format_percent(f_t[0])}); "
        f"the download link for {fmt_int(eh['true'])} ({format_percent(e_t[0])}), with {fmt_int(eh['false'])} ({format_percent(e_t[1])}) "
        f"on plain HTTP and {fmt_int(eh['unknown'])} ({format_percent(e_t[2])}) unclear."
    )

    # Stuck between DSA and EdDSA: prose
    n_eddsa_only = all_active.get("EdDSA", 0)
    n_both = agg["eddsa_newest_feed_still_has_dsa"]
    n_back = agg["dsa_only_newest_with_older_eddsa"]
    stuck = (
        "Some feeds still carry both kinds of signature. "
        f"{fmt_int(n_both)} of the {fmt_int(n_eddsa_only)} apps whose newest release is signed with EdDSA ({n_both / n_eddsa_only * 100:.1f}%) "
        "still have DSA in the feed, "
        f"and {fmt_int(n_back)} of the {fmt_int(n_dsa)} DSA-only apps ({n_back / n_dsa * 100:.1f}%) "
        "still has an older EdDSA-signed release in its feed."
    )

    n_failed = totals["failed"] + totals["no_items"]
    method = [
        f"Source: Homebrew apps that check for updates with a Sparkle feed ({fmt_int(totals['casks'])} apps; "
        f"{fmt_int(n_active)} had a readable feed and are still maintained).",
        "The newest release is picked by version number, then by date.",
        "Only the feed is read, not the app itself. A spot check of 24 popular apps found their built-in keys matched their feeds.",
        "Install counts are Homebrew's 365-day numbers and lean toward developer tools.",
        f"{fmt_int(n_failed)} feeds couldn't be read ({fmt_int(totals['failed'])} failed to download, {fmt_int(totals['no_items'])} were empty).",
    ]
    method_html = "".join(f"<li>{escape_html(m)}</li>" for m in method)

    why = (
        "<p>DSA and EdDSA can both be broken by a large enough quantum computer. To switch an app to a quantum-safe key, "
        "the developer has to ship the new key in an update signed with the old one, so that switch needs to happen "
        "before such a computer exists.</p>"
        f"<p>Sparkle is working on post-quantum signing with ML-DSA (<a href=\"{escape_html(FIPS204_URL)}\">FIPS 204</a>), tracked in "
        f"<a href=\"{escape_html(SPARKLE_ISSUE_URL)}\">issue #2970</a>. Until it ships, {'zero' if pq == 0 else fmt_int(pq)} is the expected count. "
        f"The number worth watching is the {p_dsa} still on DSA: those apps never finished the last upgrade.</p>"
    )

    census_day = date.fromisoformat(census_date)
    census_pretty = f"{census_day.day} {census_day:%B} {census_day.year}"

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Mac app update signing: a post-quantum baseline</title>
<style>{CSS}</style>
</head>
<body>
<main>
<h1>Mac app update signing: a post-quantum baseline</h1>
<p class="date">Snapshot of {escape_html(census_pretty)} \u00b7 {fmt_int(n_active)} apps that update through Sparkle</p>

<p>Most Mac apps outside the App Store update themselves with Sparkle. Each update is signed, and the app checks that signature against a key it ships with. I looked at the newest release of every Sparkle app listed in Homebrew to see how those updates are signed.</p>
<p>{headline}</p>

<h2>Signature type</h2>
<p>Share of apps by how their newest release is signed. The other columns of the table count only the most popular apps, or weight each app by Homebrew installs.</p>
{chart}
{table}

<h2>HTTPS</h2>
<p>{escape_html(https)}</p>

<h2>Stuck between DSA and EdDSA</h2>
<p>{escape_html(stuck)}</p>

<h2>Why it matters</h2>
{why}

<h2>Method</h2>
<ul>{method_html}</ul>

<footer>
<p>Data: {escape_html("data/" + agg_name)} \u00b7 Code: <a href="{REPO_URL}">github.com/inamis9/pqc-update-signing-census</a></p>
</footer>
</main>
</body>
</html>
"""
    low = doc.lower()
    for tok in FORBIDDEN:
        if tok in low:
            raise SystemExit("a name from the --forbidden file was found in the output; refusing to write")
    return doc


CSS = """
body{margin:0;background:#fff;color:#222;font:18px/1.6 Georgia,"Iowa Old Style","Times New Roman",serif}
main{max-width:680px;margin:0 auto;padding:40px 20px 56px}
h1{font-size:1.9rem;line-height:1.25;font-weight:normal;margin:0 0 .3rem}
h2{font-size:1.3rem;font-weight:normal;margin:2.2rem 0 .4rem}
p{margin:.8rem 0}
.date{font-size:.85rem;font-style:italic;color:#777;margin:0 0 1.6rem}
a{color:#b03a2e}
strong{color:#b03a2e}
svg.chart{width:100%;height:auto;display:block;margin:1rem 0}
svg text{font:14px Georgia,"Iowa Old Style","Times New Roman",serif;fill:#222}
svg rect.bar{fill:#aaa}
svg rect.hl{fill:#b03a2e}
table{border-collapse:collapse;width:100%;margin:1.4rem 0 .2rem;font-size:.9rem;border-top:2px solid #222;border-bottom:2px solid #222}
caption{caption-side:top;text-align:left;font-size:.8rem;color:#777;padding:0 0 .4rem}
th,td{padding:.2rem .5rem;text-align:right;font-weight:normal;font-variant-numeric:tabular-nums}
th[scope=row]{text-align:left;padding-left:0}
thead th{border-bottom:1px solid #222;font-style:italic;vertical-align:bottom}
.note{font-size:.8rem;color:#777;margin:.3rem 0 0}
ul{padding-left:1.3rem}
li{margin:.3rem 0}
footer{margin-top:2.6rem;padding-top:.8rem;border-top:1px solid #ccc;font-size:.8rem;color:#777}
footer p{margin:0}
footer a{color:#777}
@media (max-width:520px){
 body{font-size:17px}
 h1{font-size:1.55rem}
 table{font-size:.8rem}
 th,td{padding:.2rem .25rem}
}
"""


def main(argv):
    argv = list(argv)
    if "--forbidden" in argv:
        i = argv.index("--forbidden")
        if i + 1 >= len(argv):
            print("--forbidden needs a file path", file=sys.stderr)
            return 2
        with open(argv[i + 1], encoding="utf-8") as f:
            FORBIDDEN[:] = [ln.strip().lower() for ln in f if ln.strip()]
        del argv[i:i + 2]
    if len(argv) != 3:
        print("usage: python -I code/make_dashboard.py <aggregates.json> <output.html> [--forbidden <names.txt>]", file=sys.stderr)
        return 2
    src, dst = argv[1], argv[2]
    with open(src, encoding="utf-8") as f:
        agg = json.load(f)
    if os.path.exists(dst):
        print(f"refusing to overwrite existing file: {dst} (write the next version, vNN+1)", file=sys.stderr)
        return 1
    doc = build(agg, os.path.basename(src))
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    with open(dst, "x", encoding="utf-8", newline="\n") as f:
        f.write(doc)
    print(f"wrote {dst} ({len(doc):,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
