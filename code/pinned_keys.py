"""Read the Sparkle public keys pinned in each top-50 app's Info.plist, using HTTP range requests
only, and compare them with how the feed signs the newest release.

Usage: python -I pinned_keys.py <results.csv> <results_templated.csv> <raw_dir> <raw_templated_dir> \
                                <cache_dir> <out.csv> [--dry-run]

Only apps whose newest enclosure is a .zip are checked. For each: HEAD, read the last 64 KB (End of
Central Directory), range-read the central directory, range-read the main app's Info.plist entry,
inflate it and parse it. At most 5 MB per app and 50 MB per run. Requests are sequential, >= 2 s
apart. Key values are never written to the output CSV (only presence and decoded length).

Refuses to overwrite out.csv; refuses to reuse a non-empty cache dir. Write the next version.
--dry-run makes no requests, creates no cache dir and writes no out CSV (it only prints the plan).
The newest-item rule (highest sparkle:version, then pubDate, then first item) is copied from
classify.py, which is not imported because it runs on import.
"""
import base64, csv, html, plistlib, re, struct, subprocess, sys, time, zlib
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse

UA = "Sparkle/2 census-research (non-commercial survey of update signing)"
GAP = 2.1                  # seconds between requests
PER_APP_CAP = 5 * 1024 * 1024
TOTAL_CAP = 50 * 1024 * 1024
TAIL = 65536
TOP_N = 50
INFLATE_CAP = 4 * 1024 * 1024   # max inflated Info.plist size

# ---- newest-item rule, copied from classify.py ----
item_re = re.compile(r"<item\b.*?</item>", re.S | re.I)
ver_re = re.compile(r'sparkle:version\s*=\s*["\']([^"\']+)|<sparkle:version>\s*([^<]+)<', re.I)
pub_re = re.compile(r"<pubDate>(.*?)</pubDate>", re.S | re.I)
enc_re = re.compile(r"<enclosure\b[^>]*>", re.S | re.I)
url_attr = re.compile(r'\burl\s*=\s*["\']([^"\']+)', re.I)
len_attr = re.compile(r'\blength\s*=\s*["\']?(\d+)', re.I)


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


# ---- selection ----
def read_rows(path, raw_dir):
    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r["_raw"] = Path(raw_dir) / (r["token"] + ".xml")
    return rows


def select_top(rows, n):
    ok = [r for r in rows if r["status"] == "ok" and r["deprecated"] == "False" and r["disabled"] == "False"]
    ok.sort(key=lambda r: int(r["installs_365d"] or 0), reverse=True)
    seen, out = set(), []
    for r in ok:
        base = r["token"].split("@")[0]
        if base in seen:
            continue
        seen.add(base)
        out.append(r)
        if len(out) == n:
            break
    return out


def enclosure_of(r):
    """Return (absolute url or '', length or None) of the newest item's enclosure."""
    body = r["_raw"].read_text(encoding="utf-8", errors="replace")
    items = item_re.findall(body)
    if not items:
        return "", None
    it, _ = newest(items)
    em = enc_re.search(it)
    if not em:
        return "", None
    um = url_attr.search(em.group(0))
    if not um:
        return "", None
    url = urljoin(r.get("final_url") or r["feed_url"], html.unescape(um.group(1)).strip())
    lm = len_attr.search(em.group(0))
    return url, (int(lm.group(1)) if lm else None)


# ---- network ----
class Net:
    def __init__(self):
        self.last = 0.0
        self.total = 0

    def run(self, url, start=None, length=None, head=False):
        """One curl call. Returns dict(code, bytes, body, exit, content_length, accept_ranges, final_url)."""
        wait = self.last + GAP - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        cmd = ["curl", "-sS", "-L", "--max-time", "30", "-A", UA, "--max-redirs", "5"]
        marker = "\n@@CURL@@%{http_code}|%{size_download}|%{size_header}|%{url_effective}|%{header{content-length}}|%{header{accept-ranges}}|%{header{content-range}}"
        if head:
            cmd += ["-I"]
        else:
            cmd += ["--range", f"{start}-{start + length - 1}", "--max-filesize", str(length + 1)]
        cmd += ["-w", marker, url]
        p = subprocess.run(cmd, capture_output=True)
        self.last = time.monotonic()
        out = p.stdout
        i = out.rfind(b"\n@@CURL@@")
        body, tail = (out[:i], out[i + 9:].decode("utf-8", "replace")) if i >= 0 else (out, "||||||")
        f = (tail.split("|", 6) + [""] * 7)[:7]
        try:
            code, dl, hdr = int(f[0] or 0), int(f[1] or 0), int(f[2] or 0)
        except ValueError:
            code = dl = hdr = 0
        used = dl + hdr
        self.total += used
        if head:   # with -I the headers come out on stdout; keep the last response block only
            blocks = [b for b in body.decode("latin-1").replace("\r\n", "\n").split("\n\n") if b.strip().startswith("HTTP/")]
            hd = {}
            for line in (blocks[-1].split("\n")[1:] if blocks else []):
                k, _, v = line.partition(":")
                hd[k.strip().lower()] = v.strip()
            f[4], f[5] = hd.get("content-length", ""), hd.get("accept-ranges", "")
            body = b""
        return dict(code=code, bytes=used, body=body, exit=p.returncode, final_url=f[3],
                    content_length=f[4].strip().strip("[]'\" "), accept_ranges=f[5].strip().lower(),
                    content_range=f[6].strip(), err=p.stderr.decode("utf-8", "replace").strip()[:120])


class Skip(Exception):
    pass


def ranged(net, st, url, start, length, total):
    """Range-read [start, start+length) with budget checks; returns bytes."""
    length = min(length, total - start)
    if length <= 0:
        raise Skip("range outside file")
    if st["bytes"] + length > PER_APP_CAP:
        raise Skip(f"would exceed 5 MB cap (needs {length} more bytes)")
    if net.total + length > TOTAL_CAP:
        raise Skip("run-wide 50 MB cap reached")
    r = net.run(url, start, length)
    st["bytes"] += r["bytes"]
    if r["code"] != 206:
        raise Skip(f"server did not honour Range (http {r['code']}, curl exit {r['exit']})")
    m = re.match(r"\s*bytes\s+(\d+)-(\d+)/", r["content_range"], re.I)
    if not m or int(m.group(1)) != start:
        raise Skip(f"Content-Range does not match requested start {start} (got {r['content_range']!r})")
    if len(r["body"]) != length:
        raise Skip(f"short range read ({len(r['body'])} of {length} bytes)")
    return r["body"]


def parse_cd(cd):
    pos, ents = 0, []
    while pos + 46 <= len(cd) and cd[pos:pos + 4] == b"PK\x01\x02":
        (method, ) = struct.unpack_from("<H", cd, pos + 10)
        csize, usize = struct.unpack_from("<II", cd, pos + 20)
        nlen, elen, clen = struct.unpack_from("<HHH", cd, pos + 28)
        (off, ) = struct.unpack_from("<I", cd, pos + 42)
        name = cd[pos + 46:pos + 46 + nlen].decode("utf-8", "replace")
        extra = cd[pos + 46 + nlen:pos + 46 + nlen + elen]
        if 0xFFFFFFFF in (csize, usize, off):
            e = 0
            while e + 4 <= len(extra):
                tag, sz = struct.unpack_from("<HH", extra, e)
                if tag == 1:
                    q, d = e + 4, extra[e + 4:e + 4 + sz]
                    vals, k = [], 0
                    for cur in (usize, csize, off):
                        if cur == 0xFFFFFFFF:
                            vals.append(struct.unpack_from("<Q", d, k)[0]); k += 8
                        else:
                            vals.append(cur)
                    usize, csize, off = vals
                    break
                e += 4 + sz
        ents.append(dict(name=name, method=method, csize=csize, usize=usize, off=off, elen=elen))
        pos += 46 + nlen + elen + clen
    return ents


def check_zip(net, st, url, enc_len, cache, token):
    h = net.run(url, head=True)
    st["bytes"] += h["bytes"]
    if h["accept_ranges"] == "none":
        raise Skip("server reports Accept-Ranges: none")
    total = None
    if h["code"] == 200 and h["content_length"].isdigit():
        total = int(h["content_length"])
        if h["final_url"]:
            url = h["final_url"]
    elif enc_len:
        total = enc_len
    if not total:
        raise Skip(f"file size unknown (HEAD http {h['code']}, curl exit {h['exit']})")
    if total < 22:
        raise Skip("file too small to be a zip")
    tlen = min(TAIL, total)
    tstart = total - tlen
    tail = ranged(net, st, url, tstart, tlen, total)
    (cache / f"{token}.tail.bin").write_bytes(tail)
    ei = tail.rfind(b"PK\x05\x06")
    if ei < 0 or ei + 22 > len(tail):
        raise Skip("no End of Central Directory in last 64 KB (not a zip or huge comment)")
    n, cd_size, cd_off = struct.unpack_from("<HII", tail, ei + 10)
    if 0xFFFFFFFF in (cd_size, cd_off) or n == 0xFFFF:
        li = ei - 20
        if li < 0 or tail[li:li + 4] != b"PK\x06\x07":
            raise Skip("ZIP64 marker but no ZIP64 locator")
        (z64off, ) = struct.unpack_from("<Q", tail, li + 8)
        if z64off >= tstart:
            rec = tail[z64off - tstart:z64off - tstart + 56]
        else:
            rec = ranged(net, st, url, z64off, 56, total)
        if rec[:4] != b"PK\x06\x06":
            raise Skip("bad ZIP64 EOCD record")
        cd_size, cd_off = struct.unpack_from("<QQ", rec, 40)
    if cd_off + cd_size > total:
        raise Skip("central directory outside file")
    if cd_off >= tstart:
        cd = tail[cd_off - tstart:cd_off - tstart + cd_size]
    else:
        cd = ranged(net, st, url, cd_off, cd_size, total)
    (cache / f"{token}.cd.bin").write_bytes(cd)
    ents = parse_cd(cd)
    cands = [e for e in ents if e["name"].endswith(".app/Contents/Info.plist")]
    if not cands:
        raise Skip(f"no *.app/Contents/Info.plist in zip ({len(ents)} entries)")
    e = min(cands, key=lambda x: (len(x["name"]), x["name"]))
    nlen = len(e["name"].encode("utf-8"))
    want = 30 + nlen + e["elen"] + 1024 + e["csize"]
    raw = ranged(net, st, url, e["off"], want, total)
    if raw[:4] != b"PK\x03\x04":
        raise Skip("bad local header")
    ln, le = struct.unpack_from("<HH", raw, 26)
    data = raw[30 + ln + le:30 + ln + le + e["csize"]]
    if len(data) != e["csize"]:
        raise Skip("Info.plist data not fully read")
    if e["method"] == 0:
        plist = data
    elif e["method"] == 8:
        d = zlib.decompressobj(-15)
        plist = d.decompress(data, INFLATE_CAP)
        if d.unconsumed_tail:
            raise Skip(f"Info.plist inflates to more than {INFLATE_CAP} bytes")
    else:
        raise Skip(f"unsupported compression method {e['method']}")
    (cache / f"{token}.Info.plist").write_bytes(plist)
    return e["name"], plistlib.loads(plist)


# ---- comparison ----
def compare(sig, has_ed, has_dsa):
    ed_feed = "EdDSA" in sig
    dsa_only = sig.startswith("DSA only")
    none = sig.startswith("no signature")
    keys = " and ".join(k for k, v in (("ED", has_ed), ("DSA", has_dsa)) if v) or "no"
    if ed_feed:
        return "consistent" if has_ed else f"feed EdDSA, app has no ED key (app has {keys} key)" if has_dsa else "feed EdDSA, app has no ED key"
    if dsa_only:
        if has_ed:
            return "app has ED key but feed DSA-only"
        return "consistent" if has_dsa else "feed DSA-only, app has no DSA key"
    if none:
        return "consistent" if not (has_ed or has_dsa) else f"feed unsigned, app has {keys} key"
    return f"feed '{sig}', app has {keys} key"


COLS = ["token", "installs_rank", "enclosure_url_host", "feed_newest_sig", "checked", "skip_reason",
        "info_plist_path", "bundle_version", "has_SUPublicEDKey", "has_DSA_key", "ed_key_len_bytes",
        "feed_matches_app", "bytes_transferred"]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry-run" in sys.argv
    if len(args) != 6:
        sys.exit(__doc__)          # wrong number of arguments: print the usage text
    res, res_t, raw, raw_t, cache, out = args
    cache, out = Path(cache), Path(out)
    if out.exists():
        sys.exit(f"error: out CSV already exists, refusing to overwrite: {out}")
    if cache.exists() and any(cache.iterdir()):
        sys.exit(f"error: cache dir not empty, refusing to reuse: {cache}")
    top = select_top(read_rows(res, raw) + read_rows(res_t, raw_t), TOP_N)
    if not dry:
        cache.mkdir(parents=True, exist_ok=True)
    net = Net()
    rows = []
    for rank, r in enumerate(top, 1):
        url, enc_len = enclosure_of(r)
        row = dict.fromkeys(COLS, "")
        row.update(token=r["token"], installs_rank=rank, feed_newest_sig=r["newest_sig"],
                   enclosure_url_host=urlparse(url).hostname or "", checked=False, bytes_transferred=0)
        st = {"bytes": 0}
        if not url:
            row["skip_reason"] = "no enclosure URL in newest item"
        elif not urlparse(url).path.lower().endswith(".zip"):
            row["skip_reason"] = "not a zip (dmg/pkg/other)"
        elif dry:
            row["skip_reason"] = "dry run"
        else:
            try:
                path, pl = check_zip(net, st, url, enc_len, cache, r["token"])
                ed = pl.get("SUPublicEDKey")
                has_ed = bool(ed)
                has_dsa = bool(pl.get("SUPublicDSAKeyFile") or pl.get("SUPublicDSAKey"))
                klen = ""
                if has_ed:
                    try:
                        klen = len(base64.b64decode(str(ed).strip(), validate=False))
                    except Exception:
                        klen = "undecodable"
                row.update(checked=True, info_plist_path=path,
                           bundle_version=pl.get("CFBundleShortVersionString", ""),
                           has_SUPublicEDKey=has_ed, has_DSA_key=has_dsa, ed_key_len_bytes=klen,
                           feed_matches_app=compare(r["newest_sig"], has_ed, has_dsa))
            except Skip as e:
                row["skip_reason"] = str(e)
            except Exception as e:
                row["skip_reason"] = f"error: {type(e).__name__}: {e}"[:150]
        row["bytes_transferred"] = st["bytes"]
        rows.append(row)
        print(f"{rank:2d} {r['token']:28s} checked={row['checked']!s:5} {row['feed_matches_app'] or row['skip_reason']}  [{st['bytes']} B]", flush=True)
    if dry:
        print(f"(dry run: not writing {out})")
    else:
        with open(out, "x", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=COLS)
            w.writeheader(); w.writerows(rows)

    zips = [x for x in rows if x["skip_reason"] != "not a zip (dmg/pkg/other)" and x["skip_reason"] != "no enclosure URL in newest item"]
    checked = [x for x in rows if x["checked"] is True]
    print("\n== summary ==")
    print(f"rows: {len(rows)}; zips found: {len(zips)}; checked: {len(checked)}")
    reasons = {}
    for x in rows:
        if not x["checked"]:
            reasons[x["skip_reason"]] = reasons.get(x["skip_reason"], 0) + 1
    print("skipped by reason:")
    for k, v in sorted(reasons.items(), key=lambda kv: -kv[1]):
        print(f"  {v:3d}  {k}")
    cons = {}
    for x in checked:
        k = "consistent" if x["feed_matches_app"] == "consistent" else "not consistent"
        cons[k] = cons.get(k, 0) + 1
    print("consistency:", cons)
    for x in checked:
        if x["feed_matches_app"] != "consistent":
            print(f"  NOT CONSISTENT: {x['token']}: {x['feed_matches_app']}")
    print(f"total bytes transferred: {net.total} ({net.total / 1048576:.2f} MB)")


main()
