"""Find Homebrew casks whose livecheck uses a Sparkle appcast and record the feed URL.

Usage: python3 -I extract_sparkle.py <hb-cask dir> <cask.json> <analytics.json> <out.csv>
"""
import csv, json, re, sys
from pathlib import Path

cask_dir, cask_json, analytics_json, out = sys.argv[1:5]

meta = {c["token"]: c for c in json.load(open(cask_json))}
installs = {}
for it in json.load(open(analytics_json))["items"]:
    installs[it["cask"]] = int(it["count"].replace(",", ""))

block_re = re.compile(r"livecheck do(.*?)\n\s*end", re.S)
url_re = re.compile(r'^\s*url\s+(.+)$', re.M)

rows = []
for rb in sorted(Path(cask_dir).rglob("*.rb")):
    src = rb.read_text(errors="replace")
    m = block_re.search(src)
    if not m or "strategy :sparkle" not in m.group(1):
        continue
    token = rb.stem
    um = url_re.search(m.group(1))
    raw = um.group(1).strip() if um else ""
    feed, note = "", ""
    if raw.startswith('"') and raw.count('"') >= 2:
        feed = raw.split('"')[1]
        if "#{" in feed:
            note = "interpolated"
    elif raw.startswith(":"):
        note = "symbol " + raw.split(",")[0]
        c = meta.get(token, {})
        if raw.startswith(":url"):
            feed = c.get("url", "")
        elif raw.startswith(":homepage"):
            feed = c.get("homepage", "")
    else:
        note = "unparsed"
    c = meta.get(token, {})
    rows.append({
        "token": token,
        "name": (c.get("name") or [""])[0],
        "feed_url": feed,
        "parse_note": note,
        "installs_365d": installs.get(token, 0),
        "deprecated": c.get("deprecated", False),
        "disabled": c.get("disabled", False),
    })

with open(out, "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
    w.writeheader()
    w.writerows(rows)

usable = [r for r in rows if r["feed_url"] and not r["parse_note"]]
print(f"sparkle casks: {len(rows)}; literal feed URLs: {len(usable)}")
from collections import Counter
print(Counter(r["parse_note"] for r in rows))
