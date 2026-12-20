"""Check how a Sparkle appcast signs its updates, and what to do next.

Usage: python -I code/appcast_check.py <feed URL or local file> [--app PATH] [--json]

Standard library only. The newest-item rule and the five classic labels match
code/classify.py (the census classifier), so results stay comparable with the census.
Other code can import classify_feed() and check_plist().
"""
import argparse
import json
import plistlib
import re
import sys
import time
import urllib.error
import urllib.request
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse

USER_AGENT = "appcast-check (+https://github.com/inamis9/pqc-update-signing-census)"
TIMEOUT = 30
MAX_BYTES = 50 * 1024 * 1024

# ML-DSA names. Source: Sparkle issue #2970 (https://github.com/sparkle-project/Sparkle/issues/2970).
# PROVISIONAL: Sparkle has not shipped ML-DSA. These names may change until Sparkle 2.12 ships.
# Keys are lower-case so the match is case-insensitive.
MLDSA_ATTRS = {
    "sparkle:mldsasignature": "inline",       # inline signature on the enclosure
    "sparkle:mldsasignatureurl": "detached",  # URL of a detached signature, relative to the archive
}
SHA512_ATTR = "sparkle:sha512digest"          # required next to a detached signature (issue #2970)
PLIST_MLDSA_KEY = "SUPublicMLDSAKey"          # Info.plist key (issue #2970)

CLASSES = ("EdDSA + ML-DSA", "ML-DSA only", "EdDSA + legacy DSA", "EdDSA", "DSA only (legacy)",
           "other signature attribute", "no signature in feed", "no items")

# --- same rules as code/classify.py -----------------------------------------------------------
item_re = re.compile(r"<item\b.*?</item>", re.S | re.I)
ver_re = re.compile(r'sparkle:version\s*=\s*["\']([^"\']+)|<sparkle:version>\s*([^<]+)<', re.I)
pub_re = re.compile(r"<pubDate>(.*?)</pubDate>", re.S | re.I)
enc_re = re.compile(r"<enclosure\b[^>]*>", re.S | re.I)
url_attr = re.compile(r'\burl\s*=\s*["\']([^"\']+)', re.I)
_cdata_re = re.compile(r"<!\[CDATA\[.*?\]\]>|<!--.*?-->", re.S)
_tag_re = re.compile(r"<([A-Za-z_][^\s<>/=]*)((?:\s+[^<>]*?)?)\s*/?>", re.S)
_attr_re = re.compile(r"([^\s=<>\"']+)\s*=\s*(?:\"[^\"]*\"|'[^']*')")
SIG_IGNORE = {"sparkle:validatebundlecodesignature", "sparkle:edsignaturekey"}
_deltas_re = re.compile(r"<sparkle:deltas\b.*?</sparkle:deltas>", re.S | re.I)


def _vkey(it):
    m = ver_re.search(it)
    if not m:
        return None
    parts = re.findall(r"\d+", (m.group(1) or m.group(2)).strip())
    return tuple(int(p) for p in parts) if parts else None


def _pkey(it):
    m = pub_re.search(it)
    try:
        return parsedate_to_datetime(m.group(1).strip()).timestamp()
    except Exception:
        return None


def _newest(items):
    vs = [_vkey(i) for i in items]
    if all(v is not None for v in vs):
        return max(zip(vs, items))[1], "sparkle:version"
    ps = [_pkey(i) for i in items]
    if all(p is not None for p in ps):
        return max(zip(ps, items))[1], "pubDate"
    return items[0], "first"


def _names(body):
    """All tag and attribute names in body (CDATA and comments already removed)."""
    out = []
    for m in _tag_re.finditer(body):
        out.append(m.group(1))
        out.extend(_attr_re.findall(m.group(2)))
    return out


def _other_sig_names(it):
    """Same as classify.py's other_sig_names, but ML-DSA names are not 'other'."""
    found = []
    for n in _names(_cdata_re.sub("", it)):
        nl = n.lower()
        if "signature" not in nl or nl in SIG_IGNORE or nl in MLDSA_ATTRS:
            continue
        if n in ("sparkle:edSignature", "sparkle:dsaSignature"):
            continue
        if n not in found:
            found.append(n)
    return found


def _enclosure_attrs(tag):
    return {n.lower() for n in _attr_re.findall(tag)}


def classify_feed(xml_text, base_url=""):
    """Classify how the newest item of a Sparkle appcast is signed. See the module docs."""
    items = item_re.findall(xml_text)
    res = {"items": len(items), "newest_by": None, "class": "no items", "eddsa": False,
           "dsa": False, "mldsa": None, "sha512_digest": False, "enclosure_url": None,
           "enclosure_https": None, "deltas": 0, "deltas_signed_eddsa": 0,
           "deltas_signed_mldsa": 0, "other_sig_attrs": [], "problems": []}
    if not items:
        return res
    it, res["newest_by"] = _newest(items)
    body = _cdata_re.sub("", it)          # release notes in CDATA must not count for ML-DSA

    # Same substring test as classify.py, so the five classic labels stay identical.
    ed, dsa = "sparkle:edSignature" in it, "sparkle:dsaSignature" in it
    names = {n.lower() for n in _names(body)}
    kinds = {MLDSA_ATTRS[n] for n in names if n in MLDSA_ATTRS}
    mldsa = "inline" if "inline" in kinds else ("detached" if kinds else None)
    other = _other_sig_names(it)

    if mldsa and ed:
        label = "EdDSA + ML-DSA"
    elif mldsa:
        label = "ML-DSA only"
    elif ed and dsa:
        label = "EdDSA + legacy DSA"
    elif ed:
        label = "EdDSA"
    elif dsa:
        label = "DSA only (legacy)"
    elif other:
        label = "other signature attribute"
    else:
        label = "no signature in feed"
    res.update({"class": label, "eddsa": ed, "dsa": dsa, "mldsa": mldsa, "other_sig_attrs": other})

    # Deltas live in <sparkle:deltas>; the main enclosure is the first one outside it.
    delta_tags = []
    for blk in _deltas_re.findall(body):
        delta_tags.extend(enc_re.findall(blk))
    main = enc_re.search(_deltas_re.sub("", body))
    if main is None:
        main = enc_re.search(it)   # same fallback classify.py would use
    if main:
        tag = main.group(0)
        attrs = _enclosure_attrs(tag)
        res["sha512_digest"] = SHA512_ATTR in attrs
        um = url_attr.search(tag)
        if um:
            url = urljoin(base_url, um.group(1))
            res["enclosure_url"] = url
            if urlparse(url).scheme:
                res["enclosure_https"] = url.startswith("https://")
    res["deltas"] = len(delta_tags)
    for t in delta_tags:
        a = _enclosure_attrs(t)
        res["deltas_signed_eddsa"] += "sparkle:edsignature" in a
        res["deltas_signed_mldsa"] += bool(a & set(MLDSA_ATTRS))

    p = res["problems"]
    if "detached" in kinds and not res["sha512_digest"]:
        p.append("detached ML-DSA signature without sparkle:sha512Digest")
    if mldsa and not ed:
        p.append("ML-DSA without EdDSA (Sparkle requires both)")
    if not main:
        p.append("newest item has no enclosure")
    elif not res["enclosure_url"]:
        p.append("enclosure has no url")
    elif res["enclosure_https"] is False:
        p.append("enclosure URL is not HTTPS")
    elif res["enclosure_https"] is None:
        p.append("enclosure URL is relative and no base URL was given, so HTTPS is unknown")
    if res["deltas"] and ed and res["deltas_signed_eddsa"] < res["deltas"]:
        p.append(f"{res['deltas'] - res['deltas_signed_eddsa']} of {res['deltas']} deltas "
                 "lack an EdDSA signature")
    if res["deltas"] and mldsa and res["deltas_signed_mldsa"] < res["deltas"]:
        p.append(f"{res['deltas'] - res['deltas_signed_mldsa']} of {res['deltas']} deltas "
                 "lack an ML-DSA signature")
    return res


# --- Info.plist --------------------------------------------------------------------------------
KEY_NAMES = ("SUFeedURL", "SUPublicEDKey", "SUPublicDSAKeyFile", "SUPublicDSAKey",
             PLIST_MLDSA_KEY, "SURequireSignedFeed", "SUVerifyUpdateBeforeExtraction")


def check_plist(path):
    """Read an .app bundle's Contents/Info.plist, or an Info.plist file (XML or binary).
    Returns which keys are present. Key values are only shown as a short prefix."""
    p = Path(path)
    plist_path = p / "Contents" / "Info.plist" if p.is_dir() else p
    try:
        with open(plist_path, "rb") as f:
            data = plistlib.load(f)
    except (OSError, plistlib.InvalidFileException, ValueError) as e:
        raise ValueError(f"cannot read Info.plist at {plist_path}: {e}")
    if not isinstance(data, dict):
        raise ValueError(f"{plist_path} is not a plist dictionary")
    present = {k: k in data for k in KEY_NAMES}
    prefixes = {}
    for k in ("SUPublicEDKey", "SUPublicDSAKey", PLIST_MLDSA_KEY):
        v = data.get(k)
        if isinstance(v, str) and v.strip():
            prefixes[k] = v.strip()[:8] + "..."
    feed = data.get("SUFeedURL")
    return {"source": str(plist_path), "present": present,
            "SUFeedURL": feed if isinstance(feed, str) else None,
            "SURequireSignedFeed": data.get("SURequireSignedFeed") is True,
            "SUVerifyUpdateBeforeExtraction": data.get("SUVerifyUpdateBeforeExtraction") is True,
            "key_prefixes": prefixes}


# --- levels and advice -------------------------------------------------------------------------
LEVELS = {0: "no signature in feed", 1: "DSA only (legacy)", 2: "EdDSA (classical, current)",
          3: "EdDSA + ML-DSA (post-quantum ready)"}
EXIT_FOR_LEVEL = {3: 0, 2: 1, 1: 2, 0: 3}
LEVEL_OF_CLASS = {"EdDSA + ML-DSA": 3, "EdDSA": 2, "EdDSA + legacy DSA": 2, "DSA only (legacy)": 1}

NEXT_STEP = {
    0: ["The newest item has no recognised signature. Sign updates with EdDSA: "
        "https://sparkle-project.org/documentation/eddsa-migration/"],
    1: ["Move to EdDSA. Sparkle 2.3 and later no longer accept DSA-only updates. "
        "Guide: https://sparkle-project.org/documentation/eddsa-migration/"],
    2: ["Nothing urgent. Plan for ML-DSA when Sparkle 2.12 ships (design draft: "
        "https://github.com/sparkle-project/Sparkle/issues/2970).",
        "Meanwhile, make sure your server supports TLS 1.3 with a post-quantum key exchange. "
        "The Sparkle maintainer names this as the first thing to do."],
    3: ["Check that your app ships SUPublicMLDSAKey in Info.plist. "
        "Without it the app does not verify the ML-DSA signature."],
}


def level_of(res):
    level = LEVEL_OF_CLASS.get(res["class"], 0)
    # An ML-DSA leg Sparkle would reject (e.g. detached signature without sha512Digest) is not
    # "post-quantum ready": report the classical level the update still has.
    if level == 3 and any("ML-DSA" in p for p in res.get("problems", [])):
        level = 2
    return level


def consistency(res, plist, feed_url=None):
    """Notes comparing the feed's newest item with what the app's Info.plist pins."""
    out = []
    pr = plist["present"]
    has_ed, has_ml = pr["SUPublicEDKey"], pr[PLIST_MLDSA_KEY]
    has_dsa = pr["SUPublicDSAKey"] or pr["SUPublicDSAKeyFile"]
    if res["items"] == 0:
        return out
    if res["mldsa"] and not has_ml:
        out.append("The feed has ML-DSA but the app has no SUPublicMLDSAKey, so the app ignores it.")
    if has_ml and not res["mldsa"]:
        out.append("The app has SUPublicMLDSAKey but the newest item has no ML-DSA signature.")
    if has_ed and not res["eddsa"]:
        out.append("The app pins SUPublicEDKey but the newest item has no sparkle:edSignature, "
                   "so the update will fail.")
    if res["eddsa"] and not has_ed:
        out.append("The newest item has an EdDSA signature but the app has no SUPublicEDKey, "
                   "so there is no pinned key to check it against.")
    if has_dsa and not has_ed:
        out.append("The app pins only a DSA key. Sparkle 2.3 and later do not accept DSA-only "
                   "updates; add SUPublicEDKey.")
    if not (has_ed or has_dsa or has_ml):
        out.append("The app has no pinned public key. It may rely on Apple code signing alone. "
                   "This tool cannot tell.")
    if plist["SURequireSignedFeed"]:
        out.append("The app sets SURequireSignedFeed. This tool does not check the feed's own "
                   "signature.")
    if feed_url and plist["SUFeedURL"] and plist["SUFeedURL"] != feed_url:
        out.append("The feed checked is not the app's SUFeedURL.")
    out.append("The feed alone can't show what the app checks. Key values are not compared.")
    return out


# --- fetching ----------------------------------------------------------------------------------
class FetchError(Exception):
    pass


def fetch(url):
    """GET url once, with one retry on a network error or HTTP 5xx/429. Returns (text, final_url)."""
    if urlparse(url).scheme.lower() not in ("http", "https"):
        raise FetchError(f"refusing non-http(s) URL: {url}")
    last = None
    for attempt in (1, 2):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                final = r.geturl()
                if urlparse(final).scheme.lower() not in ("http", "https"):
                    raise FetchError(f"redirected to a non-http(s) URL: {final}")
                data = r.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise FetchError("feed is larger than 50 MB")
            return data.decode("utf-8", errors="replace"), final
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}"
            if not (e.code == 429 or e.code >= 500):
                break
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = str(getattr(e, "reason", e))
        if attempt == 1:
            time.sleep(2)
    raise FetchError(f"could not fetch {url}: {last}")


def load_feed(arg):
    """Returns (text, base_url, feed_https). A local file has no base URL."""
    if urlparse(arg).scheme.lower() in ("http", "https"):
        text, final = fetch(arg)
        return text, final, final.startswith("https://")
    if "://" in arg:
        raise FetchError(f"refusing non-http(s) URL: {arg}")
    try:
        return Path(arg).read_text(encoding="utf-8", errors="replace"), "", None
    except OSError as e:
        raise FetchError(f"cannot read {arg}: {e}")


def render(feed, res, level, feed_https, plist, notes):
    L = []
    L.append(f"Feed: {feed}")
    if res["items"] == 0:
        L.append("No <item> entries found. This may not be a Sparkle appcast.")
    else:
        L.append(f"Items: {res['items']}. Newest picked by {res['newest_by']}.")
    L.append(f"Level {level}: {LEVELS[level]}")
    L.append(f"Newest item class: {res['class']}")
    if res["items"]:
        ml = res["mldsa"] or "none"
        L.append(f"  EdDSA: {'yes' if res['eddsa'] else 'no'}. Legacy DSA: "
                 f"{'yes' if res['dsa'] else 'no'}. ML-DSA: {ml}. "
                 f"sha512Digest: {'yes' if res['sha512_digest'] else 'no'}.")
        if res["other_sig_attrs"]:
            L.append("  Other signature-like attributes: " + ", ".join(res["other_sig_attrs"]))
        L.append("Feed served over HTTPS: " + {True: "yes", False: "NO", None: "unknown (local file)"}[feed_https])
        L.append("Enclosure over HTTPS: " + {True: "yes", False: "NO", None: "unknown"}[res["enclosure_https"]]
                 + (f" ({res['enclosure_url']})" if res["enclosure_url"] else ""))
        if res["deltas"]:
            L.append(f"Deltas: {res['deltas']}. With EdDSA: {res['deltas_signed_eddsa']}. "
                     f"With ML-DSA: {res['deltas_signed_mldsa']}.")
        else:
            L.append("Deltas: none.")
    if res["problems"]:
        L.append("Problems:")
        L.extend("  - " + x for x in res["problems"])
    if plist:
        L.append(f"Info.plist: {plist['source']}")
        have = [k for k, v in plist["present"].items() if v]
        L.append("  Keys present: " + (", ".join(have) if have else "none"))
        for k, v in plist["key_prefixes"].items():
            L.append(f"  {k} starts {v}")
        L.append("Feed and app:")
        L.extend("  - " + n for n in notes)
    L.append("This tool reads the feed (and the plist if given). It does not verify any signature.")
    L.append("Next step:")
    L.extend("  - " + s for s in NEXT_STEP[level])
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="appcast_check.py", formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Check how a Sparkle appcast signs its updates (EdDSA, legacy DSA, "
                    "ML-DSA) and what to do next.",
        epilog="Exit codes:\n  0  level 3: EdDSA + ML-DSA\n  1  level 2: EdDSA\n"
               "  2  level 1: DSA only (legacy)\n  3  level 0: no signature in feed\n"
               "  4  usage or fetch error\n")
    ap.add_argument("feed", nargs="?", help="appcast URL (http/https) or local file")
    ap.add_argument("--app", metavar="PATH", help="an .app bundle or an Info.plist file")
    ap.add_argument("--json", action="store_true", help="print the results as JSON")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 4 if e.code else 0
    if not args.feed and not args.app:
        ap.print_usage(sys.stderr)
        print("error: give a feed URL or file, or --app", file=sys.stderr)
        return 4
    plist = None
    try:
        if args.app:
            plist = check_plist(args.app)
        feed = args.feed
        if not feed:
            feed = plist["SUFeedURL"]
            if not feed:
                raise FetchError("the app has no SUFeedURL; give a feed URL")
        text, base, feed_https = load_feed(feed)
    except (FetchError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 4
    res = classify_feed(text, base)
    level = level_of(res)
    notes = consistency(res, plist, feed) if plist else []
    if args.json:
        print(json.dumps({"feed": feed, "level": level, "level_name": LEVELS[level],
                          "feed_https": feed_https, "classify": res, "plist": plist,
                          "consistency": notes, "next_step": NEXT_STEP[level]}, indent=2))
    else:
        print(render(feed, res, level, feed_https, plist, notes))
    return EXIT_FOR_LEVEL[level]


if __name__ == "__main__":
    sys.exit(main())
