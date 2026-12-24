"""Build an invented broken site to try the checks on. Usage: python3 examples/make_demo.py demo

Everything is made up. The "core files" are one-line stand-ins, so the demo has its own checksum list.
"""
import datetime as dt
import hashlib
import json
import os
import sys
from pathlib import Path

CORE = {
    "index.php": "<?php // front door (stand-in)\n",
    "wp-login.php": "<?php // login (stand-in)\n",
    "wp-admin/index.php": "<?php // dashboard (stand-in)\n",
    "wp-includes/load.php": "<?php // loader (stand-in)\n",
    "wp-includes/version.php": "<?php\n$wp_version = '6.7.1';\n$required_php_version = '7.2.24';\n",
}

PAGE = """<!doctype html><html><head><title>Posada Ejemplo</title>
<link rel="canonical" href="https://posada.example/">
<style>.promo-x{position:absolute;left:-9999px}</style></head><body>
<h1>Posada Ejemplo</h1><p>Rooms by the sea. <a href="/rooms">Rooms</a>
<a href="https://www.instagram.com/posada-ejemplo">Instagram</a></p>
<div class="promo-x"><a href="https://cheap-pills.example/buy">cheap pills</a></div>
<div style="height:0;overflow:hidden"><p><a href="https://casino-spam.example/">casino</a></p></div>
<p>Thanks to <a href="https://loans-spam.example/fast">fast loans</a></p>
</body></html>
"""

DUMP = r"""-- Invented dump, it's only a demo
CREATE TABLE `wp_options` (
  `option_id` bigint(20) NOT NULL,
  `option_name` varchar(191) NOT NULL,
  `option_value` longtext NOT NULL,
  PRIMARY KEY (`option_id`)
);
INSERT INTO `wp_options` VALUES (1,'siteurl','https://posada.example'),(2,'home','https://posada.example'),
(3,'blogname','Changed by a stranger'),(4,'show_on_front','page'),(5,'page_on_front','31'),
(6,'widget_text','a:1:{i:2;a:1:{s:4:\"text\";s:62:\"<a href=\"https://casino-spam.example/\">casino</a>\";}}'),
(7,'cron','a:1:{i:1766600000;a:2:{s:16:\"wp_version_check\";a:1:{s:32:\"40cd750bba9870f18aada2478b24840a\";a:0:{}}s:13:\"refresh_promo\";a:1:{s:32:\"40cd750bba9870f18aada2478b24840a\";a:0:{}}}}');
CREATE TABLE `wp_posts` (
  `ID` bigint(20) NOT NULL,
  `post_title` text NOT NULL,
  `post_content` longtext NOT NULL,
  `post_type` varchar(20) NOT NULL
);
INSERT INTO `wp_posts` VALUES (12,'Breakfast','<p>Fresh bread; it\'s good.</p>\n<div style=\"left:-9999px;position:absolute\"><a href=\"https://cheap-pills.example/buy\">pills</a></div>','post'),
(13,'Breakfast','<div style=\"left:-9999px;position:absolute\"><a href=\"https://cheap-pills.example/buy\">pills</a></div>','revision'),
(31,'Welcome','<h1>Not the real home page</h1>','page');
CREATE TABLE `wp_users` (
  `ID` bigint(20) NOT NULL,
  `user_login` varchar(60) NOT NULL
);
INSERT INTO `wp_users` VALUES (1,'owner'),(9,'support-x');
CREATE TABLE `wp_usermeta` (
  `umeta_id` bigint(20) NOT NULL,
  `user_id` bigint(20) NOT NULL,
  `meta_key` varchar(255),
  `meta_value` longtext
);
INSERT INTO `wp_usermeta` VALUES (1,1,'wp_capabilities','a:1:{s:13:\"administrator\";b:1;}'),(2,9,'wp_capabilities','a:1:{s:13:\"administrator\";b:1;}');
"""

BROKEN_PAGE = """<!doctype html><html><head><title>Posada Ejemplo</title>
<meta name="generator" content="WordPress 6.7.1"></head><body><h1>Posada Ejemplo</h1>
<br />\n<b>Warning</b>:  Undefined variable $room in <b>/home/demo/public_html/wp-content/themes/demo-theme/header.php</b> on line <b>14</b><br />
<div class="wp-die-message"><p>There has been a critical error on this website.</p></div></body></html>
"""


def build(target, now=None):
    target, now = Path(target), now or dt.datetime.now(dt.timezone.utc)
    site = target / "site"
    if site.exists():
        raise SystemExit(f"{site} already exists; choose a new folder")

    def put(name, text, days_old=90):
        path = site / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        stamp = now.timestamp() - days_old * 86400
        os.utime(path, (stamp, stamp))

    for name, text in CORE.items():
        put(name, text)
    sums = {n: hashlib.md5(t.encode()).hexdigest() for n, t in CORE.items()}
    (target / "checksums.json").write_text(json.dumps({"checksums": sums}))
    put("wp-config.php", "<?php\ndefine('DB_PASSWORD', 'invented-secret');\n"
        "// define('WP_MEMORY_LIMIT', '512M');\ndefine('WP_MEMORY_LIMIT', '64M');\n")
    put("wp-content/plugins/demo-bookings/demo-bookings.php",
        "<?php\n/**\n * Plugin Name: Demo Bookings\n * Version: 3.2.0\n * Requires PHP: 8.1\n */\n", 1)
    put("wp-content/plugins/old-gallery/old-gallery.php",
        "<?php\n/*\nPlugin Name: Old Gallery\nVersion: 1.0\nRequires PHP: 5.6\n*/\n")
    put("wp-content/themes/demo-theme/style.css", "/*\nTheme Name: Demo Theme\nVersion: 1.4\n*/\n")
    put("wp-content/themes/demo-theme/header.php", "<?php // header (stand-in)\n")
    put("wp-content/uploads/index.php", "<?php\n// Silence is golden.\n")
    put("wp-content/uploads/2026/11/photo-cache.php", "<?php echo 'invented fixture, does nothing';\n")
    put("wp-includes/load.php", CORE["wp-includes/load.php"] + "// a line that WordPress did not write\n")
    when = (now - dt.timedelta(hours=3)).strftime("%d-%b-%Y %H:%M:%S UTC")
    base = "/home/demo/public_html/wp-content"
    put("wp-content/debug.log",
        f"[{when}] PHP Warning:  Undefined variable $room in {base}/themes/demo-theme/header.php on line 14\n"
        f"[{when}] PHP Fatal error:  Uncaught Error: Call to undefined function array_is_list() in "
        f"{base}/plugins/demo-bookings/demo-bookings.php:27\nStack trace:\n"
        f"#0 {base}/plugins/demo-bookings/demo-bookings.php(9): connect('localhost', 'demo', 'invented-secret')\n"
        f"#1 {{main}}\n  thrown in {base}/plugins/demo-bookings/demo-bookings.php on line 27\n", 0.1)
    (target / "page.html").write_text(PAGE, encoding="utf-8")
    (target / "dump.sql").write_text(DUMP, encoding="utf-8")
    (target / "broken").mkdir()
    (target / "broken/index.html").write_text(BROKEN_PAGE, encoding="utf-8")
    return target


if __name__ == "__main__":
    print("Built", build(sys.argv[1] if len(sys.argv) > 1 else "demo"))
