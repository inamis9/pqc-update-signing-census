"""Weekly adoption tracker: re-run the Sparkle update-signing census and write one aggregate data point.

Usage: TRACKER_HMAC_KEY=... python -I code/track.py [--work DIR] [--cask-dir DIR] [--out-dir DIR]
                                                     [--limit N] [--dry-run]

Pipeline (all intermediate files go to the work dir, a temp dir unless --work is given):
  a. download the Homebrew cask API, the 365-day cask install analytics, and the cask .rb files
     (shallow clone of Homebrew/homebrew-cask, or reuse --cask-dir)
  b. extract_sparkle.py -> resolve_templates.py -> fetch_classify.py (politeness settings unchanged)
  c. classify every saved feed with appcast_check.classify_feed
  d. write <out-dir>/YYYY-MM-DD_tracker-aggregates_vNN.json (counts only)
  e. write <out-dir>/YYYY-MM-DD_tracker-state_vNN.json (HMAC of cask token -> class, for next week's
     transitions; never the token itself). The key comes from the env var TRACKER_HMAC_KEY.

Safety: the run aborts without writing if the key is missing (before any fetching), if fewer than 700
casks are active (the floor is skipped with --limit), if more than 25% of feeds fail to download, or if
any cask token longer than 5 characters from this run appears in an output file's text.
Never overwrites a data file: the next free vNN is used.
--limit N fetches only the N highest-install Sparkle casks (testing). --dry-run prints and writes nothing.
"""
import argparse, csv, hashlib, hmac, json, os, re, shutil, subprocess, sys, tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

CODE = Path(__file__).resolve().parent
ROOT = CODE.parent
# python -I drops the script's folder from sys.path; put it back so appcast_check imports.
sys.path.insert(0, str(CODE))

CASK_API = "https://formulae.brew.sh/api/cask.json"
ANALYTICS = "https://formulae.brew.sh/api/analytics/cask-install/365d.json"
TAP = "https://github.com/Homebrew/homebrew-cask"
UA = "Sparkle/2 census-research (non-commercial survey of update signing)"
MIN_ACTIVE = 700
MAX_FAIL_RATE = 0.25
CLASSES = ["EdDSA + ML-DSA", "ML-DSA only", "EdDSA + legacy DSA", "EdDSA", "DSA only (legacy)",
           "other signature attribute", "no signature in feed"]
MLDSA_CLASSES = {"EdDSA + ML-DSA", "ML-DSA only"}
COLS = ["token", "name", "feed_url", "parse_note", "installs_365d", "deprecated", "disabled"]


def die(msg):
    sys.exit(f"error: {msg}")


def run(cmd, what):
    print(f"== {what}", file=sys.stderr, flush=True)
    p = subprocess.run(cmd, text=True, encoding="utf-8", errors="replace",
                       stdout=subprocess.PIPE, stderr=sys.stderr)
    if p.returncode != 0:
        die(f"{what} failed (exit {p.returncode})")
    print(p.stdout.rstrip(), file=sys.stderr, flush=True)


def download(url, path):
    print(f"== downloading {url}", file=sys.stderr, flush=True)
    p = subprocess.run(["curl", "-fsSL", "--retry", "2", "--max-time", "600", "-A", UA,
                        "-o", str(path), url])
    if p.returncode != 0:
        die(f"download failed: {url}")
    print(f"   {Path(path).stat().st_size / 1e6:.1f} MB", file=sys.stderr)


def read_csv(p):
    with open(p, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def inst(r):
    try:
        return int(r["installs_365d"])
    except (ValueError, KeyError):
        return 0


def tf(rows, key):
    c = Counter(r[key] for r in rows)
    return {"true": c.get(True, 0), "false": c.get(False, 0), "unknown": c.get(None, 0)}


def class_counts(rows):
    c = Counter(r["class"] for r in rows)
    out = {k: c.get(k, 0) for k in CLASSES}
    out.update({k: v for k, v in sorted(c.items()) if k not in out})
    return out


def hmac_id(key, token):
    return hmac.new(key.encode("utf-8"), token.encode("utf-8"), hashlib.sha256).hexdigest()[:16]


def next_version(out_dir, today):
    n = 0
    for p in Path(out_dir).glob(f"{today}_tracker-*_v*.json"):
        m = re.search(r"_v(\d+)\.json$", p.name)
        if m:
            n = max(n, int(m.group(1)))
    return n + 1


def newest_state(out_dir):
    files = sorted(Path(out_dir).glob("*_tracker-state_v*.json"))
    return files[-1] if files else None


def transitions(prev_path, prev, cur, carried):
    """prev/cur: hash -> class. carried: hashes whose feed failed to download this run."""
    changed, unchanged, first_mldsa = Counter(), 0, 0
    for h, new in cur.items():
        old = prev.get(h)
        if old is None:
            if new in MLDSA_CLASSES:
                first_mldsa += 1
        elif old == new:
            unchanged += 1
        else:
            changed[f"{old} -> {new}"] += 1
            if new in MLDSA_CLASSES and old not in MLDSA_CLASSES:
                first_mldsa += 1
    new_in = sum(1 for h in cur if h not in prev)
    left = sum(1 for h in prev if h not in cur and h not in carried)
    m = re.match(r"(\d{4}-\d{2}-\d{2})_", prev_path.name)
    return {"compared_with": m.group(1) if m else prev_path.name,
            "changed": dict(sorted(changed.items())), "unchanged": unchanged,
            "new_in_census": new_in, "left_census": left, "first_mldsa": first_mldsa}


def main():
    ap = argparse.ArgumentParser(description="Weekly Sparkle signing tracker.")
    ap.add_argument("--work", help="work dir to keep intermediate files (must be empty or new)")
    ap.add_argument("--cask-dir", help="reuse a local homebrew-cask checkout instead of cloning")
    ap.add_argument("--out-dir", default=str(ROOT / "data" / "tracker"))
    ap.add_argument("--limit", type=int, help="only the N highest-install Sparkle casks (testing)")
    ap.add_argument("--dry-run", action="store_true", help="print the aggregates, write nothing")
    args = ap.parse_args()

    key = os.environ.get("TRACKER_HMAC_KEY", "")
    if not key:
        die("environment variable TRACKER_HMAC_KEY is not set; nothing was fetched or written")
    for tool in ("curl", "git"):
        if not shutil.which(tool):
            die(f"{tool} not found on PATH")
    out_dir = Path(args.out_dir)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    tmp = None
    if args.work:
        work = Path(args.work)
        if work.exists() and any(work.iterdir()):
            die(f"work dir is not empty: {work}")
        work.mkdir(parents=True, exist_ok=True)
    else:
        tmp = tempfile.TemporaryDirectory(prefix="tracker-")
        work = Path(tmp.name)

    # a. inputs
    cask_json, analytics_json = work / "cask.json", work / "cask-install-365d.json"
    download(CASK_API, cask_json)
    download(ANALYTICS, analytics_json)
    if args.cask_dir:
        cask_dir = Path(args.cask_dir)
        if not cask_dir.is_dir():
            die(f"--cask-dir not found: {cask_dir}")
    else:
        cask_dir = work / "homebrew-cask"
        print("== cloning homebrew-cask (shallow, Casks/ only)", file=sys.stderr, flush=True)
        for cmd in (["git", "clone", "--quiet", "--depth", "1", "--filter=blob:none", "--sparse", TAP, str(cask_dir)],
                    ["git", "-C", str(cask_dir), "sparse-checkout", "set", "Casks"]):
            if subprocess.run(cmd).returncode != 0:
                die("cloning homebrew-cask failed")

    py = [sys.executable, "-I", "-X", "utf8"]   # utf8: extract_sparkle.py reads files with the default codec
    # b. extract, resolve, fetch
    sparkle_csv = work / "sparkle-casks.csv"
    run(py + [str(CODE / "extract_sparkle.py"), str(cask_dir), str(cask_json), str(analytics_json),
              str(sparkle_csv)], "extract_sparkle.py")
    rows = read_csv(sparkle_csv)
    if args.limit:
        usable = [r for r in rows if (r["feed_url"] and not r["parse_note"])
                  or r["parse_note"] in ("interpolated", "unparsed")]
        keep = {r["token"] for r in sorted(usable, key=lambda r: -inst(r))[:args.limit]}
        rows = [r for r in rows if r["token"] in keep]
        sparkle_csv = work / "sparkle-casks-limited.csv"
        with open(sparkle_csv, "x", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=COLS)
            w.writeheader()
            w.writerows({k: r[k] for k in COLS} for r in rows)
    resolved_csv = work / "sparkle-casks-resolved.csv"
    run(py + [str(CODE / "resolve_templates.py"), str(sparkle_csv), str(cask_json),
              str(work / "rb-cache"), str(resolved_csv)], "resolve_templates.py")
    literal = [r for r in rows if r["feed_url"] and not r["parse_note"]]
    resolved = [r for r in read_csv(resolved_csv) if r["feed_url"] and not r["parse_note"]]
    combined_csv = work / "fetch-input.csv"
    with open(combined_csv, "x", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        w.writerows({k: r[k] for k in COLS} for r in literal + resolved)
    fetch_csv, raw_dir = work / "fetch-results.csv", work / "raw"
    run(py + [str(CODE / "fetch_classify.py"), str(combined_csv), str(raw_dir), str(fetch_csv)],
        "fetch_classify.py")

    # c. classify
    from appcast_check import classify_feed
    fetched = read_csv(fetch_csv)
    for r in fetched:
        r["installs_n"] = inst(r)
        xml_path = raw_dir / (r["token"] + ".xml")
        r["class"], r["info"] = None, None
        if r["http_status"] == "200" and xml_path.exists():
            info = classify_feed(xml_path.read_text(encoding="utf-8", errors="replace"), r["final_url"])
            if info["class"] != "no items":
                r["class"], r["info"] = info["class"], info
        r["failed"] = r["http_status"] != "200"
        r["active"] = (r["class"] is not None and r["deprecated"] == "False" and r["disabled"] == "False")
    active = [r for r in fetched if r["active"]]
    n_fail = sum(r["failed"] for r in fetched)
    n_noitems = sum((not r["failed"]) and r["class"] is None for r in fetched)
    for r in active:
        r["feed_https_b"] = r["final_url"].startswith("https://")
        r["encl_https_b"] = r["info"]["enclosure_https"]

    # d. aggregates
    by_inst = sorted(active, key=lambda r: -r["installs_n"])
    total_inst = sum(r["installs_n"] for r in active)
    weighted = {}
    for k in class_counts(active):
        n = sum(r["installs_n"] for r in active if r["class"] == k)
        weighted[k] = {"installs_365d": n, "share": round(n / total_inst, 6) if total_inst else None}
    agg = {
        "date": today,
        "source": "tracker run" + (f" (limited to the {args.limit} most-installed casks)" if args.limit else ""),
        "definitions": {
            "active": "feed fetched with HTTP 200, has items, and the cask is neither deprecated nor disabled",
            "classes": "class of the newest release in each active cask's feed, from appcast_check.classify_feed",
            "mldsa_problems": "active casks with an ML-DSA signature that classify_feed flagged with a problem",
            "transitions": "changes of class per cask since the previous run; casks whose feed failed to download this run keep their previous state and are not counted as left",
        },
        "active": len(active),
        "fetched": len(fetched),
        "fetch_failures": n_fail,
        "no_items": n_noitems,
        "classes": class_counts(active),
        "mldsa": {"inline": sum(r["info"]["mldsa"] == "inline" for r in active),
                  "detached": sum(r["info"]["mldsa"] == "detached" for r in active)},
        "mldsa_problems": sum(bool(r["info"]["mldsa"]) and bool(r["info"]["problems"]) for r in active),
        "feed_https": tf(active, "feed_https_b"),
        "enclosure_https": tf(active, "encl_https_b"),
        "top100_classes": class_counts(by_inst[:100]),
        "install_weighted": {"total_installs_365d": total_inst, "by_class": weighted},
        "transitions": None,
    }

    # e. state and transitions
    hashes = {r["token"]: hmac_id(key, r["token"]) for r in fetched}
    if len(set(hashes.values())) != len(hashes):
        die("HMAC id collision between two cask tokens")
    cur = {hashes[r["token"]]: r["class"] for r in active}
    failed_ids = {hashes[r["token"]] for r in fetched if r["failed"] or r["class"] is None}
    prev_path = newest_state(out_dir)
    state = dict(cur)
    if prev_path:
        prev = json.loads(prev_path.read_text(encoding="utf-8"))
        carried = {h for h in prev if h in failed_ids and h not in cur}
        state.update({h: prev[h] for h in carried})
        agg["transitions"] = transitions(prev_path, prev, cur, carried)

    # f. sanity checks, before anything is written
    if not args.limit and len(active) < MIN_ACTIVE:
        die(f"only {len(active)} active casks (floor {MIN_ACTIVE}); refusing to record this run")
    if not fetched or n_fail / len(fetched) > MAX_FAIL_RATE:
        die(f"{n_fail} of {len(fetched)} feeds failed (limit {MAX_FAIL_RATE:.0%}); refusing to record this run")
    agg_text = json.dumps(agg, indent=2) + "\n"
    state_text = json.dumps(dict(sorted(state.items())), indent=0) + "\n"
    leaked = sorted(t for t in hashes if len(t) > 5 and (t in agg_text or t in state_text))
    if leaked:
        die(f"cask token(s) found in output text ({len(leaked)}); refusing to write")

    if args.dry_run:
        print(agg_text, end="")
        print(f"(dry run: nothing written; state would hold {len(state)} entries)", file=sys.stderr)
        return
    out_dir.mkdir(parents=True, exist_ok=True)
    v = next_version(out_dir, today)
    agg_p = out_dir / f"{today}_tracker-aggregates_v{v:02d}.json"
    state_p = out_dir / f"{today}_tracker-state_v{v:02d}.json"
    with open(agg_p, "x", encoding="utf-8", newline="\n") as f:
        f.write(agg_text)
    with open(state_p, "x", encoding="utf-8", newline="\n") as f:
        f.write(state_text)
    print(f"wrote {agg_p}\nwrote {state_p}", file=sys.stderr)
    print(agg_text, end="")


if __name__ == "__main__":
    main()
