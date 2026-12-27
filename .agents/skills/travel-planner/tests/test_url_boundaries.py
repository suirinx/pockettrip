"""Parameterized golden-table tests for ``url_boundary.scan_url_end`` and public/search URL scrubbing (Phase B)."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import boundary  # noqa: E402
import handbook  # noqa: E402
import url_boundary  # noqa: E402

# Each tuple: (case_id, raw_text, expected_public_no_nav, expected_clean_search)
# Verified against the approved v5.3.0 / v1.2.0 golden standard (synthetic & demo-safe cases only).
URL_BOUNDARY_GOLDEN: tuple[tuple[str, str, str, str], ...] = (
    ("plain_public", "Visit https://example.org/guide?utm_source=x for hours.", "Visit https://example.org/guide for hours.", "Visit for hours."),
    ("trailing_punct", "Check https://example.org/info?a=1, and https://example.org/map?b=2!", "Check https://example.org/info, and https://example.org/map!", "Check , and !"),
    ("nav_query_google", "Go via https://www.google.com/maps/dir/?api=1&destination=35.68%2C139.76&token=SECRET ok", "Go via https://www.google.com/maps/dir/ ok", "Go via ok"),
    ("private_booking_path", "Order https://example.org/reservation/ABCDEF12?token=SECRET done", "Order done", "Order done"),
    ("localhost_drop", "Debug http://127.0.0.1:8080/secret?k=1 end", "Debug end", "Debug end"),
    ("ipv6_host", "See https://[2001:db8::1]:8443/path?k=1 ok", "See https://[2001:db8::1]:8443/path ok", "See ok"),
    ("array_query", "See https://example.org/search?order[id]=1&items[]=a&token=X ok", "See https://example.org/search ok", "See ok"),
    ("wiki_balanced_parens", "Read (https://en.wikipedia.org/wiki/Tokyo_(city)?ref=1) today", "Read (https://en.wikipedia.org/wiki/Tokyo_(city)) today", "Read () today"),
    ("trailing_unmatched_paren", "Visit https://example.org/path?x=1). Then lunch", "Visit https://example.org/path). Then lunch", "Visit ). Then lunch"),
    ("cjk_paren_prose", "看(https://example.org/a?q=1)后从西门进入", "看(https://example.org/a)后从西门进入", "看()后从西门进入"),
    ("unmatched_paren_continuing_query", "see https://example.org/a?next=abc)def&token=EXAMPLE then go", "see https://example.org/a then go", "see then go"),
    ("wrapped_paren_continuing_query", "(https://example.org/a?next=abc)def&token=EXAMPLE) ok", "(https://example.org/a) ok", "() ok"),
    ("markdown_pair", "[A](https://a.example/x?k=1),[B](https://b.example/y?k=2)", "[A](https://a.example/x),[B](https://b.example/y)", "[A](),[B]()"),
    ("paren_pair_slash", "(https://a.example/x?k=1)/(https://b.example/y?k=2)", "(https://a.example/x)/(https://b.example/y)", "()/()"),
    ("markdown_colon_tail", "[link](https://example.org/a?b=1):details", "[link](https://example.org/a):details", "[link]():details"),
    ("cjk_bracket_prose", "看https://example.org/walk?lang=en[map]后从西门进入", "看https://example.org/walk后从西门进入", "看后从西门进入"),
    ("cjk_bracket_continuing_query", "https://example.org/reservation?q=[JR]東京&token=TEST5678", "", ""),
    ("cjk_paren_continuing_query", "https://example.org/reservation?q=abc)東京&token=TEST5678", "", ""),
    ("cjk_bracket_paren_continuing_query", "https://example.org/reservation?q=[JR]東京(南口)&token=TEST5678", "", ""),
    ("cjk_nested_paren_bracket_query", "https://example.org/reservation?q=Tokyo([JR]東京)&token=TEST5678", "", ""),
    ("apos_st_johns", "St https://example.org/St_John's?q=东京&ref=1 ok", "St https://example.org/St_John's ok", "St ok"),
    ("apos_obrien", "https://example.org/O'Brien's_pub?x=1 ok", "https://example.org/O'Brien's_pub ok", "ok"),
    ("curly_apos_kings_cross", "https://example.org/King’s_Cross?ref=1 ok", "https://example.org/King’s_Cross ok", "ok"),
    ("curly_apos_ile_rousse", "看‘https://example.org/L’Île-Rousse/?ref=R12345’后进入", "看‘https://example.org/L’Île-Rousse/’后进入", "看‘’后进入"),
    ("straight_wrapped_ile_rousse_slash", "看'https://example.org/reserve?city=L'Île-Rousse&ref=R12345&next=/'后从正门进入", "看'https://example.org/reserve'后从正门进入", "看''后从正门进入"),
    ("straight_wrapped_ile_rousse_path", "看'https://example.org/L'Île-Rousse/?ref=R12345'后从后门进入", "看'https://example.org/L'Île-Rousse/'后从后门进入", "看''后从后门进入"),
    ("straight_wrapped_pair_comma", "'https://example.org/a?k=1','https://example.org/b?k=2'", "'https://example.org/a','https://example.org/b'", "'',''"),
    ("straight_wrapped_pair_paren", "('https://example.org/a?k=1'),('https://example.org/b?k=2')", "('https://example.org/a'),('https://example.org/b')", "(''),('')" ),
    ("straight_wrapped_pair_slash", "'https://example.org/a?k=1'/'Southgate' entrance", "'https://example.org/a'/'Southgate' entrance", "''/'Southgate' entrance"),
    ("straight_wrapped_pair_plus", "'https://example.org/a?k=1'+'label'", "'https://example.org/a'+'label'", "''+'label'"),
    ("straight_wrapped_apos_then_slash_label", "'https://example.org/St_John's?k=1'/'Southgate' gate", "'https://example.org/St_John's'/'Southgate' gate", "''/'Southgate' gate"),
    ("curly_wrapped_slash_label", "看‘https://example.org/a?k=1’/‘Southgate’入口", "看‘https://example.org/a’/‘Southgate’入口", "看‘’/‘Southgate’入口"),
    ("unwrapped_quoted_prose_label", "https://example.org/a?b=x'Gate-B' entrance", "https://example.org/a'Gate-B' entrance", "'Gate-B' entrance"),
    ("quoted_query_value_token", "https://example.org/reservation?token='TEST5678'", "", ""),
    ("quoted_query_value_ref", "https://example.org/a?b=x&ref='PNR998877', see map", "https://example.org/a, see map", ", see map"),
    ("quoted_query_value_list", "https://example.org/a?items='A','SECRET' ok", "https://example.org/a ok", "ok"),
    ("fullwidth_digits_and_katakana", "https://example.org/spot?t=１２：３０&q=ﾄｳｷｮｳ&city=东京、横浜 end", "https://example.org/spot end", "end"),
    ("cjk_brackets_stop", "【https://example.org/a?k=1】说明（https://example.org/b?k=2）", "【https://example.org/a】说明（https://example.org/b）", "【】说明（）"),
    ("proto_relative_search", "Go //maps.example.org/dir?k=1 now", "Go //maps.example.org/dir?k=1 now", "Go now"),
    ("bare_www_search", "Check www.example.org/tickets?ref=999 today", "Check www.example.org/tickets?ref=999 today", "Check today"),
    ("cjk_adjacent_www_search", "看www.example.org/tickets?ref=999后进门", "看www.example.org/tickets?ref=999后进门", "看"),
    ("hyphen_www_search", "Check www.my-museum.example.org/book?id=1 ok", "Check www.my-museum.example.org/book?id=1 ok", "Check ok"),
)


class UrlBoundaryGoldenTests(unittest.TestCase):
    def test_parameterized_golden_table(self) -> None:
        for case_id, raw, exp_pub, exp_search in URL_BOUNDARY_GOLDEN:
            with self.subTest(case=case_id):
                self.assertEqual(boundary.sanitize_public_text_urls(raw, allow_nav_query=False), exp_pub)
                self.assertEqual(handbook._clean_search_text(raw), exp_search)

    def test_nav_query_allowlist_preserves_coords_and_drops_token(self) -> None:
        raw = "Go via https://www.google.com/maps/dir/?api=1&destination=35.68%2C139.76&token=SECRET ok"
        out = boundary.sanitize_public_text_urls(raw, allow_nav_query=True)
        self.assertIn("destination=35.68%2C139.76", out)
        self.assertNotIn("SECRET", out)

    def test_reexport_and_fast_path_parity(self) -> None:
        self.assertIs(boundary._scan_url_end, url_boundary.scan_url_end)
        txt = "Visit https://example.org/simple/path?a=1&b=2. Next!"
        m = boundary._PUBLIC_TEXT_URL_START_RE.search(txt)
        assert m is not None
        end = url_boundary.scan_url_end(txt, m.start(), scan_from=m.end())
        self.assertEqual(txt[m.start():end], "https://example.org/simple/path?a=1&b=2")

    def test_public_demo_strings_contain_no_query_leak_in_search_index(self) -> None:
        trips_root = TESTS_DIR.parents[3] / "trips"
        for slug in ("demo-tokyo-yokohama-4d-en", "demo-tokyo-yokohama-4d", "demo-minimal-1d"):
            p = trips_root / slug / "trip.json"
            if not p.is_file():
                continue
            data = json.loads(p.read_text(encoding="utf-8"))
            for src in data.get("sources") or []:
                url = str((src or {}).get("url") or "")
                if url:
                    self.assertEqual(handbook._clean_search_text(url), "")


if __name__ == "__main__":
    unittest.main()
