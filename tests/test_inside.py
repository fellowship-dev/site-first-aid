import contextlib
import datetime as dt
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from examples.make_demo import build
from site_first_aid import cli, inside

NOW = dt.datetime.now(dt.timezone.utc)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = build(Path(tmp.name), NOW)
        self.site = self.dir / "site"

    def put(self, name, text):
        path = self.site / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def log(self, message, when=NOW):
        self.put("wp-content/debug.log", f"[{when:%d-%b-%Y %H:%M:%S} UTC] PHP Fatal error:  {message}\n")

    def run_check(self, **kw):
        kw.setdefault("checksums", self.dir / "checksums.json")
        self.report = inside.check(self.site, now=NOW, **kw)
        return self.report

    def finding(self, code, **kw):
        return next((f for f in self.run_check(**kw).findings if f["code"] == code), None)


class ErrorLog(Base):
    def test_names_plugin_and_php_need(self):
        f = self.finding("fatal_error", php="7.4")
        self.assertEqual(f["level"], "problem")
        self.assertIn('plugin "Demo Bookings" 3.2.0', f["title"])
        self.assertIn("needs PHP 8.1 or newer and the site runs 7.4", f["detail"])
        self.assertIn("line 27", f["items"][1])

    def test_no_secret_is_printed(self):
        r = self.run_check(php="7.4")
        self.assertNotIn("invented-secret", r.as_text() + r.as_json())

    def test_core_file_with_plugin_in_trace(self):
        self.log("Uncaught TypeError: count() bad in /srv/x/wp-includes/load.php:9\nStack trace:\n"
                 "#0 /srv/x/wp-content/plugins/old-gallery/old-gallery.php(3): f()\n#1 {main}\n  thrown in "
                 "/srv/x/wp-includes/load.php on line 9")
        self.assertIn('happened while the plugin "Old Gallery" 1.0 was running', self.finding("fatal_error")["title"])

    def test_memory(self):
        self.log("Allowed memory size of 67108864 bytes exhausted (tried to allocate 20480 bytes) in "
                 "/srv/wp-content/plugins/old-gallery/old-gallery.php on line 3")
        f = self.finding("memory")
        self.assertIn("64 MB", f["title"])
        self.assertEqual(f["items"], ["wp-config.php: WP_MEMORY_LIMIT 64M"])      # not the commented-out one

    def test_theme_step_warns_about_renaming(self):
        self.log("Uncaught Error: x in /srv/wp-content/themes/demo-theme/header.php:2")
        self.assertIn("Do not just rename the theme folder", self.finding("fatal_error")["next"])

    def test_old_error_is_not_a_problem_today(self):
        self.log("Uncaught Error: x in /srv/wp-content/plugins/old-gallery/a.php:2", NOW - dt.timedelta(days=40))
        f = self.finding("fatal_error")
        self.assertEqual(f["level"], "look")
        self.assertIn("40 days ago", f["detail"])

    def test_apache_format_and_removed_function(self):
        log = self.dir / "apache.log"
        log.write_text(f"[{NOW:%a %b %d %H:%M:%S}.123456 {NOW:%Y}] [php:error] [pid 9] [client 192.0.2.1:5] PHP Fatal error:  "
                       "Uncaught Error: Call to undefined function create_function() in "
                       "/srv/wp-content/plugins/old-gallery/old-gallery.php:8\n")
        (self.site / "wp-content/debug.log").unlink()
        f = self.finding("fatal_error", logs=[log])
        self.assertIn("Old Gallery", f["title"])
        self.assertIn("PHP 8.0 removed", f["detail"])

    def test_composer_check(self):
        self.put("wp-content/plugins/old-gallery/vendor/composer/platform_check.php",
                 "<?php if (!(PHP_VERSION_ID >= 80200)) { $issues[] = 'x'; }")
        self.assertIn("Old Gallery 1.0 (plugins/old-gallery) needs PHP 8.2.0", self.finding("php_version", php="8.1")["items"])

    def test_no_log(self):
        (self.site / "wp-content/debug.log").unlink()
        self.assertIn("no_log", self.run_check().codes())

    def test_odd_log_does_not_stop_it(self):
        self.put("wp-content/debug.log", "[99-Foo-2026 10:10:10 Nowhere/Land] PHP Fatal error:  boom\n\x00\xff")
        self.assertIn("fatal_error", self.run_check().codes())


class Maintenance(Base):
    def test_states(self):
        stamp = int(NOW.timestamp())
        for text, level in ((f"<?php $upgrading = {stamp - 60}; ?>", "problem"),
                            (f"<?php $upgrading = {stamp - 86400 * 3}; ?>", "look"),
                            ("<?php $upgrading = time(); ?>", "problem")):
            with self.subTest(text):
                self.put(".maintenance", text)
                self.assertEqual(self.finding("maintenance")["level"], level)


class CoreFiles(Base):
    def test_one_changed_file(self):
        f = self.finding("core_files")
        self.assertEqual(f["items"], ["changed: wp-includes/load.php"])

    def test_extra_and_missing(self):
        self.put("wp-includes/class-x.php", "<?php")
        (self.site / "wp-login.php").unlink()
        self.assertEqual(self.finding("core_files")["items"][1:],
                         ["missing: wp-login.php", "not official: wp-includes/class-x.php"])

    def test_half_finished_update(self):
        path = self.dir / "checksums.json"
        data = json.loads(path.read_text())
        for n in range(30):
            self.put(f"wp-admin/f{n}.php", "<?php // newer\n")
            data["checksums"][f"wp-admin/f{n}.php"] = "0" * 32
        path.write_text(json.dumps(data))
        self.assertIn("half_update", self.run_check().codes())

    def test_small_half_finished_update(self):
        path = self.dir / "checksums.json"
        data = json.loads(path.read_text())
        for name in ("wp-admin/about.php", "wp-admin/js/nav-menu.js"):
            self.put(name, "newer\n")
            data["checksums"][name] = "0" * 32
        path.write_text(json.dumps(data))
        self.assertIn("half_update", self.run_check().codes())

    def test_update_leftovers(self):
        (self.site / "wp-content/upgrade/core-abc").mkdir(parents=True)
        self.assertIn("half_update", self.run_check().codes())

    def test_missing_version_file(self):
        (self.site / "wp-includes/version.php").unlink()
        self.assertIn("no_version", self.run_check().codes())

    def test_language_fallback_ignores_translated_files(self):
        sums = json.loads((self.dir / "checksums.json").read_text())["checksums"]
        sums["wp-includes/version.php"] = "0" * 32
        with mock.patch.object(inside, "official_checksums", return_value=(sums, False)):
            self.assertEqual(len(self.finding("core_files", checksums=None)["items"]), 1)

    def test_offline_asks_nobody(self):
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError):
            self.run_check(checksums=None, offline=True)


class HackTraces(Base):
    def test_uploads(self):
        self.put("wp-content/uploads/a.jpg", "GIF89a<?php echo 1;")
        f = self.finding("php_in_uploads")
        self.assertEqual(len(f["items"]), 2)                     # the "Silence is golden" file is left out
        self.assertNotIn("uploads/index.php", " ".join(f["items"]))

    def test_uploads_rule(self):
        self.assertIn("uploads_not_blocked", self.run_check().codes())
        self.put("wp-content/uploads/.htaccess", '<FilesMatch "\\.(php|phar)$">\nRequire all denied\n</FilesMatch>\n')
        self.assertNotIn("uploads_not_blocked", self.run_check().codes())

    def test_date_set_back(self):
        day, now = 86400, NOW.timestamp()
        old = [(f"f{n}", now - 90 * day, now - 90 * day) for n in range(100)]
        recent, back, copied = inside.changed_files(old + [("new", now - day, now - day),
                                                           ("faked", now - 90 * day, now - day)], now, 7)
        self.assertEqual([e[0] for e in recent], ["new"])
        self.assertEqual([e[0] for e in back], ["faked"])
        self.assertFalse(copied)

    def test_copied_folder_is_not_called_faked(self):
        day, now = 86400, NOW.timestamp()
        _, back, copied = inside.changed_files([(f"f{n}", now - 90 * day, now) for n in range(100)], now, 7)
        self.assertEqual((back, copied), ([], True))

    def test_silent_code(self):
        self.put("wp-content/mu-plugins/x.php", "<?php")
        self.put(".user.ini", "auto_prepend_file = /tmp/x.php\n")
        self.assertEqual(len(self.finding("silent_code")["items"]), 2)

    def test_clean_copy(self):
        copy = self.dir / "official/demo-theme"
        copy.mkdir(parents=True)
        (copy / "style.css").write_text((self.site / "wp-content/themes/demo-theme/style.css").read_text())
        self.assertEqual(self.finding("clean_copy", clean_copies=[copy])["items"], ["added: header.php"])


class CommandLine(Base):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def test_json_and_exit_code(self):
        code, out, _ = self.run_cli("inside", self.site, "--json", "--checksums", self.dir / "checksums.json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["check"], "Inside check")

    def test_wrong_folder(self):
        code, _, err = self.run_cli("inside", self.dir / "broken")
        self.assertEqual(code, 2)
        self.assertIn("does not look like WordPress", err)

    def test_nothing_is_written(self):
        def state():
            return {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in self.dir.rglob("*")}
        before = state()
        self.run_cli("inside", self.site, "--offline", "--php", "7.4")
        self.run_cli("links", self.dir / "page.html", self.dir / "dump.sql")
        self.assertEqual(before, state())


if __name__ == "__main__":
    unittest.main()
