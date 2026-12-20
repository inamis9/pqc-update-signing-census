"""Tests for appcast_check.py. Run from the project root:
    python -I -m unittest code/test_appcast_check.py -v
"""
import importlib.util
import io
import json
import plistlib
import re
import tempfile
import unittest
from contextlib import redirect_stdout
from email.utils import parsedate_to_datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("appcast_check", HERE / "appcast_check.py")
ac = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ac)

RAW_DIR = HERE.parent / "data" / "raw" / "2026-12-19_appcasts_v02"


def feed(*items):
    return ('<?xml version="1.0"?><rss xmlns:sparkle="http://www.andymatuschak.org/xml-namespaces/'
            'sparkle" version="2.0"><channel><title>t</title>' + "".join(items)
            + "</channel></rss>")


def item(ver="1", enc_attrs="", pub=None, extra="", url="https://example.com/a.zip"):
    p = f"<pubDate>{pub}</pubDate>" if pub else ""
    return (f'<item><title>v{ver}</title>{p}<sparkle:version>{ver}</sparkle:version>'
            f'<enclosure url="{url}" length="1" type="application/zip" {enc_attrs}/>{extra}</item>')


ED = 'sparkle:edSignature="AAAA"'
DSA = 'sparkle:dsaSignature="BBBB"'
ML = 'sparkle:mlDsaSignature="CCCC"'
MLURL = 'sparkle:mlDsaSignatureURL="a.zip.mldsa"'
DIG = 'sparkle:sha512Digest="DDDD"'


class Classes(unittest.TestCase):
    def cls(self, enc, **kw):
        return ac.classify_feed(feed(item(enc_attrs=enc, **kw)))

    def test_eddsa_mldsa(self):
        r = self.cls(f"{ED} {ML}")
        self.assertEqual(r["class"], "EdDSA + ML-DSA")
        self.assertEqual(r["mldsa"], "inline")
        self.assertEqual(r["other_sig_attrs"], [])

    def test_eddsa_dsa_mldsa(self):
        self.assertEqual(self.cls(f"{ED} {DSA} {ML}")["class"], "EdDSA + ML-DSA")

    def test_mldsa_only(self):
        r = self.cls(ML)
        self.assertEqual(r["class"], "ML-DSA only")
        self.assertIn("ML-DSA without EdDSA (Sparkle requires both)", r["problems"])
        self.assertEqual(r["other_sig_attrs"], [])

    def test_eddsa_dsa(self):
        self.assertEqual(self.cls(f"{ED} {DSA}")["class"], "EdDSA + legacy DSA")

    def test_eddsa(self):
        r = self.cls(ED)
        self.assertEqual((r["class"], r["eddsa"], r["dsa"], r["mldsa"]), ("EdDSA", True, False, None))

    def test_dsa_only(self):
        self.assertEqual(self.cls(DSA)["class"], "DSA only (legacy)")

    def test_other(self):
        r = self.cls('sparkle:signature="x"')
        self.assertEqual(r["class"], "other signature attribute")
        self.assertEqual(r["other_sig_attrs"], ["sparkle:signature"])

    def test_none(self):
        self.assertEqual(self.cls("")["class"], "no signature in feed")

    def test_no_items(self):
        r = ac.classify_feed(feed())
        self.assertEqual((r["class"], r["items"], r["newest_by"]), ("no items", 0, None))

    def test_all_classes_reachable(self):
        got = {self.cls(a)["class"] for a in
               (f"{ED} {ML}", ML, f"{ED} {DSA}", ED, DSA, 'sparkle:signature="x"', "")}
        got.add(ac.classify_feed(feed())["class"])
        self.assertEqual(got, set(ac.CLASSES))

    def test_ignored_names_not_other(self):
        r = self.cls('sparkle:edSignatureKey="k" sparkle:validateBundleCodeSignature="1"')
        self.assertEqual(r["class"], "EdDSA")  # classify.py's substring rule matches edSignatureKey


class MlDsa(unittest.TestCase):
    def test_detached_with_digest(self):
        r = ac.classify_feed(feed(item(enc_attrs=f"{ED} {MLURL} {DIG}")))
        self.assertEqual(r["mldsa"], "detached")
        self.assertTrue(r["sha512_digest"])
        self.assertEqual(r["problems"], [])
        self.assertEqual(r["class"], "EdDSA + ML-DSA")

    def test_detached_without_digest(self):
        r = ac.classify_feed(feed(item(enc_attrs=f"{ED} {MLURL}")))
        self.assertEqual(r["mldsa"], "detached")
        self.assertFalse(r["sha512_digest"])
        self.assertIn("detached ML-DSA signature without sparkle:sha512Digest", r["problems"])

    def test_inline_does_not_need_digest(self):
        r = ac.classify_feed(feed(item(enc_attrs=f"{ED} {ML}")))
        self.assertEqual(r["problems"], [])

    def test_cdata_mention_does_not_count(self):
        notes = "<description><![CDATA[<p>We added mlDsaSignature and sparkle:mlDsaSignature=\"x\"</p>]]></description>"
        r = ac.classify_feed(feed(item(enc_attrs=ED, extra=notes)))
        self.assertEqual(r["class"], "EdDSA")
        self.assertIsNone(r["mldsa"])
        self.assertEqual(r["other_sig_attrs"], [])

    def test_case_insensitive_names(self):
        r = ac.classify_feed(feed(item(enc_attrs=f'{ED} sparkle:mldsasignature="x"')))
        self.assertEqual(r["class"], "EdDSA + ML-DSA")


class Enclosure(unittest.TestCase):
    def test_relative_url(self):
        r = ac.classify_feed(feed(item(url="dl/a.zip", enc_attrs=ED)), "https://ex.com/feeds/app.xml")
        self.assertEqual(r["enclosure_url"], "https://ex.com/feeds/dl/a.zip")
        self.assertTrue(r["enclosure_https"])

    def test_relative_url_http_base(self):
        r = ac.classify_feed(feed(item(url="a.zip", enc_attrs=ED)), "http://ex.com/app.xml")
        self.assertFalse(r["enclosure_https"])
        self.assertIn("enclosure URL is not HTTPS", r["problems"])

    def test_relative_without_base(self):
        r = ac.classify_feed(feed(item(url="a.zip", enc_attrs=ED)))
        self.assertIsNone(r["enclosure_https"])

    def test_no_enclosure(self):
        r = ac.classify_feed("<rss><item><title>x</title></item></rss>")
        self.assertIsNone(r["enclosure_url"])
        self.assertIn("newest item has no enclosure", r["problems"])


class Newest(unittest.TestCase):
    def test_by_version_oldest_first(self):
        r = ac.classify_feed(feed(item("1.9", enc_attrs=DSA), item("1.10", enc_attrs=ED),
                                  item("1.2", enc_attrs=DSA)))
        self.assertEqual((r["newest_by"], r["class"], r["items"]), ("sparkle:version", "EdDSA", 3))

    def test_by_pubdate(self):
        a = '<item><pubDate>Mon, 01 Jan 2024 00:00:00 +0000</pubDate><enclosure url="https://e/a" sparkle:dsaSignature="x"/></item>'
        b = '<item><pubDate>Mon, 01 Jan 2025 00:00:00 +0000</pubDate><enclosure url="https://e/b" sparkle:edSignature="x"/></item>'
        r = ac.classify_feed(feed(a, b))
        self.assertEqual((r["newest_by"], r["class"]), ("pubDate", "EdDSA"))

    def test_first(self):
        a = '<item><enclosure url="https://e/a" sparkle:dsaSignature="x"/></item>'
        b = '<item><enclosure url="https://e/b" sparkle:edSignature="x"/></item>'
        r = ac.classify_feed(feed(a, b))
        self.assertEqual((r["newest_by"], r["class"]), ("first", "DSA only (legacy)"))


class Deltas(unittest.TestCase):
    def test_deltas(self):
        d = ('<sparkle:deltas>'
             f'<enclosure url="https://e/d1" sparkle:deltaFrom="1" {ED} {ML}/>'
             f'<enclosure url="https://e/d2" sparkle:deltaFrom="2" {ED}/>'
             f'<enclosure url="https://e/d3" sparkle:deltaFrom="3"/>'
             '</sparkle:deltas>')
        r = ac.classify_feed(feed(item("5", enc_attrs=f"{ED} {ML}", extra=d)))
        self.assertEqual((r["deltas"], r["deltas_signed_eddsa"], r["deltas_signed_mldsa"]), (3, 2, 1))
        self.assertEqual(r["enclosure_url"], "https://example.com/a.zip")
        self.assertTrue(any("deltas lack an EdDSA" in p for p in r["problems"]))

    def test_no_deltas(self):
        r = ac.classify_feed(feed(item(enc_attrs=ED)))
        self.assertEqual((r["deltas"], r["deltas_signed_eddsa"], r["deltas_signed_mldsa"]), (0, 0, 0))


class Plist(unittest.TestCase):
    DATA = {"SUFeedURL": "https://ex.com/app.xml", "SUPublicEDKey": "abcdefghijklmnop==",
            "SURequireSignedFeed": True}

    def _check(self, fmt):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "Info.plist"
            p.write_bytes(plistlib.dumps(self.DATA, fmt=fmt))
            r = ac.check_plist(p)
        self.assertTrue(r["present"]["SUPublicEDKey"])
        self.assertFalse(r["present"]["SUPublicMLDSAKey"])
        self.assertFalse(r["present"]["SUPublicDSAKey"])
        self.assertTrue(r["SURequireSignedFeed"])
        self.assertEqual(r["SUFeedURL"], "https://ex.com/app.xml")
        self.assertEqual(r["key_prefixes"]["SUPublicEDKey"], "abcdefgh...")
        self.assertNotIn("abcdefghijklmnop", json.dumps(r))

    def test_xml(self):
        self._check(plistlib.FMT_XML)

    def test_binary(self):
        self._check(plistlib.FMT_BINARY)

    def test_app_bundle(self):
        with tempfile.TemporaryDirectory() as d:
            c = Path(d) / "X.app" / "Contents"
            c.mkdir(parents=True)
            (c / "Info.plist").write_bytes(plistlib.dumps({"SUPublicMLDSAKey": "zzzzzzzzzz"}))
            r = ac.check_plist(Path(d) / "X.app")
        self.assertTrue(r["present"]["SUPublicMLDSAKey"])

    def test_bad_plist(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "Info.plist"
            p.write_text("not a plist")
            with self.assertRaises(ValueError):
                ac.check_plist(p)


class Consistency(unittest.TestCase):
    def notes(self, enc, plist):
        res = ac.classify_feed(feed(item(enc_attrs=enc)))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "Info.plist"
            p.write_bytes(plistlib.dumps(plist))
            return " ".join(ac.consistency(res, ac.check_plist(p)))

    def test_mldsa_ignored(self):
        self.assertIn("app ignores it", self.notes(f"{ED} {ML}", {"SUPublicEDKey": "k"}))

    def test_ed_key_no_signature(self):
        self.assertIn("update will fail", self.notes(DSA, {"SUPublicEDKey": "k"}))

    def test_dsa_only_key(self):
        self.assertIn("pins only a DSA key", self.notes(DSA, {"SUPublicDSAKey": "k"}))


class Cli(unittest.TestCase):
    def run_cli(self, text, *extra):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "feed.xml"
            p.write_text(text, encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                code = ac.main([str(p), *extra])
        return code, out.getvalue()

    def test_exit_codes(self):
        for enc, code in ((f"{ED} {ML}", 0), (ED, 1), (DSA, 2), ("", 3)):
            self.assertEqual(self.run_cli(feed(item(enc_attrs=enc)))[0], code, enc)

    def test_json(self):
        code, out = self.run_cli(feed(item(enc_attrs=ED)), "--json")
        data = json.loads(out)
        self.assertEqual((code, data["level"], data["classify"]["class"]), (1, 2, "EdDSA"))

    def test_missing_file(self):
        self.assertEqual(ac.main(["no-such-file.xml"]), 4)

    def test_refuses_ftp(self):
        self.assertEqual(ac.main(["ftp://example.com/a.xml"]), 4)


# --- parity with classify.py (reimplemented here; classify.py runs at import) -------------------
def _ref_sig(it):
    ed, dsa = "sparkle:edSignature" in it, "sparkle:dsaSignature" in it
    if ed and dsa:
        return "EdDSA + legacy DSA"
    if ed:
        return "EdDSA"
    if dsa:
        return "DSA only (legacy)"
    if _ref_other(it):
        return "other signature attribute"
    return "no signature in feed"


_C = re.compile(r"<!\[CDATA\[.*?\]\]>|<!--.*?-->", re.S)
_T = re.compile(r"<([A-Za-z_][^\s<>/=]*)((?:\s+[^<>]*?)?)\s*/?>", re.S)
_A = re.compile(r"([^\s=<>\"']+)\s*=\s*(?:\"[^\"]*\"|'[^']*')")
_IGN = {"sparkle:validatebundlecodesignature", "sparkle:edsignaturekey"}


def _ref_other(it):
    found = []
    for m in _T.finditer(_C.sub("", it)):
        for n in [m.group(1)] + _A.findall(m.group(2)):
            nl = n.lower()
            if "signature" not in nl or nl in _IGN or n in ("sparkle:edSignature", "sparkle:dsaSignature"):
                continue
            if n not in found:
                found.append(n)
    return found


def _ref_newest(items):
    def vk(i):
        m = re.search(r'sparkle:version\s*=\s*["\']([^"\']+)|<sparkle:version>\s*([^<]+)<', i, re.I)
        if not m:
            return None
        parts = re.findall(r"\d+", (m.group(1) or m.group(2)).strip())
        return tuple(int(p) for p in parts) if parts else None

    def pk(i):
        m = re.search(r"<pubDate>(.*?)</pubDate>", i, re.S | re.I)
        try:
            return parsedate_to_datetime(m.group(1).strip()).timestamp()
        except Exception:
            return None
    vs = [vk(i) for i in items]
    if all(v is not None for v in vs):
        return max(zip(vs, items))[1], "sparkle:version"
    ps = [pk(i) for i in items]
    if all(p is not None for p in ps):
        return max(zip(ps, items))[1], "pubDate"
    return items[0], "first"


class Parity(unittest.TestCase):
    @unittest.skipUnless(RAW_DIR.is_dir(), f"raw feed folder missing: {RAW_DIR}")
    def test_parity_with_classify_py(self):
        checked = mismatches = skipped = 0
        bad = []
        for f in sorted(RAW_DIR.glob("*.xml")):
            body = f.read_text(encoding="utf-8", errors="replace")
            items = re.findall(r"<item\b.*?</item>", body, re.S | re.I)
            if not items:
                skipped += 1
                continue
            it, how = _ref_newest(items)
            r = ac.classify_feed(body)
            checked += 1
            if r["class"] != _ref_sig(it) or r["newest_by"] != how or r["items"] != len(items):
                mismatches += 1
                bad.append((f.name, r["class"], _ref_sig(it)))
        print(f"\nparity: checked {checked}, mismatches {mismatches}, skipped (no items) {skipped}")
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
