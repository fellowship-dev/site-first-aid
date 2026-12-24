import datetime as dt
import gzip
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from examples.make_demo import BROKEN_PAGE
from site_first_aid import outside
from site_first_aid.report import Report

NOW = dt.datetime(2026, 12, 24, tzinfo=dt.timezone.utc)
LONG = "<p>An ordinary sentence about web sites.</p>" * 100
PAGES = {
    "/ok": (200, "<title>Fine</title><p>Welcome</p>" + LONG),
    "/broken": (200, BROKEN_PAGE),
    "/es": (500, "<p>Ha habido un error crítico en esta web.</p>"),
    "/db": (500, "<h1>Error establishing a database connection</h1>"),
    "/fatal": (200, "<br /><b>Fatal error</b>:  Uncaught Error: x in /srv/a.php:3 Stack trace: #0 {main} thrown in "
                    "<b>/srv/a.php</b> on line <b>3</b><br />"),
    "/article": (200, "<p>How to fix: There has been a critical error on this website.</p>"
                      "<pre>Fatal error: x in /srv/a.php on line 3</pre>" + LONG),
    "/cut": (200, LONG + "<p>There has been a critical error on this website.</p>"),
    "/blank": (200, ""),
    "/refused": (403, "no"),
    "/quoted": (200, "<p>Fatal error: Uncaught Error: x in /srv/a.php on line 3</p>" + LONG),
    "/open-tag": (200, "<pre><code>x</pre><p>There has been a critical error on this website.</p>"),
    "/odd-markup": (200, "<p>x</p><![foo bar]><p>There has been a critical error on this website.</p>"),
    "/empty500": (500, ""),
}


class Handler(BaseHTTPRequestHandler):
    methods = set()

    def do_GET(self):
        self.methods.add(self.command)
        if self.path == "/loop":
            return self.forward("/loop")
        if self.path == "/cookie":
            if "seen=1" in self.headers.get("Cookie", ""):
                return self.page(*PAGES["/ok"])
            return self.forward("/cookie", "seen=1; Path=/")
        if self.path == "/file":
            return self.forward("file:///etc/hosts")
        if self.path == "/bad":
            return self.forward("http://[broken/")
        if self.path == "/latin":
            return self.raw("<meta charset='iso-8859-1'><p>Hubo un error crítico en este sitio web.</p>".encode("latin-1"))
        if self.path == "/gzip":
            return self.raw(gzip.compress(b"<p>Error establishing a database connection</p>"), "gzip")
        self.page(*PAGES.get(self.path, (404, "nothing")))

    def forward(self, to, cookie=None):
        self.send_response(302)
        self.send_header("Location", to)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def raw(self, body, encoding=None):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        if encoding:
            self.send_header("Content-Encoding", encoding)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def page(self, status, text):
        body = text.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass            # the certificate check hangs up on purpose


def serve(case, context=None):
    server = QuietServer(("127.0.0.1", 0), Handler)
    if context:
        server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    case.addClassCleanup(server.server_close)
    case.addClassCleanup(server.shutdown)
    return server.server_address[1]


class Pages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = serve(cls)

    def codes(self, path):
        self.report = outside.check(f"http://127.0.0.1:{self.port}{path}", timeout=5)
        return {f["code"]: f["level"] for f in self.report.findings}

    def test_pages(self):
        for path, code, level in (
                ("/ok", "status", "ok"), ("/broken", "error_critical", "problem"), ("/broken", "php_warning", "look"),
                ("/es", "error_critical", "problem"), ("/db", "error_database", "problem"),
                ("/fatal", "php_fatal", "problem"), ("/article", "error_critical", "look"),
                ("/cut", "error_critical", "problem"), ("/blank", "blank_page", "problem"),
                ("/refused", "refused", "look"), ("/none", "bad_status", "problem"),
                ("/loop", "forward_loop", "problem"), ("/bad", "unreachable", "problem"),
                ("/quoted", "php_quoted", "look"), ("/latin", "error_critical", "problem"),
                ("/gzip", "error_database", "problem"), ("/open-tag", "error_critical", "problem"),
                ("/odd-markup", "error_critical", "problem"), ("/empty500", "bad_status", "problem"), ("/file", "unreachable", "problem"), ("/cookie", "status", "ok")):
            with self.subTest(path=path, code=code):
                self.assertEqual(self.codes(path).get(code), level)

    def test_code_sample_is_not_an_error(self):
        self.assertNotIn("php_fatal", self.codes("/article"))

    def test_one_fault_counts_once(self):
        self.codes("/db")
        self.assertEqual(self.report.count("problem"), 1)

    def test_generator(self):
        self.codes("/broken")
        self.assertIn("WordPress 6.7.1", self.report.as_text())

    def test_only_reads(self):
        self.codes("/ok")
        self.assertEqual(Handler.methods, {"GET"})

    def test_bad_input(self):
        for url in ("ftp://a.example", "https://user:pw@a.example", "https://"):
            with self.subTest(url), self.assertRaises(ValueError):
                outside.check(url)


class Addresses(unittest.TestCase):
    """Four spellings of an invented domain, without a network."""

    def run_with(self, answers, body="<title>x</title><p>hello</p>"):
        def fetch(url, timeout, cookies):
            p = urlsplit(url)
            status, to = answers[f"{p.scheme}://{p.hostname}"]
            if status == 0:
                raise OSError("connection refused")
            return {"url": url, "status": status, "headers": Headers({"Location": to} if to else {}), "body": body, "error": ""}
        good = {"error": "", "code": 0, "until": NOW + dt.timedelta(days=60)}
        with mock.patch.object(outside, "fetch", fetch), mock.patch.object(outside, "certificate", return_value=good):
            self.report = outside.check("https://posada.example", now=NOW)
        return self.report.codes()

    def test_all_to_one(self):
        home = "https://posada.example/"
        self.assertIn("addresses", self.run_with({
            "https://posada.example": (200, None), "http://posada.example": (301, home),
            "https://www.posada.example": (301, home), "http://www.posada.example": (301, home)}))

    def test_two_addresses_and_plain_http(self):
        ok = (200, None)
        codes = self.run_with({"https://posada.example": ok, "http://posada.example": ok,
                               "https://www.posada.example": ok, "http://www.posada.example": ok})
        self.assertIn("http_stays", codes)
        self.assertIn("www_differs", codes)

    def test_www_broken(self):
        ok, bad = (200, None), (0, None)
        self.assertIn("address_differs", self.run_with({"https://posada.example": ok, "http://posada.example": ok,
                      "https://www.posada.example": bad, "http://www.posada.example": bad}))

    def test_mixed_content(self):
        ok = (200, None)
        self.assertIn("mixed_content", self.run_with(
            dict.fromkeys(("https://posada.example", "http://posada.example", "https://www.posada.example",
                           "http://www.posada.example"), ok), '<p>x</p><img src="http://posada.example/a.jpg">'))

    def test_other_spelling_is_offered_when_this_one_fails(self):
        ok, bad = (200, None), (0, None)
        with mock.patch.object(outside, "report_certificate"):
            self.run_with({"https://posada.example": bad, "http://posada.example": ok,
                           "https://www.posada.example": bad, "http://www.posada.example": ok})
        self.assertIn("http://posada.example", next(f for f in self.report.findings if f["code"] == "unreachable")["next"])

    def test_accents_are_not_another_domain(self):
        self.assertTrue(outside._same_site("müller.example", "www.xn--mller-kva.example"))

    def test_certificate_of_the_last_address_is_checked(self):
        other = "https://posada-new.example/"
        self.run_with({"https://posada.example": (301, other), "http://posada.example": (301, other),
                       "https://www.posada.example": (301, other), "http://www.posada.example": (301, other),
                       "https://posada-new.example": (200, None)})
        self.assertIn("certificate of posada-new.example", self.report.as_text())

    def test_which_names_get_a_www_partner(self):
        def hosts(url):
            return {h for _, h in outside._addresses(urlsplit(url))}
        self.assertEqual(hosts("https://a.example"), {"a.example", "www.a.example"})
        self.assertEqual(hosts("https://www.a.co.uk"), {"a.co.uk", "www.a.co.uk"})
        self.assertEqual(hosts("https://shop.posada.example"), {"shop.posada.example"})
        self.assertEqual(hosts("https://shop.abc.example"), {"shop.abc.example"})
        self.assertEqual(hosts("http://127.0.0.1"), set())


class Headers(dict):
    def get_all(self, name):
        return []


def der(tag, body):
    size = len(body)
    return bytes([tag]) + (bytes([size]) if size < 128 else bytes([0x82]) + size.to_bytes(2, "big")) + body


class Certificates(unittest.TestCase):
    def codes(self, **cert):
        report = Report("x", "x")
        outside.report_certificate(report, "a.example", {"error": "", "code": 0, "until": None, **cert}, NOW)
        return report.codes()

    def test_dates(self):
        validity = der(0x30, der(0x17, b"260901000000Z") + der(0x18, b"20261130120000Z"))
        filler = der(0x30, b"\x05\x00" * 80)
        cert = der(0x30, der(0x30, der(0xA0, b"\x02\x01\x02") + der(2, b"\x01") + filler + filler + validity))
        self.assertEqual(outside.certificate_dates(cert)[1], dt.datetime(2026, 11, 30, 12, tzinfo=dt.timezone.utc))

    def test_judgement(self):
        for days, code, expected in ((-24, 10, "certificate_expired"), (5, 0, "certificate_soon"), (60, 0, "certificate"),
                                     (60, 62, "certificate_name"), (60, 18, "certificate_untrusted"),
                                     (60, 20, "certificate_chain")):
            with self.subTest(expected):
                self.assertEqual(self.codes(until=NOW + dt.timedelta(days=days), code=code), [expected])
        self.assertEqual(self.codes(code=-1), ["no_https"])

    @unittest.skipUnless(shutil.which("openssl"), "openssl is not installed")
    def test_real_connection_with_untrusted_certificate(self):
        with tempfile.TemporaryDirectory() as tmp:
            key, crt = f"{tmp}/k.pem", f"{tmp}/c.pem"
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "30", "-subj",
                            "/CN=posada.example", "-keyout", key, "-out", crt], check=True, capture_output=True)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(crt, key)
        port = serve(type(self), ctx)
        report = outside.check(f"https://127.0.0.1:{port}/broken", timeout=5)
        self.assertIn("certificate_untrusted", report.codes())
        self.assertIn("error_critical", report.codes())          # the page behind it is still read


if __name__ == "__main__":
    unittest.main()
