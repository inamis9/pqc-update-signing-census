"""Combine the literal and templated census results into one file plus a counts-only aggregates JSON.

Usage: python -I combine_census.py <results.csv> <templated_results.csv> <out_combined.csv> <out_aggregates.json>

Inputs are classify.py outputs. Adds columns: source (literal/templated), active, feed_key, dup_of.
  active   = status == "ok" and deprecated == "False" and disabled == "False"
             (the rule that reproduces v1's 812 active apps from the v1 file)
  feed_key = final_url lower-cased with the scheme stripped
  dup_of   = among ACTIVE rows only (the same pool as active_unique_feeds): token of the highest-install
             active cask sharing that feed_key; empty for that cask itself and for every inactive row
             (ties go to the row that comes first in the input)
The aggregates JSON holds counts only: no app, vendor or token names.
Refuses to overwrite either output (write the next version number instead).
"""
import csv, json, re, sys
from collections import Counter
from datetime import date
from pathlib import Path

if len(sys.argv) != 5:
    sys.exit(__doc__)
res_p, tmpl_p, out_csv, out_json = sys.argv[1:5]
for o in (out_csv, out_json):
    if Path(o).exists():
        sys.exit(f"error: output already exists, refusing to overwrite: {o}")


def read_csv(p):
    """Return (rows as dicts, column names) for one CSV file."""
    with open(p, encoding="utf-8", newline="") as f:
        rd = csv.DictReader(f)
        return list(rd), list(rd.fieldnames)


lit, lit_cols = read_csv(res_p)
tmpl, tmpl_cols = read_csv(tmpl_p)
for r in lit:
    r["source"] = "literal"
for r in tmpl:
    r["source"] = "templated"
cols = list(lit_cols) + [c for c in tmpl_cols if c not in lit_cols]
# keep other_sig_attrs as the last census column, then the added columns
cols = [c for c in cols if c != "other_sig_attrs"] + ["other_sig_attrs"]
cols += ["source", "active", "feed_key", "dup_of"]
rows = lit + tmpl

seen_tokens = Counter(r["token"] for r in rows)
dups = [t for t, n in seen_tokens.items() if n > 1]
if dups:
    sys.exit(f"error: token appears in both inputs or twice: {dups[:5]}")


def installs(r):
    """365-day install count for a row, or 0 when it is missing or not a number."""
    try:
        return int(r["installs_365d"])
    except ValueError:
        return 0


for r in rows:
    r["active"] = str(r["status"] == "ok" and r["deprecated"] == "False" and r["disabled"] == "False")
    r["feed_key"] = re.sub(r"^[a-z][a-z0-9+.-]*://", "", r["final_url"].strip().lower())
    r["dup_of"] = ""
    for c in cols:
        r.setdefault(c, "")

# dup_of: active rows only, same pool as active_unique_feeds. Canonical = highest installs per
# feed_key (stable: first in input wins ties). Inactive rows keep dup_of "".
canon = {}
for r in rows:
    k = r["feed_key"]
    if r["active"] == "True" and k and (k not in canon or installs(r) > installs(canon[k])):
        canon[k] = r
for r in rows:
    if r["active"] != "True" or not r["feed_key"]:
        continue
    c = canon[r["feed_key"]]
    if c is not r:
        r["dup_of"] = c["token"]

with open(out_csv, "x", encoding="utf-8", newline="") as f:
    w = csv.DictWriter(f, fieldnames=cols)
    w.writeheader()
    w.writerows(rows)

# ---- aggregates ----
active = [r for r in rows if r["active"] == "True"]
by_inst = sorted(active, key=inst, reverse=True)       # stable sort: ties keep input order
uniq = {}
for r in by_inst:                                      # highest-install active cask represents each feed
    uniq.setdefault(r["feed_key"], r)
active_unique = list(uniq.values())


def count_by_signature(rs):
    """How many rows have each newest-release signature class, sorted by class name."""
    return dict(sorted(Counter(r["newest_sig"] for r in rs).items()))


def count_true_false(rs, col):
    """Count 'True', 'False' and anything else ('unknown') in one column."""
    c = Counter(r[col] for r in rs)
    return {"true": c.get("True", 0), "false": c.get("False", 0), "unknown": len(rs) - c.get("True", 0) - c.get("False", 0)}


total_inst = sum(installs(r) for r in active)
weighted = {}
for s in sorted({r["newest_sig"] for r in active}):
    n = sum(installs(r) for r in active if r["newest_sig"] == s)
    weighted[s] = {"installs_365d": n, "share": round(n / total_inst, 6) if total_inst else None}

PQ = re.compile(r"ml[-_ ]?dsa|slh[-_ ]?dsa|sphincs|dilithium|falcon|xmss|(?<![a-z])lms(?![a-z])", re.I)
pq = [r for r in active if r["other_sig_attrs"] and PQ.search(r["other_sig_attrs"].replace(";", " "))]

failed = [r for r in rows if r["status"] == "fetch failed or not an appcast"]
agg = {
    "generated": date.today().isoformat(),
    "inputs": [Path(res_p).name, Path(tmpl_p).name],
    "outputs": [Path(out_csv).name, Path(out_json).name],
    "definitions": {
        "active": "status ok and deprecated False and disabled False",
        "active_unique_feeds": "distinct feed_key (final_url lower-cased, scheme stripped) among active casks; the highest-install cask represents each feed",
        "dsa_only_newest_with_older_eddsa": "newest_sig is 'DSA only (legacy)' and any_eddsa is True",
        "eddsa_newest_feed_still_has_dsa": "newest_sig is 'EdDSA' (no DSA on newest item) and any_dsa is True",
        "other_signature_attribute_active": "active casks whose newest item has ANY extra signature-like attribute or element name (one containing 'signature', other than sparkle:edSignature, sparkle:dsaSignature and the ignored non-signature names), including casks that also carry standard EdDSA/DSA signatures. This differs from newest_sig 'other signature attribute', which counts only feeds with no standard signature.",
        "post_quantum_signatures": "active casks whose other_sig_attrs (attribute/element names in the newest item) match ml-dsa, slh-dsa, sphincs, dilithium, falcon, xmss or lms. Detection relies on attribute/element names containing 'signature' (that is how other_sig_attrs is built) plus post-quantum term matching on those names; a post-quantum signature under a name without 'signature' would be missed. Names only; values are not in the CSV.",
    },
    "totals": {
        "casks": len(rows),
        "casks_literal": len(lit),
        "casks_templated": len(tmpl),
        "fetched_ok": sum(r["status"] == "ok" for r in rows),
        "failed": len(failed),
        "no_items": sum(r["status"] == "no items" for r in rows),
        "active": len(active),
        "active_literal": sum(r["source"] == "literal" for r in active),
        "active_templated": sum(r["source"] == "templated" for r in active),
        "active_unique_feeds": len(active_unique),
    },
    "newest_sig_active_casks": count_by_signature(active),
    "newest_sig_active_unique_feeds": count_by_signature(active_unique),
    "newest_sig_top100_active_by_installs": count_by_signature(by_inst[:100]),
    "newest_sig_top500_active_by_installs": count_by_signature(by_inst[:500]),
    "newest_sig_install_weighted_active": {"total_installs_365d": total_inst, "by_sig": weighted},
    "feed_https_active": count_true_false(active, "feed_https"),
    "enclosure_https_active": count_true_false(active, "enclosure_https"),
    "any_eddsa_active": count_true_false(active, "any_eddsa"),
    "any_dsa_active": count_true_false(active, "any_dsa"),
    "dsa_only_newest_with_older_eddsa": sum(r["newest_sig"] == "DSA only (legacy)" and r["any_eddsa"] == "True" for r in active),
    "eddsa_newest_feed_still_has_dsa": sum(r["newest_sig"] == "EdDSA" and r["any_dsa"] == "True" for r in active),
    "other_signature_attribute_active": sum(bool(r["other_sig_attrs"]) for r in active),
    "post_quantum_signatures": len(pq),
    "http_failures_by_status": dict(sorted(Counter(r["http_status"] or "none" for r in failed).items())),
}
with open(out_json, "x", encoding="utf-8", newline="") as f:
    json.dump(agg, f, indent=2)
    f.write("\n")

print("wrote", len(rows), "rows to", out_csv)
print("wrote", out_json)
for k, v in agg["totals"].items():
    print(f"  {k}: {v}")
