"""Look at one public address the way a visitor does. Only GET requests."""
import datetime as dt
import http.client
import ipaddress
import re
import socket
import ssl
import zlib
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

from . import __version__, tls
from .markup import Parser, ascii_host
from .report import INFO, LOOK, OK, PROBLEM, Report, clean
from .symptoms import FATAL, MESSAGES, PHP_ERROR

MAX_BODY, MAX_HOPS = 3_000_000, 10
UTC = dt.timezone.utc


# ---------- certificate ----------

def _der(data, pos):
    """Read one DER element: (tag, content start, end)."""
    tag, length, pos = data[pos], data[pos + 1], pos + 2
    if length & 0x80:
        size = length & 0x7F
        length, pos = int.from_bytes(data[pos:pos + size], "big"), pos + size
    return tag, pos, pos + length


def certificate_dates(der):
    """(valid from, valid until) out of a certificate. Python only gives these for trusted ones."""
    _, pos, _ = _der(der, 0)
    _, pos, _ = _der(der, pos)
    tag, _, end = _der(der, pos)
    if tag == 0xA0:                         # optional version
        pos = end
    for _ in range(3):                      # serial number, algorithm, issuer
        pos = _der(der, pos)[2]
    _, pos, _ = _der(der, pos)
    dates = []
    for _ in range(2):
        tag, start, pos = _der(der, pos)
        text = der[start:pos].decode("ascii").rstrip("Z")
        if tag == 0x17:                     # two-digit year
            text = ("19" if int(text[:2]) >= 50 else "20") + text
        dates.append(dt.datetime.strptime(text, "%Y%m%d%H%M%S").replace(tzinfo=UTC))
    return tuple(dates)


def certificate(host, port=443, timeout=15):
    result = {"error": "", "code": 0, "until": None}
    for ctx in (tls.trusting(), tls.unchecked()):
        try:
            with socket.create_connection((host, port), timeout) as raw, \
                    ctx.wrap_socket(raw, server_hostname=host) as secure:
                result["until"] = certificate_dates(secure.getpeercert(True))[1]
                return result
        except ssl.SSLCertVerificationError as e:
            result["error"], result["code"] = e.verify_message, e.verify_code
        except (OSError, ValueError, IndexError) as e:
            result["error"] = result["error"] or f"no secure connection ({e})"
            result["code"] = result["code"] or -1
            return result
    return result


def report_certificate(report, host, cert, now):
    until, code = cert["until"], cert["code"]
    days = (until - now).total_seconds() / 86400 if until else None
    renew = "Renew it in the hosting panel, and find out why automatic renewal did not run."
    if days is not None and days < 0:
        report.add(PROBLEM, "certificate_expired", f"The certificate of {host} expired {int(-days)} day(s) ago",
                   f"It ended on {until:%Y-%m-%d}. Browsers show a full-page warning.", renew)
    elif code == 62:
        report.add(PROBLEM, "certificate_name", f"The certificate does not cover {host}",
                   "It was made for another name. Browsers show a full-page warning.",
                   "Ask for a certificate that includes the domain with and without www.")
    elif code == 20:
        report.add(LOOK, "certificate_chain", f"The certificate of {host} could not be traced to a known authority",
                   "Either the server leaves out the intermediate certificate, or this computer's own list of "
                   "authorities is missing.", "Open the site on a phone. If it warns too, install the full chain.")
    elif code == -1:
        report.add(PROBLEM, "no_https", f"{host} does not answer over https", cert["error"],
                   "Check in the hosting panel that a certificate is installed for this name.")
    elif code:
        report.add(PROBLEM, "certificate_untrusted", f"Browsers do not trust the certificate of {host}", cert["error"],
                   "Install a certificate from a public authority. Many hosts offer free ones.")
    elif days < 15:
        report.add(LOOK, "certificate_soon", f"The certificate of {host} ends in {int(days)} day(s)",
                   f"End date {until:%Y-%m-%d}. Automatic renewal has usually run by now.", renew)
    else:
        report.add(OK, "certificate", f"The certificate of {host} is valid until {until:%Y-%m-%d}")


# ---------- pages ----------

def _unpack(body, encoding):
    """Some servers compress without being asked."""
    if encoding.strip().lower() not in ("gzip", "x-gzip", "deflate"):
        return body
    for bits in (47, -15):                  # gzip or zlib, then bare deflate
        try:
            return zlib.decompressobj(bits).decompress(body, MAX_BODY)
        except zlib.error:
            continue
    return body


def _decode(body, charset):
    if not charset:
        m = re.search(rb"<meta[^>]+charset\s*=\s*[\"']?([\w-]+)", body[:4096], re.I)
        charset = m.group(1).decode("ascii", "replace") if m else "utf-8"
    try:
        return body.decode(charset, "replace")
    except (LookupError, ValueError):
        return body.decode("utf-8", "replace")


def fetch(url, timeout=15, cookies=""):
    parts = urlsplit(url)
    host = parts.hostname.encode("idna").decode("ascii")
    kind = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    # The certificate is judged separately, so a bad one must not hide the page behind it.
    extra = {"context": tls.unchecked()} if parts.scheme == "https" else {}
    conn = kind(host, parts.port, timeout=timeout, **extra)
    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=~") + ("?" + quote(parts.query, safe="/%:@!$&'()*+,;=~?")
                                                               if parts.query else "")
    headers = {"User-Agent": f"site-first-aid/{__version__}", "Accept": "text/html,*/*;q=0.5"}
    if cookies:
        headers["Cookie"] = cookies
    try:
        conn.request("GET", path, headers=headers)
        answer = conn.getresponse()
        try:
            body = answer.read(MAX_BODY)
        except http.client.IncompleteRead as e:
            body = e.partial
        body = _unpack(body, answer.headers.get("Content-Encoding", ""))
        text = _decode(body, answer.headers.get_content_charset())
        return {"url": url, "status": answer.status, "headers": answer.headers, "body": text, "error": ""}
    finally:
        conn.close()


def follow(url, timeout=15):
    """Open an address and follow its forwards. Returns the steps; the last one is the page."""
    steps, seen, jar = [], set(), {}
    while True:
        host = urlsplit(url).hostname
        cookies = "; ".join(f"{k}={v}" for k, v in jar.get(host, {}).items())
        if (url, cookies) in seen or len(steps) >= MAX_HOPS:
            steps[-1].update(error="the forwards never end", loop=True)
            return steps
        seen.add((url, cookies))
        try:
            step = fetch(url, timeout, cookies)
        except (OSError, http.client.HTTPException, UnicodeError, ValueError) as e:
            step = {"url": url, "status": 0, "headers": {}, "body": "", "error": clean(e) or type(e).__name__,
                    "no_name": isinstance(e, socket.gaierror)}
        steps.append(step)
        for cookie in (step["headers"].get_all("Set-Cookie") or []) if step["headers"] else []:
            name, _, value = cookie.split(";")[0].partition("=")
            jar.setdefault(host, {})[name.strip()] = value.strip()
        target = step["headers"].get("Location") if step["status"] in (301, 302, 303, 307, 308) else None
        if not target:
            return steps
        try:
            # Header text arrives as latin-1; addresses with accents are usually sent as UTF-8.
            target = target.encode("latin-1").decode("utf-8")
        except UnicodeError:
            pass
        try:
            url = urljoin(url, target)
            parts = urlsplit(url)
            usable = parts.scheme in ("http", "https") and parts.hostname
        except ValueError:
            usable = False
        if not usable:
            step["error"] = "forwards to an address that is not a web page"
            return steps
        url = urlunsplit(parts._replace(fragment="", path=parts.path or "/"))


class _Page(Parser):
    SKIP = {"script", "style", "pre", "code", "textarea", "template"}

    def __init__(self):
        super().__init__()
        self.text, self.title, self.generators, self.insecure = [], "", [], []
        self.skipping, self.in_title = [], False

    def handle_starttag(self, tag, attrs):
        attrs = {k: v or "" for k, v in attrs}
        if tag in self.SKIP:
            self.skipping.append(tag)
        self.in_title = tag == "title"
        if tag == "meta" and attrs.get("name", "").lower() == "generator":
            self.generators.append(attrs.get("content", ""))
        loads = attrs.get("src", "")
        if tag == "link" and "stylesheet" in attrs.get("rel", "").lower():
            loads = attrs.get("href", "")
        if tag == "form":
            loads = attrs.get("action", "")
        if tag != "a" and loads.lower().startswith("http://"):
            self.insecure.append(loads)

    def handle_endtag(self, tag):
        self.in_title = False
        if tag in self.skipping:            # also closes tags left open inside this one
            del self.skipping[len(self.skipping) - 1 - self.skipping[::-1].index(tag):]

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        if not self.skipping:
            self.text.append(data)


def read_page(body):
    page = _Page()
    page.feed(body)
    page.close()
    page.text = " ".join("".join(page.text).split())
    page.title = " ".join(page.title.split())
    return page


def report_errors(report, step, page):
    """Error text on the page counts even when the server says 200."""
    status, text, found = step["status"], page.text, False
    for code, pattern, meaning, next_step in MESSAGES:
        m = re.search(pattern, text, re.I)
        if not m:
            continue
        found = True
        # An article can quote an error. A real one fills a short page or ends a cut-off one.
        real = status >= 500 or len(text) < 1500 or len(text) - m.end() < 300
        note = " The server still answers 200, so monitoring tools can miss this." if real and status == 200 else ""
        report.add(PROBLEM if real else LOOK, "error_" + code,
                   f'The page {"shows" if real else "mentions"}: "{m.group(0)}"',
                   (meaning + note) if real else "The page is long, so this may be an article about the error.",
                   next_step if real else "Open the page and look.")
    errors = list(PHP_ERROR.finditer(text))
    for fatal in (True, False):
        matches = [m for m in errors if (m.group(1) in FATAL) == fatal]
        group = [m.groups() for m in matches]
        # A fatal error stops the page. With a lot of text after it, it is probably quoted.
        if fatal and group and status < 500 and len(text) - matches[-1].end() > 1500:
            found = True
            report.add(LOOK, "php_quoted", "The page contains the text of a fatal PHP error, and goes on after it",
                       "This may be an article about the error.", "Open the page and look.")
        elif group:
            found = True
            report.add(PROBLEM if fatal else LOOK, "php_fatal" if fatal else "php_warning",
                       "A fatal PHP error is printed on the page" if fatal
                       else f"{len(group)} PHP warning(s) are printed on the page",
                       "Visitors see it, and it shows folder names of the server." +
                       (" The server still answers 200." if status == 200 else ""),
                       "Fix the cause, and switch off display_errors so that errors go to a log.",
                       list(dict.fromkeys(f"{k}: {msg} ({path}, line {line})" for k, msg, path, line in group)))
    if status == 200 and not step["body"].strip():
        found = True
        report.add(PROBLEM, "blank_page", "The page is completely empty", "The server answers 200 with no content. "
                   "PHP often stops like this when error display is off.", "Read the PHP error log.")
    return found


def report_status(report, step, found_error, others=()):
    status = step["status"]
    challenge = "cf-mitigated" in step["headers"] or re.search(r"<title>Just a moment", step["body"])
    if step.get("loop"):
        report.add(PROBLEM, "forward_loop", "The address forwards in a circle, so the page never opens",
                   "Browsers show \"too many redirects\".", "Compare the site address in WordPress, the https setting of "
                   "the hosting panel or Cloudflare, and the forwards in .htaccess. Two of them disagree.")
    elif step["error"] and others:
        report.add(PROBLEM, "unreachable", "The page could not be opened at this address",
                   f"{step['url']}: {step['error']}", "It does open at " + ", ".join(others) + ". See below.")
    elif step["error"]:
        report.add(PROBLEM, "unreachable", "The page could not be opened", f"{step['url']}: {step['error']}",
                   "Check that the domain is paid, that its DNS points to the host, and that the host is running.")
    elif challenge or status in (401, 403, 429):
        report.add(LOOK, "refused", f"The server refused this check (status {status})",
                   "A firewall or password may block tools and still let visitors in.", "Open the page in a browser.")
    elif status >= 400 and found_error:
        report.add(INFO, "bad_status", f"The server answers with status {status}", "It belongs to the error above.")
    elif status >= 500:
        report.add(PROBLEM, "bad_status", f"The server answers with status {status}",
                   "The server failed and the page does not say why.",
                   "Read the PHP error log of the host. For WordPress, the inside check does that.")
    elif status >= 400:
        report.add(PROBLEM, "bad_status", f"The server answers with status {status}",
                   "404 means the page was not found.", "Check the address, and that the home page still exists.")
    elif not found_error:
        report.add(OK, "status", f"The page opens (status {status}) and shows no known error text")


# Endings such as .co.uk or .com.mx, where the site's own name is the third part from the end.
SECOND_LEVEL = {"ac", "co", "com", "edu", "gob", "gov", "gub", "ltd", "me", "ne", "net", "nom", "or", "org", "plc"}


def _addresses(parts):
    """The four usual ways to type the address, or just the one given."""
    host = parts.hostname
    bare = host[4:] if host.startswith("www.") else host
    labels = bare.split(".")
    try:
        ipaddress.ip_address(host)
        labels = []
    except ValueError:
        pass
    if parts.port or len(labels) < 2:
        return []
    hosts = [host]
    # shop.example.org has no www partner; example.org and example.co.uk do.
    if host != bare or len(labels) == 2 or (len(labels) == 3 and labels[1] in SECOND_LEVEL):
        hosts.append(bare if host != bare else "www." + bare)
    return [(s, h) for h in hosts for s in ("https", "http")]


def _same_site(a, b):
    a, b = (h[4:] if h.startswith("www.") else h for h in map(ascii_host, (a, b)))
    return a == b or a.endswith("." + b) or b.endswith("." + a)


def _show(steps):
    return " -> ".join(f"{s['url']} ({s['status'] or 'no answer'})" for s in steps)


def check(url, timeout=15, now=None):
    if "://" not in url:
        url = "https://" + url
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("give a web address such as https://example.org")
    if parts.username or parts.password:
        raise ValueError("the address contains a user name or password; remove it")
    url = urlunsplit(parts._replace(fragment="", path=parts.path or "/"))
    now = now or dt.datetime.now(UTC)
    report = Report("Outside check", url)

    routes = {}
    for scheme, host in _addresses(parts):
        routes[scheme, host] = follow(urlunsplit((scheme, host, parts.path or "/", parts.query, "")), timeout)
    steps = routes.get((parts.scheme, parts.hostname)) or follow(url, timeout)
    last = steps[-1]
    page = read_page(last["body"])
    others = [f"{s}://{h}" for (s, h), r in routes.items() if not r[-1]["error"] and 200 <= r[-1]["status"] < 400]
    report_status(report, last, report_errors(report, last, page), others)
    if len(steps) > 1:
        report.add(LOOK if len(steps) > 3 else INFO, "forwards", f"The address forwards {len(steps) - 1} time(s)", _show(steps),
                   "Forward straight to the final address." if len(steps) > 3 else "")
    if not _same_site(parts.hostname, urlsplit(last["url"]).hostname):
        report.add(LOOK, "other_domain", f"Visitors end on another domain: {urlsplit(last['url']).hostname}",
                   "Fine if you set it up. If not, the site may have been tampered with.")

    secure = list(dict.fromkeys(h for _, h in routes)) or ([parts.hostname] if parts.scheme == "https" else [])
    end = urlsplit(last["url"])
    if last["url"].startswith("https") and end.port in (None, 443) and end.hostname not in secure and secure:
        secure.append(end.hostname)         # visitors land here, so its certificate counts too
    for host in secure:
        if routes.get(("https", host), [{}])[0].get("no_name") or last.get("no_name") and host == end.hostname:
            continue        # the name does not exist; reported elsewhere
        report_certificate(report, host, certificate(host, parts.port if not routes and host == parts.hostname else 443, timeout), now)
    if not secure:
        report.skip("The certificate, because the address given is http on its own port or number.")

    if routes:
        report_routes(report, parts, routes)
    else:
        report.skip("Differences between http and https, and with and without www, for the same reason.")
    if last["url"].startswith("https") and page.insecure:
        report.add(LOOK, "mixed_content", f"The secure page loads {len(page.insecure)} thing(s) over plain http",
                   "Browsers block some of them, so images, styles or forms can break.",
                   "Change these addresses to https.", list(dict.fromkeys(page.insecure)))
    if page.generators:
        report.add(INFO, "generator", "The page says it is made with: " + ", ".join(page.generators),
                   "Useful to know what to update. The number can be hidden or out of date.")
    report.skip("Other pages of the site. Try the menu pages and the contact form yourself.")
    report.skip("What only search engines see, and what scripts add in the browser.")
    return report


def report_routes(report, parts, routes):
    lines, finals = [], {}
    for (scheme, host), steps in routes.items():
        last = steps[-1]
        lines.append(_show(steps) + (f" {last['error']}" if last["error"] else ""))
        finals[scheme, host] = last
    good = {k: v for k, v in finals.items() if 200 <= v["status"] < 400 and not v["error"]}
    bad = [k for k in finals if k not in good]
    if good and bad:
        report.add(PROBLEM, "address_differs", "The site opens with some spellings of its address and not with others",
                   "Working: " + ", ".join(f"{s}://{h}" for s, h in good) + ". Not working: " +
                   ", ".join(f"{s}://{h}" for s, h in bad) + ".",
                   "Point both names (with and without www) to the host and forward all to one address.", lines)
    plain = [h for (s, h), v in good.items() if s == "http" and v["url"].startswith("http://")]
    if plain:
        report.add(LOOK, "http_stays", "The site also opens without encryption: " + ", ".join(plain),
                   "Browsers mark it as not secure.", "Once the certificate is valid, forward http to https.")
    ends = {urlsplit(v["url"]).hostname for v in good.values()}
    if len(ends) > 1:
        titles = {read_page(v["body"]).title for v in good.values()}
        report.add(LOOK, "www_differs", "With and without www are two separate addresses",
                   f"Pages end on: {', '.join(sorted(ends))}." + (" Their titles differ too." if len(titles) > 1 else ""),
                   "Pick one and forward the other to it.")
    if not bad and not plain and len(ends) == 1:
        report.add(OK, "addresses", "http, https, www and no www all lead to the same secure address"
                   if len(routes) == 4 else "http and https lead to the same secure address")
