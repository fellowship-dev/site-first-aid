"""Find outside links in saved HTML pages and in SQL dumps.

Every outside link is listed, hidden or not. WordPress can strip a hiding style
and leave the link, so a search for "display:none" alone misses real cases.
"""
import gzip
import html
import re
from pathlib import Path
from urllib.parse import urlsplit

from .markup import Parser, ascii_host
from .report import INFO, LOOK, OK, PROBLEM, Report, clean

VOID = set("area base br col embed hr img input link meta source track wbr".split())
WIDELY_USED = set("""facebook.com instagram.com x.com twitter.com youtube.com youtu.be linkedin.com
    pinterest.com tiktok.com threads.net vimeo.com wa.me api.whatsapp.com t.me maps.app.goo.gl
    google.com maps.google.com fonts.googleapis.com fonts.gstatic.com
    googletagmanager.com google-analytics.com gravatar.com secure.gravatar.com wordpress.org
    gmpg.org w3.org schema.org tripadvisor.com booking.com""".split())


# ---------- hiding styles ----------

def _number(value):
    m = re.match(r"\s*(-?\d*\.?\d+)\s*(px|em|rem|%|vw|vh|pt)?", value)
    if not m:
        return None
    scale = {"em": 16, "rem": 16, "vw": 10, "vh": 10, "%": 10}.get(m.group(2), 1)
    return float(m.group(1)) * scale


def hiding_reasons(style):
    rules = {}
    for part in style.lower().split(";"):
        name, sep, value = part.partition(":")
        if sep:
            rules[name.strip()] = value.replace("!important", "").strip()
    found = []
    if rules.get("display") == "none":
        found.append("display:none")
    if rules.get("visibility") in ("hidden", "collapse"):
        found.append("visibility:hidden")
    for name in ("left", "right", "top", "bottom", "text-indent", "margin-left", "margin-top"):
        n = _number(rules.get(name, ""))
        if n is not None and n <= -500:
            found.append(f"moved off the page ({name}:{rules[name]})")
    for name in ("height", "width", "max-height", "max-width", "font-size", "opacity"):
        n = _number(rules.get(name, ""))
        if n is not None and (n == 0 or (name in ("height", "width", "font-size") and 0 < n <= 1)):
            found.append(f"{name}:{rules[name]}")
    if re.search(r"rect\(\s*[01](px)?[\s,]+[01](px)?[\s,]+[01](px)?[\s,]+[01]", rules.get("clip", "")) \
            or re.search(r"inset\(\s*(50|100)%", rules.get("clip-path", "")):
        found.append("cut away (clip)")
    background = rules.get("background-color") or rules.get("background")
    if rules.get("color") and rules["color"] == background:
        found.append("text in the background colour")
    return found


def _hiding_selectors(markup):
    """Simple selectors (.a, #a, div.a) that hide content, from <style> blocks."""
    found = []
    for css in re.findall(r"<style\b[^>]*>(.*?)</style", markup, re.S | re.I):
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        css = re.sub(r"@media[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", css)
        for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
            why = hiding_reasons(body)
            for selector in selectors.split(",") if why else ():
                m = re.fullmatch(r"([a-zA-Z0-9]*)((?:[.#][\w-]+)+)", selector.strip())
                if m:
                    found.append((m.group(1).lower(), set(re.findall(r"[.#][\w-]+", m.group(2))), why))
    return found


# ---------- HTML ----------

# Elements a browser closes by itself when one of these starts.
CLOSED_BY = {"li": {"li"}, "option": {"option"}, "td": {"td", "th", "tr"}, "th": {"td", "th", "tr"}, "tr": {"tr"},
             "dt": {"dt", "dd"}, "dd": {"dt", "dd"},
             "p": set("""address article aside blockquote div dl fieldset footer form h1 h2 h3 h4 h5 h6 header hr main nav
                 ol p pre section table ul""".split())}
BARRIERS = {"ul", "ol", "table", "select", "dl", "div", "section", "button"}
PICTURES = {"img", "svg", "i", "picture", "video", "canvas", "object", "input", "button", "iframe"}


class _Scanner(Parser):
    def __init__(self, selectors=()):
        super().__init__()
        self.selectors, self.stack, self.links = selectors, [], []
        self.open_link, self.canonical = None, None

    def _why(self, tag, attrs):
        why = hiding_reasons(attrs.get("style") or "")
        if "hidden" in attrs:
            why.append("hidden attribute")
        names = {"." + c for c in (attrs.get("class") or "").split()}
        if attrs.get("id"):
            names.add("#" + attrs["id"])
        for sel_tag, wanted, reasons in self.selectors:
            if wanted <= names and sel_tag in ("", tag):
                why.extend(reasons)
        return why

    def _add(self, kind, url, why):
        self.links.append({"kind": kind, "url": (url or "").strip(), "text": "", "hidden": why, "image": False})
        return self.links[-1]

    def _close_implied(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            name = self.stack[i][0]
            if name in BARRIERS:
                return
            if tag in CLOSED_BY.get(name, ()):
                del self.stack[i:]

    def handle_starttag(self, tag, attrs):
        attrs = {k: v or "" for k, v in reversed(attrs)}
        self._close_implied(tag)
        why = self._why(tag, attrs)
        inherited = [r for _, reasons in self.stack for r in reasons]
        everything = list(dict.fromkeys(inherited + why))
        if tag in ("a", "area") and attrs.get("href"):
            link = self._add("link", attrs["href"], everything)
            # An icon or a spoken label is something to click, even without text.
            link["image"] = bool(attrs.get("aria-label") or attrs.get("title"))
            if tag == "a":
                self.open_link = link
        elif tag in ("script", "iframe", "embed") and attrs.get("src"):
            self._add(tag, attrs["src"], [])
        elif tag == "form" and attrs.get("action"):
            self._add("form", attrs["action"], [])
        elif tag == "meta" and attrs.get("http-equiv", "").lower() == "refresh":
            m = re.search(r"url\s*=\s*['\"]?([^'\";]+)", attrs.get("content", ""), re.I)
            if m:
                self._add("automatic forward", m.group(1), [])
        elif tag == "link" and attrs.get("rel", "").lower() == "canonical":
            self.canonical = attrs.get("href")
        elif self.open_link and (tag in PICTURES or (tag in ("span", "div", "em") and (attrs.get("class") or attrs.get("style")))):
            self.open_link["image"] = True
        if tag not in VOID:
            self.stack.append((tag, why))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "a":
            self.open_link = None
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if self.stack and self.stack[-1][0] == "script":
            for url in re.findall(r"href\s*=\s*\\?[\"']((?:https?:)?\\?/\\?/[^\"'\\ ]+(?:\\/[^\"'\\ ]*)*)", data):
                self._add("link written by a script", url.replace("\\/", "/"), [])
        elif self.open_link is not None:
            self.open_link["text"] += data


def host_of(url):
    try:
        parts = urlsplit("http:" + url if url.startswith("//") else url)
        host = ascii_host((parts.hostname or "").rstrip(".").lower())
        return host if parts.scheme.lower() in ("http", "https") else ""
    except ValueError:
        return ""


def scan_html(markup):
    """Return (links, canonical address)."""
    scanner = _Scanner(_hiding_selectors(markup))
    scanner.feed(markup)
    scanner.close()
    for link in scanner.links:
        link["host"] = host_of(link["url"])
        link["text"] = " ".join(link["text"].split())
        if link["kind"] == "link" and not link["text"] and not link["image"] and not link["hidden"]:
            link["hidden"] = ["no text to click"]
    return [x for x in scanner.links if x["host"]], scanner.canonical


# ---------- SQL dump ----------

_INSERT = re.compile(r"\s*(?:INSERT\s+(?:IGNORE\s+)?|REPLACE\s+)INTO\s+(?:`[^`]+`\.)?[`\"]?([\w$-]+)[`\"]?\s*"
                     r"(\([^()]*\))?\s*VALUES\s*", re.I)
_TOKEN = re.compile(r"'((?:[^'\\]|\\.|'')*)'|([(),])|([^'(),]+)", re.S)
_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "0": "\0", "Z": "\x1a"}


def _unescape(text):
    return re.sub(r"\\(.)|''", lambda m: _ESCAPES.get(m.group(1), m.group(1)) if m.group(1) else "'",
                  text, flags=re.S)


def statements(lines):
    """Join lines into SQL statements, respecting ; and line breaks inside strings."""
    buffer, inside = [], False
    for line in lines:
        if not buffer and (not line.strip() or line.startswith(("--", "#", "/*"))):
            continue
        buffer.append(line)
        pos = 0
        while pos < len(line):
            if inside:
                pos = re.compile(r"(?:[^'\\]|\\.)*", re.S).match(line, pos).end()
                if pos < len(line) and line[pos] == "'":
                    inside = False
                pos += 1
            else:
                quote = line.find("'", pos)
                if quote < 0:
                    break
                inside, pos = True, quote + 1
        if not inside and line.rstrip().endswith(";"):
            yield "".join(buffer)
            buffer = []
    if buffer:
        yield "".join(buffer)


def dump_rows(lines):
    """Yield (table, {column: value}) for every inserted row."""
    columns = {}
    for sql in statements(lines):
        created = re.match(r"\s*CREATE TABLE (?:IF NOT EXISTS )?[`\"]?([\w$-]+)[`\"]?", sql, re.I)
        if created:
            columns[created.group(1)] = re.findall(r"^\s*[`\"]([^`\"]+)[`\"]\s", sql, re.M)
            continue
        m = _INSERT.match(sql)
        if not m:
            continue
        table = m.group(1)
        names = re.findall(r"[\w$-]+", m.group(2) or "") or columns.get(table, [])
        row, value, depth = [], "", 0
        for text, mark, other in _TOKEN.findall(sql, m.end()):
            if mark == "(" and depth == 0:
                row, value, depth = [], "", 1
            elif mark == "(":
                depth += 1
            elif mark == ")" and depth > 1:
                depth -= 1
            elif mark in (",", ")") and mark and depth == 1:
                row.append(value)
                value = ""
                if mark == ")":
                    depth = 0
                    keys = names if len(names) == len(row) else [f"column {i + 1}" for i in range(len(row))]
                    yield table, dict(zip(keys, row))
            elif depth and not mark:
                value += _unescape(text) if text else other.strip()


def _place(table, row):
    first = next(iter(row.values()), "?")
    label = row.get("option_name") or row.get("post_type") or row.get("meta_key") or ""
    title = row.get("post_title", "")
    return f"{table} row {clean(first, 40)}" + (f" ({clean(label, 60)}" + (f', "{clean(title, 60)}"' if title else "") + ")"
                                                if label else "")


def scan_dump(lines):
    # One database can hold several sites, each with its own table prefix.
    links, facts = [], {"options": {}, "titles": {}, "admins": set(), "logins": {}, "rows": 0}
    for table, row in dump_rows(lines):
        facts["rows"] += 1
        name = row.get("option_name")
        if table.endswith("options") and name in ("siteurl", "home", "blogname", "show_on_front", "page_on_front", "cron"):
            facts["options"].setdefault(table[:-7], {})[name] = row.get("option_value", "")
        if table.endswith("posts") and "ID" in row:
            facts["titles"][table[:-5], row["ID"]] = row.get("post_title", "")
        if table.endswith("users") and "user_login" in row:
            facts["logins"][table[:-5], row.get("ID")] = row["user_login"]
        if row.get("meta_key", "").endswith("capabilities") and '"administrator"' in row.get("meta_value", ""):
            facts["admins"].add((table[:-8] if table.endswith("usermeta") else "", row.get("user_id")))
        for column, value in row.items():
            if "//" not in value.replace("\\/", "/") or column == "guid":
                continue
            # Page builders store HTML as JSON, some plugins store it with entities.
            text = value.replace("\\/", "/").replace('\\"', '"')
            text = re.sub(r"\\u00(3c|3e|22|26|27)", lambda m: chr(int(m.group(1), 16)), text, flags=re.I)
            if "&lt;a" in text.lower():
                text = html.unescape(text)
            if "<" not in text:
                continue
            for link in scan_html(text)[0]:
                link["where"] = _place(table, row)
                link["waiting_comment"] = row.get("comment_approved", "1") != "1"
                links.append(link)
    return links, facts


# ---------- report ----------

def _open(path):
    opener = gzip.open if path.suffix == ".gz" else open
    return opener(path, "rt", encoding="utf-8", errors="replace")


def _is_dump(path):
    with _open(path) as f:
        start = f.read(20000)
    if "\0" in start or start.startswith("PK\x03\x04"):
        raise ValueError(f"{path} is not a readable page or dump. Unpack it first; .gz works as it is, "
                         "and dumps must be saved as UTF-8")
    if path.name.lower().endswith((".sql", ".sql.gz")):
        return True
    return bool(re.search(r"^(CREATE TABLE|INSERT INTO|-- (MySQL|MariaDB|phpMyAdmin))", start, re.M))


def _domain(value):
    value = value.strip().lower()
    host = host_of(value if "//" in value else "http://" + value)
    return host[4:] if host.startswith("www.") else host


def _belongs(host, domains):
    return any(host == d or host.endswith("." + d) for d in domains)


def _describe(link):
    bits = [link["url"]]
    if link["kind"] != "link":
        bits.append(f"[{link['kind']}]")
    if link["text"]:
        bits.append(f'text "{clean(link["text"], 60)}"')
    if link["hidden"]:
        bits.append("hidden by " + ", ".join(link["hidden"]))
    return " | ".join(bits + [link["where"]])


def _dump_facts(report, facts):
    several = len(facts["options"]) > 1
    for prefix, options in facts["options"].items():
        front = options.get("page_on_front", "0")
        items = [f"{label}: {options[key]}" for key, label in
                 (("blogname", "Site title"), ("home", "Address"), ("siteurl", "WordPress address")) if key in options]
        if options.get("show_on_front") == "page":
            items.append(f"Home page: page {front}, \"{facts['titles'].get((prefix, front), 'not found in this dump')}\"")
        elif "show_on_front" in options:
            items.append("Home page: latest posts")
        report.add(INFO, "settings", "Read these settings and check that they are yours" +
                   (f" (tables {prefix}...)" if several else ""), items=items,
                   detail="A replaced home page often shows up here: another title, or another page number.")
    if facts["admins"]:
        report.add(INFO, "administrators", f"{len(facts['admins'])} administrator account(s)",
                   "Ask who each one is. An account nobody knows needs attention.",
                   items=sorted(facts["logins"].get(i, f"user {i[1]}") + (f" (tables {i[0]}...)" if several else "")
                                for i in facts["admins"]))
    hooks = {h for options in facts["options"].values()
             for h in re.findall(r's:\d+:"([^"]+)";a:\d+:\{s:32:"[0-9a-f]{32}"', options.get("cron", ""))}
    foreign = sorted(h for h in hooks if not h.startswith(("wp_", "recovery_mode_", "delete_expired_transients")))
    if foreign:
        report.add(INFO, "tasks", "Scheduled tasks that do not come from WordPress itself",
                   "Plugins add tasks too. A task nobody can explain can bring removed links back.", items=foreign)


def check(paths, own=(), allow=()):
    report = Report("Links to other sites", ", ".join(str(p) for p in paths))
    own = {_domain(o) for o in own} - {""}
    links, guessed, dumps = [], set(), []
    for path in map(Path, paths):
        if _is_dump(path):
            with _open(path) as f:
                found, facts = scan_dump(f)
            dumps.append(facts)
            guessed |= {_domain(o.get(k, "")) for o in facts["options"].values() for k in ("home", "siteurl")}
            if not facts["rows"]:
                report.add(LOOK, "empty_dump", f"No table rows found in {path.name}",
                           "Export the database again with its data, in SQL format.")
        else:
            with _open(path) as f:
                found, canonical = scan_html(f.read())
            for link in found:
                link["where"], link["waiting_comment"] = path.name, False
            guessed.add(_domain(canonical or ""))
        links += found
    guessed -= {""}
    foreign = sorted(g for g in guessed if own and not _belongs(g, own))
    if foreign:
        report.add(LOOK, "own_address_foreign", "The site names another domain as its own: " + ", ".join(foreign),
                   "It stands in the canonical tag of the page, or in home or siteurl of the database. Fine for a test copy or "
                   "a second domain. If you do not know it, someone changed it.")
    if not own:
        own = guessed
        report.add(LOOK if len(own) != 1 else INFO, "own_domain",
                   "Own domain read from the file: " + ", ".join(sorted(own)) if own
                   else "Your own domain is unknown, so every link counts as outside",
                   "If that is not your domain, someone changed it, and links to it are missing below." if own else "",
                   "Run again with --own yourdomain.example to be exact.")
    allowed = {_domain(a) for a in allow} - {""}
    outside = [x for x in links if not _belongs(x["host"], own | allowed)]
    waiting = [x for x in outside if x["waiting_comment"]]
    outside = [x for x in outside if not x["waiting_comment"]]

    def common(link):
        host = link["host"]
        return (host[4:] if host.startswith("www.") else host) in WIDELY_USED

    hidden = [x for x in outside if x["hidden"]]
    strange = [x for x in hidden if not common(x)]
    if strange:
        report.add(PROBLEM, "hidden_links", f"{len(strange)} outside link(s) that visitors cannot see",
                   "Search engines can still read them. This is how link spam is usually placed. Closed menus, pop-ups and "
                   "animations hide links too, so look at the names first.",
                   "If they are spam, do not only delete them. Something put them there: check administrators, scheduled tasks, "
                   "plugins and theme files, or they can come back.", [_describe(x) for x in strange])
    if len(hidden) > len(strange):
        report.add(INFO, "hidden_common", "Hidden links to widely used services",
                   "Often a closed menu or a share button.", items=[_describe(x) for x in hidden if common(x)])
    groups = {}
    for link in outside:
        if not link["hidden"]:
            groups.setdefault(link["host"], []).append(link)
    unknown = {h: v for h, v in groups.items() if not common(v[0])}
    if unknown:
        report.add(LOOK, "outside_links", f"Visible links or code from {len(unknown)} other domain(s)",
                   "Most sites have some. Look for names you do not recognise: a spam link stays a spam link "
                   "after its hiding style is gone.",
                   items=[_describe(v[0]) + (f" | and {len(v) - 1} more" if len(v) > 1 else "")
                          for _, v in sorted(unknown.items())])
    known = sorted(set(groups) - set(unknown))
    if known:
        report.add(INFO, "common_links", "Links or code from widely used services", items=known)
    if waiting:
        report.add(INFO, "waiting_comments", f"{len(waiting)} outside link(s) in comments that are not published")
    if not outside:
        report.add(OK, "no_outside_links", "No links to other sites found")
    for facts in dumps:
        _dump_facts(report, facts)
    report.skip("Links that only appear for search engines, or that a script or a theme file adds later.")
    if len(dumps) < len(list(paths)):
        report.skip("Hiding rules in separate CSS files. Every outside link is listed for that reason.")
        report.skip("Pages you did not save. Also check some posts, the search page (/?s=word), the feed and a "
                    "page that does not exist.")
    if dumps:
        report.skip("Theme and plugin files, and text stored encoded (base64 or compressed).")
    return report
