"""Reclassify saved appcasts without refetching. Picks the newest item by sparkle:version,
then by pubDate, then file order.

Usage: python -I classify.py <census_v0.csv> <raw dir> <out.csv>

Refuses to run if out.csv already exists (never overwrites; write the next version).
"""
import csv, re, sys
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin

src, raw_dir, out = sys.argv[1:4]
raw_dir = Path(raw_dir)
if Path(out).exists():
    sys.exit(f"error: out CSV already exists, refusing to overwrite: {out}")
item_re = re.compile(r"<item\b.*?</item>", re.S | re.I)
ver_re = re.compile(r'sparkle:version\s*=\s*["\']([^"\']+)|<sparkle:version>\s*([^<]+)<', re.I)
pub_re = re.compile(r"<pubDate>(.*?)</pubDate>", re.S | re.I)
enc_re = re.compile(r"<enclosure\b[^>]*>", re.S | re.I)
url_attr = re.compile(r'\burl\s*=\s*["\']([^"\']+)', re.I)


def vkey(it):
    m = ver_re.search(it)
    if not m:
        return None
    v = (m.group(1) or m.group(2)).strip()
    parts = re.findall(r"\d+", v)
    return tuple(int(p) for p in parts) if parts else None


def pkey(it):
    m = pub_re.search(it)
    try:
        return parsedate_to_datetime(m.group(1).strip()).timestamp()
    except Exception:
        return None


def newest(items):
    vs = [vkey(i) for i in items]
    if all(v is not None for v in vs):
        return max(zip(vs, items))[1], "sparkle:version"
    ps = [pkey(i) for i in items]
    if all(p is not None for p in ps):
        return max(zip(ps, items))[1], "pubDate"
    return items[0], "first"


_cdata_re = re.compile(r"<!\[CDATA\[.*?\]\]>|<!--.*?-->", re.S)
_tag_re = re.compile(r"<([A-Za-z_][^\s<>/=]*)((?:\s+[^<>]*?)?)\s*/?>", re.S)
_attr_re = re.compile(r"([^\s=<>\"']+)\s*=\s*(?:\"[^\"]*\"|'[^']*')")
# Names containing "signature" that are not signatures: a boolean flag and a public key.
SIG_IGNORE = {"sparkle:validatebundlecodesignature", "sparkle:edsignaturekey"}


def other_sig_names(it):
    """Names of XML attributes/elements in the item containing 'signature', minus the standard
    sparkle:edSignature / sparkle:dsaSignature and the ignored non-signature names.
    CDATA and comments are skipped so release-note HTML does not count."""
    body = _cdata_re.sub("", it)
    found = []
    for m in _tag_re.finditer(body):
        names = [m.group(1)] + _attr_re.findall(m.group(2))
        for n in names:
            nl = n.lower()
            if "signature" not in nl or nl in SIG_IGNORE:
                continue
            if n in ("sparkle:edSignature", "sparkle:dsaSignature"):
                continue
            if n not in found:
                found.append(n)
    return found


def sig(it):
    ed, dsa = "sparkle:edSignature" in it, "sparkle:dsaSignature" in it
    if ed and dsa:
        return "EdDSA + legacy DSA"
    if ed:
        return "EdDSA"
    if dsa:
        return "DSA only (legacy)"
    if other_sig_names(it):
        return "other signature attribute"
    return "no signature in feed"


with open(src, encoding="utf-8", newline="") as f:
    rows = list(csv.DictReader(f))
for r in rows:
    r["other_sig_attrs"] = ""
    if r["status"] != "ok":
        continue
    body = (raw_dir / (r["token"] + ".xml")).read_text(encoding="utf-8", errors="replace")
    items = item_re.findall(body)
    it, how = newest(items)
    em = enc_re.search(it)
    um = url_attr.search(em.group(0)) if em else None
    r.update(newest_sig=sig(it), newest_picked_by=how,
             enclosure_https=urljoin(r["final_url"], um.group(1)).startswith("https://") if um else "",
             other_sig_attrs=";".join(other_sig_names(it)))

with open(out, "x", encoding="utf-8", newline="") as f:   # "x": fail rather than overwrite
    w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
    w.writeheader(); w.writerows(rows)
print("wrote", len(rows))
