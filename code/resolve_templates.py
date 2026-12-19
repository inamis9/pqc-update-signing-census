"""Resolve templated Sparkle feed URLs (parse_note "interpolated"/"unparsed") into concrete URLs.

Usage: python3 -I resolve_templates.py <sparkle_casks.csv> <cask-api.json> <rb cache dir> <out.csv>

Example:
  python -I code/resolve_templates.py data/2026-12-17_sparkle-casks_v01.csv \
      data/raw/2026-12-19_homebrew-cask-api_v01.json data/raw/2026-12-19_cask-rb_v01 \
      data/2026-12-19_sparkle-casks-templated-resolved_v01.csv

- #{version...} templates use the current version from the cask API dump and follow Homebrew's
  Cask::DSL::Version semantics (major/minor/patch, no_dots, csv.first/second/..., chained).
- Cask-local variables (arch, livecheck_arch, folder, ...) are read from the cask's Ruby source,
  fetched from raw.githubusercontent.com at the API dump's tap_git_head (only for casks that need it,
  one request per second, cached). Arch-dependent values resolve to the ARM (Apple silicon) choice;
  a missing arm: key means nil, which interpolates as the empty string (as in Homebrew).
- Only .rb files are downloaded. No appcast feed is fetched.
- Output rows keep the 7 input columns; resolved rows get parse_note "" so fetch_classify.py fetches them.
  Extra columns: template_url, resolved_with, unresolved_reason. Refuses to overwrite the output.
"""
import csv, json, re, sys, time, urllib.request
from pathlib import Path

ORDINALS = {"first": 0, "second": 1, "third": 2, "fourth": 3, "fifth": 4,
            "sixth": 5, "seventh": 6, "eighth": 7, "ninth": 8, "tenth": 9, "last": -1}
# Homebrew Cask::DSL::Version::MAJOR_MINOR_PATCH_REGEX
MMP = re.compile(r"^([^.,:]+)(?:\.([^.,:]+)(?:\.([^.,:]+))?)?")
TEMPLATE = re.compile(r"#\{([^}]*)\}")
ARCH_FALLBACK = "arm"
UA = "census-research"
OUT_FIELDS = ["token", "name", "feed_url", "parse_note", "installs_365d", "deprecated", "disabled",
              "template_url", "resolved_with", "unresolved_reason"]


class Unresolved(Exception):
    pass


def eval_version(expr, version):
    """Evaluate `version.a.b.c` against a Homebrew-style version string. Returns a string."""
    parts = expr.split(".")
    assert parts[0] == "version"
    val = version  # str or list (after .csv)
    for m in parts[1:]:
        if isinstance(val, list):
            if m in ORDINALS:
                try:
                    val = val[ORDINALS[m]]
                except IndexError:
                    raise Unresolved(f"version {version!r} has no {m} csv element")
                continue
            raise Unresolved(f"unsupported method .{m} on csv list")
        if m == "csv":
            val = val.split(",")
        elif m in ("major", "minor", "patch"):
            g = MMP.match(val)
            idx = {"major": 1, "minor": 2, "patch": 3}[m]
            val = (g.group(idx) if g else None) or ""
        elif m == "no_dots":
            val = val.replace(".", "")
        elif m == "before_comma":
            val = val.split(",")[0]
        elif m == "after_comma":
            val = val.partition(",")[2]
        elif m == "major_minor":
            g = MMP.match(val)
            val = ".".join(x for x in (g.group(1), g.group(2)) if x) if g else ""
        else:
            raise Unresolved(f"unsupported version method .{m}")
    if isinstance(val, list):
        val = ",".join(val)
    return val


def download_rb(token, api, cache, state):
    path = cache / (token + ".rb")
    if path.exists():
        return path
    c = api[token]
    url = (f"https://raw.githubusercontent.com/Homebrew/homebrew-cask/"
           f"{c['tap_git_head']}/{c['ruby_source_path']}")
    if state["last"]:
        wait = 1.1 - (time.time() - state["last"])
        if wait > 0:
            time.sleep(wait)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        data = urllib.request.urlopen(req, timeout=30).read()
    finally:
        state["last"] = time.time()
    path.write_bytes(data)
    return path


def kwargs_arm(text):
    """Pull arm:/intel: string kwargs from the rest of a Ruby call line. Returns dict or None."""
    found = dict(re.findall(r'\b(arm|intel):\s*"([^"]*)"', text))
    if not found:
        return None
    if any("#{" in v for v in found.values()):
        raise Unresolved("arch value contains interpolation")
    return found


def rb_variable(src, name):
    """Find a cask-local variable's ARM value in Ruby source. Returns (value, how)."""
    code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
    if name == "arch":
        m = re.search(r"^\s*arch\s+(.*)$", code, re.M)
        if not m:
            raise Unresolved("no `arch` stanza in cask source")
        kw = kwargs_arm(m.group(1))
        if kw is None:
            raise Unresolved("`arch` stanza not understood")
        return kw.get("arm", ""), "arch"
    m = re.search(rf"^\s*{re.escape(name)}\s*=\s*(.*)$", code, re.M)
    if not m:
        raise Unresolved(f"variable {name} not defined in cask source")
    rhs = m.group(1).strip()
    if rhs.startswith("on_arch_conditional"):
        kw = kwargs_arm(rhs)
        if kw is None:
            raise Unresolved(f"{name}: on_arch_conditional not understood")
        return kw.get("arm", ""), "arch"
    lit = re.fullmatch(r'"([^"#]*)"', rhs)
    if lit:
        return lit.group(1), "literal"
    raise Unresolved(f"{name}: assignment not understood ({rhs[:40]})")


def resolve_row(row, api, cache, state):
    token, tmpl = row["token"], row["feed_url"]
    if token not in api:
        raise Unresolved("token not in cask API dump")
    version = api[token]["version"]
    names = {m.group(1).strip() for m in TEMPLATE.finditer(tmpl)}
    local = [n for n in names if not n.startswith("version")]
    src = None
    if local:
        rb = download_rb(token, api, cache, state)
        src = rb.read_text(encoding="utf-8", errors="replace")
    used, archy = [], False
    def sub(m):
        nonlocal archy
        expr = m.group(1).strip()
        if expr.startswith("version"):
            return eval_version(expr, version)
        val, how = rb_variable(src, expr)
        if how == "arch":
            archy = True
        used.append(f'{expr}="{val}"')
        return val
    url = TEMPLATE.sub(sub, tmpl)
    if "#{" in url:
        raise Unresolved("template still contains #{")
    notes = [f"version {version}"]
    if archy:
        notes.append(f"arch={ARCH_FALLBACK}")
    notes += used
    return url, "; ".join(notes)


def main():
    src_csv, api_json, cache_dir, out = sys.argv[1:5]
    if Path(out).exists():
        sys.exit(f"refusing to overwrite existing {out}")
    cache = Path(cache_dir); cache.mkdir(parents=True, exist_ok=True)
    api = {c["token"]: c for c in json.load(open(api_json, encoding="utf-8"))}
    rows = [r for r in csv.DictReader(open(src_csv, encoding="utf-8"))
            if r["parse_note"] in ("interpolated", "unparsed")]
    state = {"last": 0}
    out_rows, n_ok = [], 0
    for r in rows:
        o = dict(r, template_url=r["feed_url"], resolved_with="", unresolved_reason="")
        try:
            if r["parse_note"] == "unparsed":
                url, how = resolve_unparsed(r, api, cache, state)
            else:
                url, how = resolve_row(r, api, cache, state)
            o.update(feed_url=url, parse_note="", resolved_with=how)
            n_ok += 1
        except Unresolved as e:
            o.update(feed_url="", unresolved_reason=str(e))
        except Exception as e:  # network errors etc.
            o.update(feed_url="", unresolved_reason=f"{type(e).__name__}: {e}")
        out_rows.append(o)
    with open(out, "x", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=OUT_FIELDS)
        w.writeheader()
        w.writerows(out_rows)
    print(f"rows: {len(out_rows)}; resolved: {n_ok}; unresolved: {len(out_rows) - n_ok}")
    for o in out_rows:
        if not o["feed_url"]:
            print(f"UNRESOLVED {o['token']}: {o['unresolved_reason']}")


def resolve_unparsed(row, api, cache, state):
    """Unparsed livecheck url: look for a (possibly commented-out) literal Sparkle feed in the cask source."""
    token = row["token"]
    if token not in api:
        raise Unresolved("token not in cask API dump")
    src = download_rb(token, api, cache, state).read_text(encoding="utf-8", errors="replace")
    live = re.search(r'^\s*(#\s*)?livecheck do\s*\n((?:\s*#?.*\n)*?)\s*#?\s*end', src, re.M)
    if live:
        m = re.search(r'^\s*#?\s*url\s+"([^"#]+)"', live.group(2), re.M)
        if m and "strategy :sparkle" in live.group(2):
            commented = bool(live.group(1))
            why = "from commented-out livecheck block in cask source" if commented else "from livecheck block"
            flag = " (cask is disabled in Homebrew; feed may be dead)" if api[token].get("disabled") else ""
            return m.group(1), why + flag
    raise Unresolved("no literal Sparkle livecheck url found in cask source")


if __name__ == "__main__":
    main()
