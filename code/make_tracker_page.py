"""Build the weekly tracker page from the tracker aggregates files (counts only; no app names).

Usage: python -I code/make_tracker_page.py [--in DIR] [--out FILE] [--forbidden NAMES.txt]

--in DIR            folder with *_tracker-aggregates_*.json (default: data/tracker)
--out FILE          output HTML (default: docs/tracker/index.html)
--forbidden FILE    one name per line (case-insensitive); refuses to write if any appears in the page

If several files share a date, the highest version number is used. Self-contained: inline CSS and SVG,
no scripts, no external requests (links only).
"""
import argparse, html, json, re, sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ML = ("EdDSA + ML-DSA", "ML-DSA only")
# (key in aggregates "classes", label, css class); order is the table and chart order
SERIES = [("EdDSA", "EdDSA", "s1"), ("EdDSA + legacy DSA", "EdDSA + DSA", "s2"),
          ("DSA only (legacy)", "DSA only", "hl"), ("no signature in feed", "No signature", "s3"),
          ("ML-DSA", "ML-DSA (any)", "s4"), ("other signature attribute", "Other", "s5")]
CSS = """body{margin:0;background:#fff;color:#222;font:18px/1.6 Georgia,"Iowa Old Style","Times New Roman",serif}
main{max-width:680px;margin:0 auto;padding:40px 20px 56px}
h1{font-size:1.9rem;line-height:1.25;font-weight:normal;margin:0 0 .3rem}
h2{font-size:1.3rem;font-weight:normal;margin:2.2rem 0 .4rem}
p{margin:.8rem 0}
.date{font-size:.85rem;font-style:italic;color:#777;margin:0 0 1.6rem}
a{color:#b03a2e}
strong{color:#b03a2e}
svg.chart{width:100%;height:auto;display:block;margin:1rem 0}
svg text{font:13px Georgia,"Iowa Old Style","Times New Roman",serif;fill:#222}
svg text.ax{fill:#777;font-size:12px}
svg line.grid{stroke:#ddd;stroke-width:1}
svg .ln{fill:none;stroke-width:2}
svg .s1{stroke:#444;fill:#444}
svg .s2{stroke:#888;fill:#888}
svg .hl{stroke:#b03a2e;fill:#b03a2e}
svg .s3{stroke:#bbb;fill:#bbb}
svg .s4{stroke:#1f6f8b;fill:#1f6f8b}
svg .s5{stroke:#d9a441;fill:#d9a441}
svg .ln.s1,svg .ln.s2,svg .ln.hl,svg .ln.s3,svg .ln.s4,svg .ln.s5{fill:none}
table{border-collapse:collapse;width:100%;margin:1.4rem 0 .2rem;font-size:.85rem;border-top:2px solid #222;border-bottom:2px solid #222}
caption{caption-side:top;text-align:left;font-size:.8rem;color:#777;padding:0 0 .4rem}
th,td{padding:.2rem .4rem;text-align:right;font-weight:normal;font-variant-numeric:tabular-nums}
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
 table{font-size:.7rem}
 th,td{padding:.2rem .2rem}
}
"""


def escape_html(s):
    """Make any value safe to place inside HTML text or an attribute."""
    return html.escape(str(s), quote=True)


def load_weekly_files(in_dir):
    """Read every weekly aggregates file; if a date has several versions, keep the latest."""
    best = {}
    for p in sorted(Path(in_dir).glob("*_tracker-aggregates_v*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        best[d["date"]] = (p.name, d)          # later version of the same date wins (sorted by name)
    return [best[k] for k in sorted(best)]


def class_counts(d):
    """Per-class app counts for one week, with all ML-DSA variants merged into one."""
    c = d["classes"]
    out = {k: c.get(k, 0) for k, _, _ in SERIES if k != "ML-DSA"}
    out["ML-DSA"] = sum(c.get(k, 0) for k in ML)
    return out


def fmt_date(iso):
    y, m, dd = map(int, iso.split("-"))
    return f"{dd} {date(y, m, dd).strftime('%B')} {y}"


def chart(weeks):
    W, H, L, R, T, B = 575, 240, 44, 120, 14, 34
    pw, ph = W - L - R, H - T - B
    n = len(weeks)
    xs = [L + (pw / 2 if n == 1 else pw * i / (n - 1)) for i in range(n)]
    ymax = 100.0
    def y(v):
        return T + ph * (1 - v / ymax)
    parts = [f'<svg viewBox="0 0 {W} {H}" class="chart" role="img" aria-label="{escape_html(chart_alt(weeks))}">']
    for g in (0, 25, 50, 75, 100):
        parts.append(f'<line x1="{L}" x2="{L + pw}" y1="{y(g):.1f}" y2="{y(g):.1f}" class="grid"></line>')
        parts.append(f'<text x="{L - 6}" y="{y(g) + 4:.1f}" text-anchor="end" class="ax">{g}%</text>')
    for x, (_, d) in zip(xs, weeks):
        parts.append(f'<text x="{x:.1f}" y="{H - 12}" text-anchor="middle" class="ax">{escape_html(d["date"])}</text>')
    labels = []
    for key, label, cls in SERIES:
        vals = []
        for (_, d) in weeks:
            act = d["active"]
            vals.append(100.0 * class_counts(d)[key] / act if act else 0.0)
        pts = " ".join(f"{x:.1f},{y(v):.1f}" for x, v in zip(xs, vals))
        if n > 1:
            parts.append(f'<polyline points="{pts}" class="ln {cls}"></polyline>')
        for x, v in zip(xs, vals):
            parts.append(f'<circle cx="{x:.1f}" cy="{y(v):.1f}" r="3.5" class="{cls}"></circle>')
        labels.append([y(vals[-1]), label, vals[-1]])
    labels.sort()
    for i in range(1, len(labels)):                     # keep end labels from overlapping
        labels[i][0] = max(labels[i][0], labels[i - 1][0] + 15)
    limit = T + ph + 4                                  # then keep the lowest label inside the chart
    for i in range(len(labels) - 1, -1, -1):
        labels[i][0] = min(labels[i][0], limit)
        limit = labels[i][0] - 15
    for ly, label, v in labels:
        parts.append(f'<text x="{L + pw + 12}" y="{ly + 4:.1f}">{escape_html(label)} {v:.1f}%</text>')
    parts.append("</svg>")
    return "\n".join(parts)


def chart_alt(weeks):
    bits = []
    for _, d in weeks:
        c = class_counts(d)
        bits.append(f'{d["date"]}: ' + ", ".join(f'{lab} {100.0 * c[k] / d["active"]:.1f}%'
                                                 for k, lab, _ in SERIES if d["active"]))
    return "Share of active apps by signature type of the newest release, by week. " + "; ".join(bits)


def weekly_table(weeks):
    head = "".join(f"<th scope='col'>{escape_html(lab)}</th>" for _, lab, _ in SERIES)
    rows = []
    for _, d in reversed(weeks):
        c = class_counts(d)
        cells = "".join(f"<td>{c[k]:,}</td>" for k, _, _ in SERIES)
        rows.append(f"<tr><th scope='row'>{escape_html(d['date'])}</th><td>{d['active']:,}</td>{cells}"
                    f"<td>{d['fetch_failures']:,}</td></tr>")
    return ("<table><caption>Table 1. Active apps by signature type of the newest release, by week.</caption>"
            f"<thead><tr><th scope='col'>Week</th><th scope='col'>Active</th>{head}"
            "<th scope='col'>Failed</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table>")


def transitions_section(weeks):
    _, d = weeks[-1]
    t = d.get("transitions")
    if not t:
        return ("<p>No comparison with an earlier week yet. Weekly re-runs start after the baseline, "
                "and changes appear from the second re-run on.</p>")
    rows = [f"<tr><th scope='row'>{escape_html(k)}</th><td>{v:,}</td></tr>" for k, v in t["changed"].items()]
    if not rows:
        rows.append("<tr><th scope='row'>No app changed signature type</th><td>0</td></tr>")
    rows += [f"<tr><th scope='row'>Newly in the census</th><td>{t['new_in_census']:,}</td></tr>",
             f"<tr><th scope='row'>No longer in the census</th><td>{t['left_census']:,}</td></tr>",
             f"<tr><th scope='row'>First seen with ML-DSA</th><td>{t['first_mldsa']:,}</td></tr>",
             f"<tr><th scope='row'>Unchanged</th><td>{t['unchanged']:,}</td></tr>"]
    return (f"<p>Changes between {escape_html(fmt_date(t['compared_with']))} and {escape_html(fmt_date(d['date']))}, "
            "counted per app. Apps are never named.</p>"
            f"<table><caption>Table 2. Apps by change in signature type, latest week.</caption>"
            "<thead><tr><th scope='col'>Change</th><th scope='col'>Apps</th></tr></thead><tbody>"
            + "".join(rows) + "</tbody></table>")


def build(weeks):
    n = len(weeks)
    last = weeks[-1][1]
    c = class_counts(last)
    ml = c["ML-DSA"]
    if n == 1:
        status = ("Only the baseline is in so far. Weekly re-runs start after the baseline, "
                  "so the chart below is a single point.")
    else:
        status = f"{n} weekly data points so far, from {fmt_date(weeks[0][1]['date'])}."
    if ml:
        headline = (f"<strong>{ml:,}</strong> of {last['active']:,} apps now have an ML-DSA signature on their "
                    "newest release.")
    else:
        headline = (f"<strong>None</strong> of the {last['active']:,} apps has an ML-DSA signature on its "
                    "newest release yet.")
    body = f"""<h1>Mac app update signing: weekly tracker</h1>
<p class="date">Latest run {escape_html(fmt_date(last['date']))} · {last['active']:,} apps that update through Sparkle</p>

<p>The <a href="../">baseline census</a> looked once at how Sparkle apps in Homebrew sign their updates. This page repeats that count every week to show whether anything moves, in particular whether any app starts signing with a post-quantum algorithm. Only counts are published, never app names.</p>
<p>{headline} {escape_html(status)}</p>

<h2>Share by signature type</h2>
<p>Share of active apps by how the newest release in the feed is signed. "ML-DSA (any)" adds the two classes with an ML-DSA signature, with or without EdDSA.</p>
{chart(weeks)}
{weekly_table(weeks)}
<p class="note">Active means the feed downloaded, had releases, and the Homebrew cask is neither deprecated nor disabled. "Failed" counts feeds that did not download that week.</p>

<h2>Changes since the previous week</h2>
{transitions_section(weeks)}

<h2>Notes</h2>
<ul><li>ML-DSA attribute names follow the Sparkle 2.12 draft in <a href="https://github.com/sparkle-project/Sparkle/issues/2970">issue #2970</a>. If the released names differ, the counts are corrected and the change is noted here.</li><li>An app that only fails to download for a week keeps its previous state and is not counted as having left.</li><li>Only the feed is read, not the app itself, and Homebrew coverage leans toward developer tools. The <a href="../">baseline page</a> has the full method.</li></ul>

<footer>
<p>Data: data/tracker/ · Code: <a href="https://github.com/inamis9/pqc-update-signing-census">github.com/inamis9/pqc-update-signing-census</a></p>
</footer>"""
    return (f'<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f"<title>Mac app update signing: weekly tracker</title>\n<style>\n{CSS}</style>\n</head>\n"
            f"<body>\n<main>\n{body}\n</main>\n</body>\n</html>\n")


def main():
    ap = argparse.ArgumentParser(description="Build the tracker page.")
    ap.add_argument("--in", dest="in_dir", default=str(ROOT / "data" / "tracker"))
    ap.add_argument("--out", default=str(ROOT / "docs" / "tracker" / "index.html"))
    ap.add_argument("--forbidden", help="text file, one name per line")
    args = ap.parse_args()
    weeks = load_weekly_files(args.in_dir)
    if not weeks:
        sys.exit(f"error: no *_tracker-aggregates_*.json in {args.in_dir}")
    page = build(weeks)
    if args.forbidden:
        names = [ln.strip().lower() for ln in Path(args.forbidden).read_text(encoding="utf-8").splitlines()
                 if ln.strip()]
        low = page.lower()
        if any(nm in low for nm in names):
            sys.exit("error: a name from the --forbidden file was found in the page; refusing to write")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8", newline="\n")
    print(f"wrote {out} ({len(page.encode('utf-8')):,} bytes, {len(weeks)} week(s))")


if __name__ == "__main__":
    main()
