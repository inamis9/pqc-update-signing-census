"""Build the single-file HTML dashboard from the census aggregates JSON.

Usage (run with -I, stdlib only):
    python -I code/make_dashboard.py <aggregates.json> <output.html> [--forbidden <names.txt>]

--forbidden <names.txt> is optional: a text file with one name per line (case-insensitive). If any
name appears in the generated page, the build aborts and nothing is written. Without it the check is
skipped. Keep that file outside the repo if the names are sensitive.

Output is one self-contained HTML file: inline CSS, inline SVG, no JavaScript,
no external fonts/images/network requests. It contains aggregates only (no app,
vendor, cask or token names, no feed URLs). All numbers come from the JSON at
build time. Refuses to overwrite an existing output file.
"""
import html
import json
import os
import sys
from datetime import date

SPARKLE_ISSUE_URL = "https://github.com/sparkle-project/Sparkle/issues/2970"
FIPS204_URL = "https://csrc.nist.gov/pubs/fips/204/final"

# Fixed category order: (json key, display label, css class)
CATS = [
    ("EdDSA", "EdDSA", "c1"),
    ("EdDSA + legacy DSA", "EdDSA + legacy DSA", "c2"),
    ("DSA only (legacy)", "DSA only (legacy)", "c3"),
    ("no signature in feed", "No signature in feed", "c4"),
    ("other signature attribute", "Other", "c5"),
]

# Optional privacy guard: names read from --forbidden <path>, checked against the output at build.
FORBIDDEN = []


def esc(s):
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


def pct(t):
    return f"{t / 10:.1f}%"


def counts_for(d):
    return [float(d.get(k, 0)) for k, _, _ in CATS]


# ---------------------------------------------------------------- SVG pieces
def stacked_bar_svg(rows, label_w=250, bar_w=490, row_h=34, gap=14, classes=None, aria=""):
    """rows: list of (label, values, tenths). Returns an inline SVG string."""
    width = label_w + bar_w + 20
    height = len(rows) * (row_h + gap) + gap
    parts = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{esc(aria)}" class="chart">']
    for r, (label, values, tenths, cls_list, names) in enumerate(rows):
        y = gap + r * (row_h + gap)
        parts.append(f'<text x="{label_w - 10}" y="{y + row_h / 2 + 4}" text-anchor="end" class="rowlabel">{esc(label)}</text>')
        total = float(sum(values)) or 1.0
        x = float(label_w)
        for v, t, cls, name in zip(values, tenths, cls_list, names):
            w = v / total * bar_w
            if w <= 0:
                continue
            parts.append(
                f'<rect x="{x:.2f}" y="{y}" width="{w:.2f}" height="{row_h}" class="{cls}">'
                f'<title>{esc(name)}: {pct(t)}</title></rect>'
            )
            if w >= 40 and t > 0:
                parts.append(
                    f'<text x="{x + w / 2:.2f}" y="{y + row_h / 2 + 4}" text-anchor="middle" class="seglabel {cls}t">{pct(t)}</text>'
                )
            x += w
    parts.append("</svg>")
    return "\n".join(parts)


def legend_html(items):
    return '<ul class="legend">' + "".join(
        f'<li><span class="sw {cls}"></span>{esc(name)}</li>' for name, cls in items
    ) + "</ul>"


def count_bar_svg(items, label_w=420, bar_w=300, row_h=30, gap=16, aria=""):
    """items: list of (label, count, denominator, cls). Bar length = count/denominator."""
    width = label_w + bar_w + 130
    height = len(items) * (row_h + gap) + gap
    parts = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{esc(aria)}" class="chart">']
    for r, (label, count, denom, cls) in enumerate(items):
        y = gap + r * (row_h + gap)
        parts.append(f'<text x="{label_w - 10}" y="{y + row_h / 2 + 4}" text-anchor="end" class="rowlabel">{esc(label)}</text>')
        parts.append(f'<rect x="{label_w}" y="{y}" width="{bar_w}" height="{row_h}" class="track"></rect>')
        w = count / denom * bar_w if denom else 0
        if count > 0:
            w = max(w, 3.0)  # keep tiny non-zero counts visible
        parts.append(f'<rect x="{label_w}" y="{y}" width="{w:.2f}" height="{row_h}" class="{cls}"><title>{fmt_int(count)} of {fmt_int(denom)}</title></rect>')
        share = f"{count / denom * 100:.1f}%" if denom else "n/a"
        parts.append(
            f'<text x="{label_w + bar_w + 10}" y="{y + row_h / 2 + 4}" class="rowlabel strong">{fmt_int(count)} of {fmt_int(denom)} ({share})</text>'
        )
    parts.append("</svg>")
    return "\n".join(parts)


# ------------------------------------------------------------------- build
def build(agg, agg_name):
    totals = agg["totals"]
    defs = agg["definitions"]
    n_active = totals["active"]

    all_active = agg["newest_sig_active_casks"]
    top500 = agg["newest_sig_top500_active_by_installs"]
    top100 = agg["newest_sig_top100_active_by_installs"]
    iw = agg["newest_sig_install_weighted_active"]
    iw_shares = {k: v["share"] for k, v in iw["by_sig"].items()}
    iw_installs = {k: v["installs_365d"] for k, v in iw["by_sig"].items()}

    # Sanity: every label must be a known category and each group must add up to its total
    known = {k for k, _, _ in CATS}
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

    rows_def = [
        (f"All active apps (n={fmt_int(n_active)})", counts_for(all_active)),
        (f"Top 500 by installs (n={fmt_int(sum(top500.values()))})", counts_for(top500)),
        (f"Top 100 by installs (n={fmt_int(sum(top100.values()))})", counts_for(top100)),
        ("Install-weighted (365-day installs)", counts_for(iw_shares)),
    ]
    cls_list = [c for _, _, c in CATS]
    names = [n for _, n, _ in CATS]
    rows = []
    for label, vals in rows_def:
        t = tenths_lrm(vals)
        rows.append((label, vals, t, cls_list, names))

    all_t = rows[0][2]
    idx = {k: i for i, (k, _, _) in enumerate(CATS)}
    n_eddsa = all_active.get("EdDSA", 0) + all_active.get("EdDSA + legacy DSA", 0)
    n_dsa = all_active.get("DSA only (legacy)", 0)
    n_none = all_active.get("no signature in feed", 0)
    p_eddsa = pct(all_t[idx["EdDSA"]] + all_t[idx["EdDSA + legacy DSA"]])
    p_dsa = pct(all_t[idx["DSA only (legacy)"]])
    p_none = pct(all_t[idx["no signature in feed"]])
    pq = agg["post_quantum_signatures"]

    tiles = [
        (fmt_int(pq), "post-quantum update signatures found", "tile-pq"),
        (p_eddsa, f"of active apps sign the newest release with EdDSA ({fmt_int(n_eddsa)} apps, with or without legacy DSA)", ""),
        (p_dsa, f"sign with legacy DSA only ({fmt_int(n_dsa)} apps)", ""),
        (p_none, f"carry no signature in the feed ({fmt_int(n_none)} apps)", ""),
    ]
    tiles_html = "".join(
        f'<div class="tile {extra}"><div class="big">{esc(big)}</div><div class="lab">{esc(lab)}</div></div>'
        for big, lab, extra in tiles
    )

    chart1 = stacked_bar_svg(rows, aria="Newest-release signing method, as 100 percent stacked bars for four groups of apps")
    legend1 = legend_html([(n, c) for n, c in zip(names, cls_list)])

    # data table for chart 1
    th = "".join(f"<th scope='col'>{esc(n)}</th>" for n in names)
    trs = []
    for r, (label, vals, t, _, _) in enumerate(rows):
        if r == 3:
            cells = "".join(
                f"<td>{fmt_int(iw_installs.get(k, 0))}<br><span class='pc'>{pct(t[i])}</span></td>"
                for i, (k, _, _) in enumerate(CATS)
            )
            label_cell = f"{esc(label)}<br><span class='pc'>installs (total {fmt_int(iw['total_installs_365d'])})</span>"
        else:
            cells = "".join(
                f"<td>{fmt_int(vals[i])}<br><span class='pc'>{pct(t[i])}</span></td>" for i in range(len(CATS))
            )
            label_cell = esc(label)
        trs.append(f"<tr><th scope='row'>{label_cell}</th>{cells}</tr>")
    table1 = (
        "<table><caption>Counts (apps, or installs for the last row) and share of each group</caption>"
        f"<thead><tr><th scope='col'>Group</th>{th}</tr></thead><tbody>{''.join(trs)}</tbody></table>"
    )

    # chart 2: transport security
    def tri(d):
        v = [float(d.get("true", 0)), float(d.get("false", 0)), float(d.get("unknown", 0))]
        return v, tenths_lrm(v)

    fv, ft = tri(agg["feed_https_active"])
    ev, et = tri(agg["enclosure_https_active"])
    c2_cls = ["h1", "h2", "h3"]
    c2_names = ["HTTPS", "Not HTTPS", "Unknown"]
    rows2 = [
        ("Appcast feed URL", fv, ft, c2_cls, c2_names),
        ("Download (enclosure) URL", ev, et, c2_cls, c2_names),
    ]
    chart2 = stacked_bar_svg(rows2, aria="Share of active apps whose feed URL and download URL use HTTPS", row_h=30)
    legend2 = legend_html(list(zip(c2_names, c2_cls)))
    table2 = (
        "<table><caption>Transport security among active apps (counts and share)</caption>"
        "<thead><tr><th scope='col'>Link</th><th scope='col'>HTTPS</th><th scope='col'>Not HTTPS</th><th scope='col'>Unknown</th></tr></thead><tbody>"
        + "".join(
            f"<tr><th scope='row'>{esc(lab)}</th>"
            + "".join(f"<td>{fmt_int(v[i])}<br><span class='pc'>{pct(t[i])}</span></td>" for i in range(3))
            + "</tr>"
            for lab, v, t, _, _ in rows2
        )
        + "</tbody></table>"
    )

    # chart 3: half-finished migration
    n_eddsa_only_newest = all_active.get("EdDSA", 0)
    items3 = [
        ("Newest release EdDSA-only, but the feed still carries DSA",
         agg["eddsa_newest_feed_still_has_dsa"], n_eddsa_only_newest, "amber"),
        ("Newest release DSA-only, despite an older EdDSA item",
         agg["dsa_only_newest_with_older_eddsa"], n_dsa, "amber"),
    ]
    chart3 = count_bar_svg(items3, aria="Counts of feeds in a half-finished migration from DSA to EdDSA")
    note3 = (
        f"First bar: out of {fmt_int(n_eddsa_only_newest)} active apps whose newest release is EdDSA-signed with no DSA on it. "
        f"Second bar: out of {fmt_int(n_dsa)} active apps whose newest release is DSA-only."
    )

    # method / caveats
    caveats = [
        "<strong>Newest release.</strong> For each feed, the newest item is chosen by <code>sparkle:version</code>, then by <code>pubDate</code>. Its signature attributes are what is classified.",
        f"<strong>Active.</strong> {esc(defs['active'])}. That is {fmt_int(n_active)} of {fmt_int(totals['casks'])} casks "
        f"({fmt_int(totals['active_literal'])} with literal feed URLs and {fmt_int(totals['active_templated'])} with templated URLs resolved from Homebrew data). "
        f"Counts are per cask; {fmt_int(totals['active_unique_feeds'])} distinct feeds sit behind them.",
        "<strong>This reads the feed, not the app.</strong> A feed with no signature attribute may still be verified some other way, and a signed feed does not prove the installed app checks the signature.",
        "<strong>Homebrew installs are a skewed proxy.</strong> The top-N groups and the install-weighted bar use 365-day Homebrew cask installs, which likely over-represent developer-oriented tools and do not count App Store or direct-download installs.",
        "<strong>Failures.</strong> "
        f"{fmt_int(totals['fetched_ok'])} feeds fetched OK, {fmt_int(totals['failed'])} failed to fetch and {fmt_int(totals['no_items'])} had no items, so those are not classified. "
        + (
            "Failures by HTTP status: "
            + ", ".join(f"{esc(k)}: {fmt_int(v)}" for k, v in sorted(agg["http_failures_by_status"].items()))
            + " (000 means no HTTP response, for example a connection error). "
        )
        + "Some fetched feeds are excluded as deprecated or disabled casks.",
        "<strong>Post-quantum detection.</strong> "
        f"{esc(defs['post_quantum_signatures'])} A count of {fmt_int(pq)} means no such names were found, not that no vendor is working on it.",
        "<strong>Scope.</strong> Aggregates only. No individual apps or vendors are named here.",
    ]
    caveats_html = "".join(f"<li>{c}</li>" for c in caveats)

    meaning = (
        f"<p>Every signature counted here, DSA and EdDSA alike, can be forged by a large quantum computer running Shor's algorithm. "
        f"The post-quantum count is {fmt_int(pq)}, so this page is a baseline taken before the main framework supports anything better.</p>"
        f"<p>Sparkle, the framework behind these feeds, is working on post-quantum signing (ML-DSA, "
        f"<a href=\"{esc(FIPS204_URL)}\">FIPS 204</a>, combined with EdDSA in a hybrid) in "
        f"<a href=\"{esc(SPARKLE_ISSUE_URL)}\">issue #2970</a>, planned for milestone 2.12. It has not shipped.</p>"
        f"<p>Apps have a deadline. An installed app trusts the key it already has, so each app must ship a new pinned key, signed with the old one, "
        f"before a quantum computer capable of breaking that key exists. After that, the update channel itself can be hijacked.</p>"
        f"<p>The last migration is also unfinished. {fmt_int(n_dsa)} active apps ({p_dsa}) still sign their newest release with DSA only, "
        f"years after EdDSA became the norm, which suggests the installed base can take a long time to move.</p>"
    )

    inputs = ", ".join(esc(x) for x in agg.get("inputs", []))
    outputs = ", ".join(esc(x) for x in agg.get("outputs", []))
    built = date.today().isoformat()

    css = CSS
    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>How auto-updating Mac apps sign their updates: a post-quantum baseline</title>
<style>{css}</style>
</head>
<body>
<main>
<header>
<h1>How auto-updating Mac apps sign their updates: a post-quantum baseline</h1>
<p class="sub">Census of {esc(census_date)}. Scope: {fmt_int(totals['casks'])} Homebrew casks with Sparkle feeds, {fmt_int(n_active)} active apps with readable feeds.</p>
</header>

<section aria-label="Headline numbers">
<div class="tiles">{tiles_html}</div>
</section>

<section>
<h2>1. How the newest release is signed</h2>
<p class="desc">Each bar adds up to 100%. The groups differ in how apps are weighted: every app counts once, only the most-installed apps count, or each app counts in proportion to its Homebrew installs.</p>
{chart1}
{legend1}
{table1}
</section>

<section>
<h2>2. Transport security</h2>
<p class="desc">Among the {fmt_int(n_active)} active apps: does the feed URL, and the download URL of the newest release, use HTTPS?</p>
{chart2}
{legend2}
{table2}
</section>

<section>
<h2>3. The half-finished migration</h2>
<p class="desc">Some feeds are caught between DSA and EdDSA.</p>
{chart3}
<p class="note">{note3}</p>
</section>

<section class="means">
<h2>What this means</h2>
{meaning}
</section>

<section class="method">
<h2>Method and caveats</h2>
<ul>{caveats_html}</ul>
</section>

<footer>
<p>Data: aggregates file <code>{esc(agg_name)}</code>, built from <code>{inputs}</code>. Companion output: <code>{outputs}</code>.</p>
<p>Census data generated {esc(agg.get('generated', ''))}. Dashboard built {esc(built)}. No scripts, fonts, images or network requests are used on this page.</p>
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
:root{
 color-scheme: light dark;
 --bg:#ffffff; --fg:#1b1f24; --muted:#59636e; --card:#f3f5f8; --line:#d0d7de; --link:#0b5cad;
 --c1:#1f5fa8; --c1t:#ffffff;
 --c2:#8fbde8; --c2t:#10243a;
 --c3:#e69f00; --c3t:#2a1d00;
 --c4:#9aa0a8; --c4t:#14171a;
 --c5:#8a5db0; --c5t:#ffffff;
 --h1:#1f5fa8; --h1t:#ffffff;
 --h2:#e69f00; --h2t:#2a1d00;
 --h3:#9aa0a8; --h3t:#14171a;
 --track:#e6e9ee;
}
@media (prefers-color-scheme: dark){
 :root{
  --bg:#0f1318; --fg:#e6e9ee; --muted:#9aa5b1; --card:#1a2028; --line:#344050; --link:#7db7f0;
  --c1:#4a8fd8; --c1t:#08121f;
  --c2:#a9cdee; --c2t:#0b1a2b;
  --c3:#f0b429; --c3t:#241800;
  --c4:#7b828c; --c4t:#ffffff;
  --c5:#b48be0; --c5t:#160a26;
  --h1:#4a8fd8; --h1t:#08121f;
  --h2:#f0b429; --h2t:#241800;
  --h3:#7b828c; --h3t:#ffffff;
  --track:#232b35;
 }
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
main{max-width:920px;margin:0 auto;padding:28px 18px 48px}
h1{font-size:1.8rem;line-height:1.2;margin:0 0 .4rem}
h2{font-size:1.25rem;margin:2.2rem 0 .4rem}
.sub{color:var(--muted);margin:0 0 1.4rem}
.desc,.note{color:var(--muted);margin:.2rem 0 .8rem}
a{color:var(--link)}
code{font-size:.9em;word-break:break-all}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px}
.tile{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}
.tile .big{font-size:2.4rem;font-weight:700;line-height:1.1}
.tile .lab{color:var(--muted);font-size:.92rem;margin-top:.3rem}
.tile-pq .big{color:var(--c1)}
svg.chart{width:100%;height:auto;display:block}
svg text{font:13px system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;fill:var(--fg)}
svg .rowlabel{font-size:13px}
svg .strong{font-weight:600}
svg .seglabel{font-weight:600;font-size:12.5px}
svg rect{stroke:var(--bg);stroke-width:1}
svg rect.track{fill:var(--track);stroke:none}
rect.c1,.sw.c1{fill:var(--c1);background:var(--c1)}
rect.c2,.sw.c2{fill:var(--c2);background:var(--c2)}
rect.c3,.sw.c3{fill:var(--c3);background:var(--c3)}
rect.c4,.sw.c4{fill:var(--c4);background:var(--c4)}
rect.c5,.sw.c5{fill:var(--c5);background:var(--c5)}
rect.h1,.sw.h1{fill:var(--h1);background:var(--h1)}
rect.h2,.sw.h2{fill:var(--h2);background:var(--h2)}
rect.h3,.sw.h3{fill:var(--h3);background:var(--h3)}
rect.amber{fill:var(--c3)}
svg text.c1t{fill:var(--c1t)} svg text.c2t{fill:var(--c2t)} svg text.c3t{fill:var(--c3t)}
svg text.c4t{fill:var(--c4t)} svg text.c5t{fill:var(--c5t)}
svg text.h1t{fill:var(--h1t)} svg text.h2t{fill:var(--h2t)} svg text.h3t{fill:var(--h3t)}
.legend{list-style:none;display:flex;flex-wrap:wrap;gap:6px 18px;padding:0;margin:.6rem 0 1rem;font-size:.92rem}
.legend .sw{display:inline-block;width:14px;height:14px;border-radius:3px;margin-right:6px;vertical-align:-2px}
table{border-collapse:collapse;width:100%;font-size:.88rem;margin:.4rem 0}
caption{text-align:left;color:var(--muted);padding:.3rem 0}
th,td{border-bottom:1px solid var(--line);padding:6px 8px;text-align:right;vertical-align:top}
th[scope=row],thead th:first-child{text-align:left}
thead th{font-weight:600}
.pc{color:var(--muted)}
.means p{margin:.5rem 0}
.method ul{padding-left:1.2rem}
.method li{margin:.45rem 0}
footer{margin-top:2.4rem;padding-top:1rem;border-top:1px solid var(--line);color:var(--muted);font-size:.85rem}
@media (max-width:620px){
 h1{font-size:1.45rem}
 table{display:block;overflow-x:auto}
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
