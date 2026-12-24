import gzip
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from examples.make_demo import DUMP, PAGE
from site_first_aid import links


def find(report, code):
    return next((f for f in report.findings if f["code"] == code), None)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def check(self, text, name="page.html", **kw):
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return links.check([path], **kw)


class Pages(Base):
    def hidden(self, markup):
        return [x["hidden"] for x in links.scan_html(markup)[0] if x["kind"] == "link"]

    def test_demo_page(self):
        r = self.check(PAGE)
        self.assertEqual(len(find(r, "hidden_links")["items"]), 2)
        self.assertIn("loans-spam.example", find(r, "outside_links")["items"][0])
        self.assertEqual(find(r, "common_links")["items"], ["www.instagram.com"])

    def test_ways_to_hide(self):
        for style in ("display: none", "visibility:hidden", "position:absolute;left:-9999px", "left:-999em",
                      "height:0;overflow:hidden", "font-size:0", "font-size:1px", "opacity:0", "text-indent:-9999px",
                      "display:none !important", "clip:rect(0,0,0,0)", "color:#fff;background:#fff"):
            with self.subTest(style):
                self.assertTrue(self.hidden(f'<div style="{style}"><p><a href="//spam.example">x</a></p></div>')[0])

    def test_normal_styles_are_not_hiding(self):
        for style in ("height:40px", "opacity:0.9", "left:-20px", "font-size:1em", "margin:0", "top:0",
                      "color:#fff;background:#000"):
            with self.subTest(style):
                self.assertEqual(self.hidden(f'<div style="{style}"><a href="//ok.example">x</a></div>'), [[]])

    def test_hiding_ends_with_its_element(self):
        self.assertEqual(self.hidden('<div style="display:none"><br><img src=x></div><a href="//a.example">x</a>'), [[]])

    def test_style_block_and_media_rule(self):
        self.assertTrue(self.hidden('<style>.q{display:none}</style><a class="q" href="//a.example">x</a>')[0])
        self.assertEqual(self.hidden('<style>@media print{.q{display:none}}</style><a class="q" href="//a.example">x</a>'),
                         [[]])

    def test_empty_link_text(self):
        self.assertEqual(self.hidden('<a href="//a.example"></a><a href="//b.example"><img src=x></a>'),
                         [["no text to click"], []])

    def test_other_kinds(self):
        kinds = {x["kind"] for x in links.scan_html(
            '<script src="//a.example/x.js"></script><iframe src="https://b.example"></iframe>'
            '<meta http-equiv="refresh" content="0; url=https://c.example/">'
            '<script>document.write("<a href=\\"https://d.example/\\">x</a>")</script>')[0]}
        self.assertEqual(kinds, {"script", "iframe", "automatic forward", "link written by a script"})

    def test_own_and_allowed_domains(self):
        r = self.check('<a href="https://shop.me.example">a</a><a href="https://friend.example">b</a>',
                       own=["https://www.me.example/"], allow=["friend.example"])
        self.assertIn("no_outside_links", r.codes())

    def test_similar_name_is_not_own(self):
        r = self.check('<a href="https://notme.example">a</a>', own=["me.example"])
        self.assertIsNotNone(find(r, "outside_links"))

    def test_broken_addresses_do_not_stop_it(self):
        self.check('<a href="http://[bad">x</a><a href="mailto:a@b.example">m</a><a>n</a><div style=>')

    def test_terminal_codes_are_removed(self):
        self.assertNotIn("\x1b", self.check('<a href="//a.example">\x1b[2Jx</a>').as_text())


class Dumps(Base):
    def test_demo_dump(self):
        r = self.check(DUMP, "dump.sql")
        self.assertEqual(len(find(r, "hidden_links")["items"]), 2)
        self.assertIn("revision", find(r, "hidden_links")["items"][1])
        # The widget link lost its hiding style, and is still listed.
        self.assertIn("widget_text", find(r, "outside_links")["items"][0])
        self.assertIn('Home page: page 31, "Welcome"', find(r, "settings")["items"])
        self.assertEqual(find(r, "administrators")["items"], ["owner", "support-x"])
        self.assertEqual(find(r, "tasks")["items"], ["refresh_promo"])

    def test_gzip(self):
        path = self.dir / "dump.sql.gz"
        path.write_bytes(gzip.compress(DUMP.encode()))
        self.assertIn("hidden_links", links.check([path]).codes())

    def test_values_with_semicolon_newline_and_quotes(self):
        sql = "INSERT INTO `t` (`ID`, `a`) VALUES (1, 'x;\ny''s (a), b'),\n(2, NULL);\nINSERT INTO t VALUES (3,'z');\n"
        rows = list(links.dump_rows(sql.splitlines(True)))
        self.assertEqual(rows[0], ("t", {"ID": "1", "a": "x;\ny's (a), b"}))
        self.assertEqual(rows[1][1]["a"], "NULL")
        self.assertEqual(len(rows), 3)

    def test_page_builder_json(self):
        value = json.dumps([{"html": '<a href="https://spam.example/x" style="display:none">buy</a>'}])
        value = value.replace("/", "\\/").replace("<", "\\u003c").replace(">", "\\u003e")
        value = value.replace("\\", "\\\\").replace('"', '\\"')
        sql = f"INSERT INTO `wp_postmeta` (`meta_id`,`meta_key`,`meta_value`) VALUES (5,'_builder','{value}');\n"
        self.assertIn("https://spam.example/x", find(self.check(sql, "d.sql", own=["me.example"]), "hidden_links")["items"][0])

    def test_unpublished_comments_are_only_counted(self):
        sql = ("INSERT INTO `wp_comments` (`comment_ID`,`comment_content`,`comment_approved`) VALUES "
               "(1,'<a href=\"http://spam.example\">x</a>','spam');\n")
        r = self.check(sql, "d.sql", own=["me.example"])
        self.assertIsNone(find(r, "outside_links"))
        self.assertIsNotNone(find(r, "waiting_comments"))


if __name__ == "__main__":
    unittest.main()
