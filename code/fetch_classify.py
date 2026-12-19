"""Fetch each Sparkle appcast, save it raw, and classify how its newest update is signed.

Usage: python -I fetch_classify.py <sparkle_casks.csv> <raw dir> <out.csv> [--only <tokens.txt>]

--only <tokens.txt>  text file, one cask token per line; fetch just those casks.

Politeness: at most 4 fetches in flight overall, never two at once to the same host
(host of the feed_url), and at least 3 s between the starts of two requests to the same host.
HTTP 429, 5xx and code 000 are retried up to 2 more times (15 s, then 45 s; a Retry-After
of <= 120 s overrides the wait). The out.csv gains two columns at the end: attempts (tries
made) and curl_exit (curl's exit code on the last try).

Refuses to run (before fetching anything) if out.csv exists or the raw dir is non-empty.
"""
import argparse, csv, hashlib, re, shutil, subprocess, sys, tempfile, threading, time, os
from concurrent.futures import ThreadPoolExecutor, as_completed
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlparse, urljoin

USER_AGENT = "Sparkle/2 census-research (non-commercial survey of update signing)"
MAX_IN_FLIGHT = 4
HOST_GAP = 3.0                 # seconds between request starts to the same host
RETRY_WAITS = (15, 45)         # wait before retry 1 and retry 2
RETRY_AFTER_MAX = 120          # honour Retry-After only up to this many seconds
PROGRESS_EVERY = 50

ap = argparse.ArgumentParser(description="Fetch Sparkle appcasts and classify them.")
ap.add_argument("src", metavar="sparkle_casks.csv")
ap.add_argument("raw_dir", metavar="raw_dir")
ap.add_argument("out", metavar="out.csv")
ap.add_argument("--only", metavar="tokens.txt",
                help="text file with one cask token per line; limits fetching to those tokens")
args = ap.parse_args()
src, out = args.src, args.out
raw_dir = Path(args.raw_dir)

# Never overwrite: check before touching the network or the disk.
if Path(out).exists():
    sys.exit(f"error: out CSV already exists, refusing to overwrite: {out}")
if raw_dir.exists() and any(raw_dir.iterdir()):
    sys.exit(f"error: raw dir exists and is not empty, refusing to overwrite: {raw_dir}")
if not shutil.which("curl"):
    sys.exit("error: curl not found on PATH")

with open(src, encoding="utf-8", newline="") as f:
    rows = [r for r in csv.DictReader(f) if r["feed_url"] and not r["parse_note"]]

if args.only:
    with open(args.only, encoding="utf-8") as f:
        wanted = {line.strip() for line in f if line.strip()}
    missing = wanted - {r["token"] for r in rows}
    if missing:
        print("warning: tokens not found among fetchable casks:", ", ".join(sorted(missing)),
              file=sys.stderr)
    rows = [r for r in rows if r["token"] in wanted]
if not rows:
    sys.exit("error: no feeds to fetch")

raw_dir.mkdir(parents=True, exist_ok=True)

item_re = re.compile(r"<item\b.*?</item>", re.S | re.I)
pub_re = re.compile(r"<pubDate>(.*?)</pubDate>", re.S | re.I)
enc_re = re.compile(r"<enclosure\b[^>]*>", re.S | re.I)
url_attr = re.compile(r'\burl\s*=\s*["\']([^"\']+)', re.I)
retry_after_re = re.compile(r"^retry-after:\s*(\d+)\s*$", re.I | re.M)


class HostState:
    """Per-host lock (one request at a time) and the start time of the last request."""
    def __init__(self):
        self.lock = threading.Lock()
        self.last_start = float("-inf")


_hosts = {}
_hosts_guard = threading.Lock()


def host_state(url):
    host = (urlparse(url).hostname or "").lower()
    with _hosts_guard:
        return _hosts.setdefault(host, HostState())


def run_curl(url, path):
    """One curl try. Returns (http_code, final_url, curl_exit, retry_after_seconds_or_None)."""
    fd, hdr = tempfile.mkstemp(suffix=".hdr")
    os.close(fd)
    try:
        path.unlink(missing_ok=True)   # no stale body from an earlier try
        p = subprocess.run(
            ["curl", "-sL", "--max-time", "25", "-A", USER_AGENT, "-D", hdr,
             "-o", str(path), "-w", "%{http_code} %{url_effective}", url],
            capture_output=True, text=True, encoding="utf-8", errors="replace")
        with open(hdr, encoding="utf-8", errors="replace") as f:
            headers = f.read().replace("\r\n", "\n").strip()
    finally:
        os.unlink(hdr)
    last_block = headers.split("\n\n")[-1]    # with -L, the final response's headers
    m = retry_after_re.search(last_block)
    code, _, final = p.stdout.partition(" ")
    return code, final, p.returncode, int(m.group(1)) if m else None


def retryable(code):
    return code == "000" or code == "429" or (len(code) == 3 and code.startswith("5"))


def fetch(r):
    path = raw_dir / (r["token"] + ".xml")
    hs = host_state(r["feed_url"])
    max_attempts = len(RETRY_WAITS) + 1
    for attempt in range(1, max_attempts + 1):
        with hs.lock:                          # one request at a time per host
            gap = hs.last_start + HOST_GAP - time.monotonic()
            if gap > 0:
                time.sleep(gap)
            hs.last_start = time.monotonic()
            code, final, curl_exit, retry_after = run_curl(r["feed_url"], path)
        if attempt == max_attempts or not retryable(code):
            break
        wait = RETRY_WAITS[attempt - 1]
        if retry_after is not None and retry_after <= RETRY_AFTER_MAX:
            wait = retry_after
        time.sleep(wait)                       # outside the host lock; spacing re-applies next try
    return r, code, final, path, attempt, curl_exit


def newest_item(items):
    dated = []
    for it in items:
        m = pub_re.search(it)
        try:
            dated.append((parsedate_to_datetime(m.group(1).strip()), it))
        except Exception:
            pass
    if len(dated) == len(items) and dated:
        try:
            return max(dated, key=lambda x: x[0].timestamp())[1], "pubDate"
        except Exception:
            pass
    return items[0], "first"


def classify(it):
    if re.search(r"sparkle:edSignature", it):
        return "EdDSA"
    if re.search(r"sparkle:dsaSignature", it):
        return "DSA (legacy)"
    return "no signature in feed"


# Submit in an order that interleaves hosts, so worker threads don't pile up behind one host.
by_host = {}
for i, r in enumerate(rows):
    by_host.setdefault((urlparse(r["feed_url"]).hostname or "").lower(), []).append(i)
order = []
queues = list(by_host.values())
while queues:
    order.extend(q.pop(0) for q in queues)
    queues = [q for q in queues if q]

results = [None] * len(rows)
total = len(rows)
with ThreadPoolExecutor(MAX_IN_FLIGHT) as ex:
    futs = {ex.submit(fetch, rows[i]): i for i in order}
    for done, fut in enumerate(as_completed(futs), 1):
        results[futs[fut]] = fut.result()
        if done % PROGRESS_EVERY == 0:
            print(f"progress: {done}/{total} feeds", file=sys.stderr, flush=True)

out_rows = []
for r, code, final, path, attempts, curl_exit in results:
    res = dict(r, http_status=code, final_url=final)
    body = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
    res["raw_sha256"] = hashlib.sha256(body.encode()).hexdigest() if body else ""
    items = item_re.findall(body)
    if code != "200" or not items:
        res.update(status="fetch failed or not an appcast" if code != "200" else "no items",
                   newest_sig="", newest_picked_by="", items=len(items),
                   any_eddsa="", any_dsa="", feed_https=final.startswith("https://"),
                   enclosure_https="")
    else:
        it, how = newest_item(items)
        em = enc_re.search(it)
        eu = url_attr.search(em.group(0)).group(1) if em and url_attr.search(em.group(0)) else ""
        res.update(status="ok", newest_sig=classify(it), newest_picked_by=how,
                   items=len(items),
                   any_eddsa=any("sparkle:edSignature" in i for i in items),
                   any_dsa=any("sparkle:dsaSignature" in i for i in items),
                   feed_https=final.startswith("https://"),
                   enclosure_https=urljoin(final, eu).startswith("https://") if eu else "")
    res.update(attempts=attempts, curl_exit=curl_exit)
    out_rows.append(res)

out_rows.sort(key=lambda x: -int(x["installs_365d"]))
with open(out, "x", encoding="utf-8", newline="") as f:   # "x": fail rather than overwrite
    w = csv.DictWriter(f, fieldnames=list(out_rows[0].keys()))
    w.writeheader(); w.writerows(out_rows)
print("wrote", len(out_rows))
