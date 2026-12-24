"""Read a WordPress folder and say what is wrong. Nothing is written, run or loaded."""
import datetime as dt
import hashlib
import json
import os
import re
import stat
import urllib.request
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from . import __version__, tls
from .report import INFO, LOOK, OK, PROBLEM, Report, clean
from .symptoms import FATAL, explain

UTC = dt.timezone.utc
API = "https://api.wordpress.org/core/checksums/1.0/"
PHP_NAME = re.compile(r"\.(php\d*|phtml|phar|pht)$", re.I)
CODE_NAME = re.compile(r"(\.(php\d*|phtml|phar|pht|js|ini)|\.htaccess)$", re.I)
LOG_TAIL = 8_000_000
MANY = 20           # this many wrong core files points to an update, not to one edited file


def read(path, limit=2_000_000):
    try:
        with open(path, "rb") as f:
            return f.read(limit).decode("utf-8", "replace")
    except OSError:
        return ""


def version(text):
    numbers = [int(n) for n in re.findall(r"\d+", str(text or ""))[:3]]
    return tuple(numbers + [0] * (3 - len(numbers))) if numbers else None


def too_old(php, needs):
    """Compare only as far as the version was given: "8.1" may well be 8.1.27."""
    given = [int(n) for n in php.split(".")]
    return bool(version(needs)) and tuple(given) < version(needs)[:len(given)]


def without_comments(php):
    """Drop PHP comments but leave strings alone, so that commented-out settings do not count."""
    return re.sub(r"('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")|/\*.*?\*/|(?://|#)(?:(?!\?>)[^\n])*",
                  lambda m: m.group(1) or "", php, flags=re.S)


def files_under(folder, unread=None):
    """Every regular file: (path, relative path, stat). Links are not followed.

    Folders that cannot be opened are added to the list "unread".
    """
    def failed(error):
        if unread is not None:
            unread.append(str(error.filename))

    for base, dirs, names in os.walk(folder, onerror=failed):
        dirs.sort()
        for name in sorted(names):
            path = Path(base, name)
            try:
                info = path.lstat()
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                yield path, path.relative_to(folder).as_posix(), info


# ---------- error logs ----------

# PHP and Apache put the time in brackets, nginx does not, and some logs have none.
_ENTRY = re.compile(r"^(?:\[(?P<when>[^\]]+)\]|(?P<nginx>\d{4}/\d\d/\d\d \d\d:\d\d:\d\d)|(?=(?:PHP )?(?:" + "|".join(FATAL) + "):))",
                    re.M)
SERVER_TIME = dt.timezone(dt.timedelta(0), "server time")      # Apache and nginx do not name their zone
_KIND = re.compile(r"(?:PHP )?(" + "|".join(FATAL) + r"):\s+(.*)", re.S)
_PLACE = re.compile(r" in (\S.*?\.php\S*?)(?::| on line )(\d+)")
_OWNER = re.compile(r"wp-content[/\\](plugins|themes|mu-plugins)[/\\]([^/\\\s:'\"()]+)")


def _parse(text, form, zone):
    try:
        return dt.datetime.strptime(text, form).replace(tzinfo=zone)
    except ValueError:
        return None


def _when(text):
    m = re.match(r"(\d\d-\w{3}-\d{4} \d\d:\d\d:\d\d)(?: (\S+))?", text)
    if m:
        try:
            zone = UTC if m.group(2) in (None, "UTC") else ZoneInfo(m.group(2))
        except Exception:       # unknown zone name, or no zone data on this computer
            zone = UTC
        return _parse(m.group(1), "%d-%b-%Y %H:%M:%S", zone)
    m = re.match(r"\w{3} (\w{3} \d\d \d\d:\d\d:\d\d)(?:\.\d+)? (\d{4})", text)
    if m:
        return _parse(" ".join(m.groups()), "%b %d %H:%M:%S %Y", SERVER_TIME)
    return _parse(text, "%Y/%m/%d %H:%M:%S", SERVER_TIME)


def _short(text):
    """Leave out the server's folders in front of the WordPress ones."""
    return re.sub(r"(?:[A-Za-z]:)?[/\\][^\s:'\"()]*?(?=wp-(?:content|includes|admin)[/\\])", "", text)


def fatal_errors(text):
    starts, when = [m.start() for m in _ENTRY.finditer(text)] or [0], None
    for start, end in zip(starts, starts[1:] + [len(text)]):
        entry = text[start:end]
        head = _ENTRY.match(entry)
        when = head and _when(head.group("when") or head.group("nginx") or "") or when
        m = _KIND.search(entry)
        if not m:
            continue
        # Only the message is kept. A stack trace can contain passwords.
        message, _, trace = m.group(2).partition("Stack trace:")
        place = None
        for place in _PLACE.finditer(message):
            pass
        where = place.group(1) if place else ""
        owner, sure = _OWNER.search(where) or _OWNER.search(message), True
        if not owner:
            owner, sure = _OWNER.search(trace), False
        yield {"when": when,
               "message": clean(_short(message[:place.start()] if place else message), 500),
               "file": _short(where), "line": place.group(2) if place else "",
               "kind": owner.group(1) if owner else "", "name": owner.group(2) if owner else "", "sure": sure}


def find_logs(root, config, extra):
    names = ["wp-content/debug.log", "error_log", "wp-admin/error_log", "wp-content/error_log", "php_errorlog",
             "php_error.log", "error.log"]
    paths = [root / n for n in names] + [Path(p) for p in extra]
    m = re.search(r"define\(\s*['\"]WP_DEBUG_LOG['\"]\s*,\s*['\"]([^'\"]+)", config)
    if m:
        paths.append(Path(m.group(1)))
    return list(dict.fromkeys(p for p in paths if p.is_file()))


def tail(path):
    with open(path, "rb") as f:
        size = f.seek(0, os.SEEK_END)
        f.seek(max(0, size - LOG_TAIL))
        return f.read().decode("utf-8", "replace")


# ---------- plugins and themes ----------

def header(text, name):
    m = re.search(r"^[ \t/*#@]*" + re.escape(name) + r":(.*)$", text, re.M | re.I)
    return clean(re.sub(r"\s*(\*/|\?>).*", "", m.group(1)), 100) if m else ""


def _needs_php(folder, text):
    needs = header(text, "Requires PHP") or header(read(folder / "readme.txt", 8192), "Requires PHP")
    # Composer adds its own, often stricter, check that stops the whole site.
    m = re.search(r"PHP_VERSION_ID >= (\d+)", read(folder / "vendor/composer/platform_check.php", 8192))
    if m:
        number = int(m.group(1))
        composer = f"{number // 10000}.{number // 100 % 100}.{number % 100}"
        if not version(needs) or version(composer) > version(needs):
            needs = composer
    return needs


def extensions(root):
    """{(kind, folder or file name): details} for every installed plugin and theme."""
    found = {}
    for kind, main_name in (("plugins", "Plugin Name"), ("mu-plugins", "Plugin Name"), ("themes", "Theme Name")):
        base = root / "wp-content" / kind
        for entry in sorted(base.iterdir()) if base.is_dir() else ():
            if entry.is_dir():
                sources = [entry / "style.css"] if kind == "themes" else sorted(entry.glob("*.php"))
            elif entry.suffix == ".php" and kind != "themes":
                sources = [entry]
            else:
                continue
            for source in sources:
                text = read(source, 8192)
                if header(text, main_name):
                    folder = entry if entry.is_dir() else Path(os.devnull)
                    found[kind, entry.name] = {"title": header(text, main_name), "version": header(text, "Version"),
                                               "php": _needs_php(folder, text)}
                    break
    return found


# ---------- checks ----------

def check_error(report, root, config, logs, installed, php, now):
    paths = find_logs(root, config, logs)
    errors = []
    for path in paths:
        changed = dt.datetime.fromtimestamp(path.stat().st_mtime, UTC)
        for n, error in enumerate(fatal_errors(tail(path))):
            errors.append((error["when"] or changed, n, path, error))
    if not paths:
        report.add(LOOK, "no_log", "No error log found in the usual places",
                   next_step="Look for the PHP error log in the hosting panel and pass it with --log. Without one, set "
                   "WP_DEBUG and WP_DEBUG_LOG to true and WP_DEBUG_DISPLAY to false in wp-config.php, open the "
                   "broken page once, and set them back.")
        return None
    if not errors:
        report.add(OK, "no_fatal", "No fatal error in " + ", ".join(p.name for p in paths))
        return None
    when, _, path, last = max(errors, key=lambda e: e[:2])
    same = sum(e[3]["message"] == last["message"] for e in errors)
    noun = {"plugins": "plugin", "themes": "theme", "mu-plugins": "must-use plugin"}.get(last["kind"], "")
    known = installed.get((last["kind"], last["name"]))
    memory = "Allowed memory size" in last["message"]
    age = (now - when).total_seconds() / 86400
    if noun:
        label = f'{noun} "{known["title"]}"' + (f" {known['version']}" if known["version"] else "") if known \
            else f'{noun} "{last["name"]}"'
        title = f"The last fatal error comes from the {label}"
        if memory or not last["sure"]:
            title = f"The last fatal error happened while the {label} was running"
    else:
        title = "The last fatal error does not name a plugin or theme"
    detail = [explain(last["message"])]
    needs = version(known["php"]) if known else None
    mismatch = needs and php and too_old(php, known["php"])
    if mismatch:
        detail.append(f"It needs PHP {known['php']} or newer and the site runs {php}.")
    if memory:
        detail.append("The one running when memory ends is not always the one that used it.")
    detail.append(f"Logged {when:%Y-%m-%d %H:%M} {when.tzname() or ''} in {path.name}, {same} time(s).")
    if age > 7:
        detail.append(f"That is {int(age)} days ago, so it may not be today's fault.")
    if noun and not (root / "wp-content" / last["kind"] / last["name"]).exists():
        detail.append("Its folder is not there any more.")
    if mismatch:
        step = f"Choose PHP {known['php']} or newer in the hosting panel, or go back to an older version of the {noun}."
    elif memory:
        step = "Raise the memory limit (see below), then look for what uses so much."
    elif noun == "theme":
        step = "Repair the file or put back a clean copy of the same version. Do not just rename the theme folder: " \
               "without a second theme that leaves a blank page."
    elif noun:
        step = f"Make a backup. Renaming wp-content/{last['kind']}/{last['name']} switches it off and shows whether " \
               "the site comes back. Then update it or put back a clean copy."
    else:
        step = "Compare the core files (see below), and look at the file named here."
    place = f"{last['file']}, line {last['line']}" if last["file"] else ""
    report.add(PROBLEM if age <= 7 else LOOK, "fatal_error", title, " ".join(d for d in detail if d), step,
               [x for x in (last["message"], place) if x])
    others = {}
    for at, _, _, e in errors:
        if e["message"] != last["message"]:
            others[e["message"]] = f"{at:%Y-%m-%d} {e['message']}" + (f" ({e['file']})" if e["file"] else "")
    if others:
        report.add(INFO, "other_errors", f"{len(others)} other fatal error(s) in the log",
                   "Another fault can appear once the first is fixed.", items=list(others.values())[::-1])
    return last


def check_php(report, installed, core, php):
    if not php:
        report.skip("PHP version needs. Pass --php with the version shown in the hosting panel.")
        return
    wrong = [f"{i['title']} {i['version']} ({kind}/{name}) needs PHP {i['php']}"
             for (kind, name), i in installed.items() if too_old(php, i["php"])]
    if too_old(php, core["php"]):
        wrong.insert(0, f"WordPress {core['version']} itself needs PHP {core['php']}")
    if wrong:
        report.add(LOOK, "php_version", f"PHP {php} is too old for {len(wrong)} installed part(s)",
                   "A part that is switched off does no harm. The folder does not show which ones are active.",
                   "Choose a newer PHP version in the hosting panel, after a backup.", wrong)
    else:
        report.add(OK, "php_version", f"PHP {php} is new enough for everything that states a need",
                   "Old code can still fail on a new PHP version. That shows in the error log.")


def check_maintenance(report, root, now):
    path = root / ".maintenance"
    if not path.is_file():
        report.add(OK, "maintenance", "No maintenance file left behind")
        return False
    m = re.search(r"\$upgrading\s*=\s*(\d+)\s*;", read(path, 4096))
    step = "Check that no update is running, make a backup, then delete .maintenance and run the update again."
    if not m:
        report.add(PROBLEM, "maintenance", "The site is locked in maintenance mode",
                   "The .maintenance file has no fixed time, so WordPress never lets it run out.", step)
        return True
    minutes = (now.timestamp() - int(m.group(1))) / 60
    if minutes < -10:
        report.add(PROBLEM, "maintenance", "The site is locked in maintenance mode",
                   "The time in the .maintenance file lies in the future.", step)
    elif minutes < 10:
        report.add(PROBLEM, "maintenance", "The site is in maintenance mode right now",
                   "An update is running or has just stopped. WordPress ignores the file after 10 minutes.",
                   "Wait 10 minutes and look again. " + step)
    else:
        report.add(LOOK, "maintenance", "An old maintenance file shows that an update was interrupted",
                   f"It is {_age(minutes)} old. WordPress ignores it after 10 minutes, so if visitors still see the "
                   "maintenance text, a cache is showing an old page.", step)
    return True


def _age(minutes):
    return f"{int(minutes)} minutes" if minutes < 120 else f"{int(minutes / 60)} hours" if minutes < 2880 \
        else f"{int(minutes / 1440)} days"


def check_memory(report, root, config, last, now):
    found = [f"wp-config.php: {name} {value}" for name, value in
             re.findall(r"define\(\s*['\"](WP_(?:MAX_)?MEMORY_LIMIT)['\"]\s*,\s*['\"]?(\w+)", config)]
    for name in (".user.ini", "php.ini", ".htaccess"):
        for value in re.findall(r"^\s*(?:php_value\s+)?memory_limit\s*=?\s*(\S+)", read(root / name), re.M):
            found.append(f"{name}: memory_limit {value}")
    m = re.search(r"Allowed memory size of (\d+)", last["message"]) if last else None
    if m:
        size = int(m.group(1)) // 1048576
        old = last["when"] and (now - last["when"]).days > 7
        report.add(LOOK if old else PROBLEM, "memory", f"PHP ran out of memory at {size} MB",
                   "Limits set in this folder:" if found else "No limit is set in this folder.",
                   "Set WP_MEMORY_LIMIT to 256M in wp-config.php. If that changes nothing, the host blocks it: set "
                   "memory_limit in the hosting panel or in .user.ini." if size < 256 else
                   "This is already a high limit, so more memory is unlikely to be the answer. Look for the plugin, "
                   "import or endless loop that uses it.", found)
    else:
        report.add(INFO, "memory", "Memory limits set in this folder" if found else
                   "No memory limit is set in this folder, so the host's own value applies", items=found)


def official_checksums(wp_version, locale):
    """Only the version number and the language are sent."""
    for language in dict.fromkeys((locale, "en_US")):
        request = urllib.request.Request(f"{API}?{urlencode({'version': wp_version, 'locale': language})}",
                                         headers={"User-Agent": f"site-first-aid/{__version__}"})
        with urllib.request.urlopen(request, timeout=20, context=tls.trusting()) as answer:
            sums = json.load(answer).get("checksums")
        if sums:
            return sums, language == locale
    return None, True


def md5(path):
    digest = hashlib.md5(usedforsecurity=False)       # the list from WordPress is MD5
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def check_core(report, root, core, interrupted, offline, checksums):
    leftovers = [f"wp-content/{d}/{p.name}" for d in ("upgrade", "upgrade-temp-backup/plugins",
                 "upgrade-temp-backup/themes") if (root / "wp-content" / d).is_dir()
                 for p in sorted((root / "wp-content" / d).iterdir()) if p.is_dir() and p.name not in ("plugins", "themes")]
    if leftovers:
        interrupted = True
        report.add(LOOK, "update_leftovers", "Folders left over from an update",
                   "WordPress removes them when an update ends well.", items=leftovers)
    if not core["version"]:
        report.add(PROBLEM, "no_version", "wp-includes/version.php is missing or damaged",
                   "WordPress cannot start without it.", "Put back wp-admin and wp-includes from the official package.")
        return
    exact = True
    if checksums:
        try:
            data = json.loads(read(checksums, 20_000_000))
        except ValueError:
            raise ValueError(f"{checksums} is not a JSON file") from None
        sums = data.get("checksums", data) if isinstance(data, dict) else None
    elif offline:
        report.skip("Core files against the official list (--offline).")
        return
    else:
        try:
            sums, exact = official_checksums(core["version"], core["locale"])
        except (OSError, ValueError) as e:
            report.skip(f"Core files against the official list: api.wordpress.org did not answer ({e}).")
            return
    if not isinstance(sums, dict) or not sums:
        report.add(LOOK, "unknown_version", f"There is no official file list for WordPress {core['version']}",
                   "The version number may have been changed, or it is a test version.")
        return
    changed, missing = [], []
    texts = ("readme.html", "license.txt", "wp-config-sample.php", "wp-includes/version.php")
    for name, expected in sorted(sums.items()):
        # Themes and plugins in the package are updated on their own.
        if name.startswith("wp-content/") or (not exact and name in texts):
            continue
        path = root / name
        if not path.is_file():
            missing.append(name)
            continue
        try:
            if md5(path) not in (expected if isinstance(expected, list) else [expected]):
                changed.append(name)
        except OSError:
            report.skip(f"{name}: not readable.")
    # These text files do not run. Owners and hosts delete them on purpose.
    missing = [n for n in missing if n not in ("readme.html", "license.txt", "wp-config-sample.php")]
    extra = [f"{d}/{rel}" for d in ("wp-admin", "wp-includes") if (root / d).is_dir()
             for _, rel, _ in files_under(root / d)
             if f"{d}/{rel}" not in sums and rel.rsplit("/", 1)[-1] not in ("error_log", ".DS_Store", "Thumbs.db")]
    items = [f"changed: {n}" for n in changed] + [f"missing: {n}" for n in missing] + [f"not official: {n}" for n in extra]
    counts = f"version.php says {core['version']}. Core files that differ from it: {len(changed)}. " \
             f"Missing: {len(missing)}. Not part of it: {len(extra)}."
    replace = f"Make a backup, then replace wp-admin, wp-includes and the root files with the official package of " \
              f"{core['version']}. Keep wp-config.php and wp-content."
    # Small updates change only about ten files. The "About" page is one of them in every version.
    other_version = "wp-admin/about.php" in changed and len(changed) >= 3
    if len(changed) + len(missing) >= MANY or other_version or (interrupted and changed + missing):
        report.add(PROBLEM, "half_update", "The WordPress files are a mix of versions", counts +
                   " This is what a half-finished update looks like. "
                   "It can also hide a break-in: read the changed files if there are only a few, and every file marked "
                   "\"not official\".", "Keep a copy for review. " + replace, items)
    elif missing and not changed and not extra:
        report.add(PROBLEM, "core_files", f"{len(missing)} core file(s) are missing", counts +
                   " An upload or update may have stopped halfway. Some owners delete xmlrpc.php or "
                   "wp-admin/install.php on purpose.", replace, items)
    elif items:
        report.add(PROBLEM, "core_files", f"{len(items)} core file(s) are not as WordPress published them", counts +
                   " Nobody should edit these files, so treat this as a possible break-in.",
                   "Keep a copy for review. " + replace, items)
    else:
        report.add(OK, "core_files", f"All core files match WordPress {core['version']}")
    known = set(sums) | {"wp-config.php"}
    root_php = [p.name for p in sorted(root.iterdir()) if p.is_file() and PHP_NAME.search(p.name) and p.name not in known]
    if root_php:
        report.add(LOOK, "root_files", "PHP files in the main folder that are not part of WordPress",
                   "They may belong to the host or to an old tool. Open them before removing anything.", items=root_php)


def check_front_page(report, root):
    found = [n for n in ("index.html", "index.htm", "default.html", "default.htm", "home.html") if (root / n).is_file()]
    if found and (root / "index.php").is_file():
        report.add(LOOK, "static_front_page", "A plain HTML page lies next to WordPress's index.php",
                   "Many servers show it instead of WordPress. It can be a host's \"coming soon\" page, or a page left by "
                   "an intruder.", "Open it in a text editor. If it is not yours, keep a copy and move it away.", found)


def does_nothing(php):
    return not re.sub(r"<\?(php)?|\?>|\s", "", without_comments(php))


def has_php(path):
    """Look at the start and the end, where code is usually added to a picture."""
    with open(path, "rb") as f:
        start = f.read(65536)
        f.seek(max(0, f.seek(0, os.SEEK_END) - 65536))
        return b"<?php" in (start + b"\n" + f.read()).lower()


def check_uploads(report, root):
    base = root / "wp-content/uploads"
    if not base.is_dir():
        return
    found, unread = [], []
    for path, rel, info in files_under(base, unread):
        name = "wp-content/uploads/" + rel
        if not os.access(path, os.R_OK):
            unread.append(name)
            if PHP_NAME.search(rel):
                found.append(f"{name} ({info.st_size} bytes, not readable)")
        elif PHP_NAME.search(rel):
            if info.st_size > 4096 or not does_nothing(read(path)):
                found.append(f"{name} ({info.st_size} bytes)")
        elif re.search(r"\.(jpe?g|png|gif|ico|webp|svg|txt)$", rel, re.I) and has_php(path):
            found.append(f"{name} (PHP code inside a file that is not PHP)")
        elif rel.endswith(".htaccess") and re.search(r"(AddHandler|AddType|SetHandler)[^\n]*php", read(path), re.I):
            found.append(f"{name} (makes the server run other files as PHP)")
    if found:
        report.add(PROBLEM, "php_in_uploads", f"{len(found)} file(s) with PHP code in the uploads folder",
                   "This folder is for pictures and documents. A few plugins keep harmless PHP here, but it is also the "
                   "usual place for a back door.", "Do not open them in a browser. Copy them for review, then find out "
                   "who made them.", found)
    elif not unread:
        report.add(OK, "php_in_uploads", "No PHP code found in the uploads folder")
    if unread:
        report.skip(f"{len(unread)} file(s) or folder(s) in uploads that this user may not read, such as {unread[0]}.")
    rules = without_hash(read(base / ".htaccess"))
    if not re.search(r"engine\s+off", rules, re.I) and not (
            "php" in rules and re.search(r"denied|deny from all|\[[^\]]*F", rules, re.I)):
        report.add(INFO, "uploads_not_blocked", "No rule here stops PHP from running in uploads",
                   "The host may block it elsewhere. On nginx servers it has to be set there.")


def without_hash(text):
    return re.sub(r"^\s*#.*$", "", text, flags=re.M)


def changed_files(entries, now, days):
    """Split into (recent by date, date set back by hand, looks like a copy).

    entries: (name, modified, status changed). Copying an old date onto a file hides it from
    "recently changed" lists, but the system still records when that was done.
    """
    limit, day = now - days * 86400, 86400
    recent = [e for e in entries if e[1] >= limit]
    set_back = [e for e in entries if e[1] < limit <= e[2] and e[2] - e[1] > day]
    copied = len(set_back) > max(20, len(entries) * 0.1) or (len(entries) <= 20 and len(set_back) * 2 > len(entries))
    return recent, [] if copied else set_back, copied


def check_recent(report, root, now, days):
    entries = [(rel, i.st_mtime, i.st_ctime) for _, rel, i in files_under(root) if CODE_NAME.search(rel)]
    recent, set_back, copied = changed_files(entries, now.timestamp(), days)

    def lines(group, column):
        return [f"{dt.datetime.fromtimestamp(e[column], UTC):%Y-%m-%d %H:%M} UTC {e[0]}"
                for e in sorted(group, key=lambda e: -e[column])]

    if set_back and os.name != "nt":
        report.add(LOOK, "dates_set_back", f"{len(set_back)} code file(s) carry an old date but were touched recently",
                   "Someone may have copied an old date onto them. Restoring a backup, changing permissions or moving "
                   "files does the same.", "Open these first.", lines(set_back, 2))
    report.add(INFO, "recent_files", f"{len(recent)} code file(s) with a date in the last {days:g} day(s)",
               "A hint only: updates change files too, and dates can be faked.", items=lines(recent, 1))
    if copied:
        report.skip("Faked file dates: this folder looks freshly copied or restored. Run the check on the server itself "
                    "for that.")


def check_silent_code(report, root):
    """Code that runs on every page and never appears in the normal plugin list."""
    items = [f"wp-content/mu-plugins/{p.name}" for p in sorted((root / "wp-content/mu-plugins").glob("*.php"))]
    items += [f"wp-content/{n}" for n in ("db.php", "object-cache.php", "advanced-cache.php", "sunrise.php")
              if (root / "wp-content" / n).is_file()]
    for name in (".user.ini", "php.ini", ".htaccess"):
        m = re.search(r"auto_(?:prepend|append)_file\s*=?\s*(\S+)", without_hash(read(root / name)))
        if m and m.group(1).strip("'\"").lower() not in ("", "none"):
            items.append(f"{name} loads {m.group(1)} on every page")
    if items:
        report.add(LOOK, "silent_code", "Code that runs on every page without being in the normal plugin list",
                   "Hosts, caches and security plugins use this. So do intruders.", "Check that you know each one.", items)


def check_clean_copies(report, root, copies):
    for copy in map(Path, copies):
        name = copy.resolve().name
        target = next((root / "wp-content" / k / name for k in ("themes", "plugins")
                       if (root / "wp-content" / k / name).is_dir()), None)
        if not copy.is_dir() or not target:
            raise ValueError(f"--clean-copy {copy}: no theme or plugin folder called {name} in this site")
        ours, clean_files = ({rel: path for path, rel, _ in files_under(f)} for f in (target, copy))
        items = [f"added: {n}" for n in sorted(set(ours) - set(clean_files))]
        items += [f"missing: {n}" for n in sorted(set(clean_files) - set(ours))]
        items += [f"changed: {n}" for n in sorted(set(ours) & set(clean_files)) if md5(ours[n]) != md5(clean_files[n])]
        rel = target.relative_to(root).as_posix()
        if items:
            report.add(LOOK, "clean_copy", f"{rel} differs from the clean copy in {len(items)} file(s)",
                       "This can be the owner's own work or foreign code.",
                       "Read each difference before replacing anything, or the owner's edits are lost.", items)
        else:
            report.add(OK, "clean_copy", f"{rel} is identical to the clean copy")


def check(folder, php=None, days=7, logs=(), offline=False, checksums=None, clean_copies=(), now=None):
    root = Path(folder)
    if not root.is_dir():
        raise ValueError(f"{folder} is not a folder")
    if not any((root / n).exists() for n in ("wp-includes", "wp-content", "wp-admin")):
        raise ValueError(f"{folder} does not look like WordPress (no wp-content, wp-admin or wp-includes)")
    if php:
        m = re.fullmatch(r"(?:php[ -]?)?([4-9]\.\d{1,2}(?:\.\d+)?)", php.strip(), re.I)
        if not m:
            raise ValueError("--php needs a version such as 8.3")
        php = m.group(1)
    for path in list(logs) + ([checksums] if checksums else []):
        if not Path(path).is_file():
            raise ValueError(f"{path} is not a file")
    now = now or dt.datetime.now(UTC)
    report = Report("Inside check", folder)
    about = read(root / "wp-includes/version.php")

    def value(name):
        m = re.search(r"^\s*\$" + name + r"\s*=\s*['\"]([^'\"]+)", about, re.M)
        return m.group(1) if m else ""

    core = {"version": value("wp_version"), "php": value("required_php_version"),
            "locale": value("wp_local_package") or "en_US"}
    config_path = root / "wp-config.php"
    if not config_path.is_file():
        config_path = root.resolve().parent / "wp-config.php"      # WordPress allows this place too
    config = without_comments(read(config_path))
    if not config_path.is_file():
        report.add(LOOK, "no_config", "wp-config.php is not here",
                   "Without it WordPress shows its installation page. A copy made without the file does no harm.",
                   "Look for it on the server and in the backup.")
    installed = extensions(root)

    last = check_error(report, root, config, logs, installed, php, now)
    check_php(report, installed, core, php)
    interrupted = check_maintenance(report, root, now)
    check_memory(report, root, config, last, now)
    check_front_page(report, root)
    check_core(report, root, core, interrupted, offline, checksums)
    check_uploads(report, root)
    check_recent(report, root, now, days)
    check_silent_code(report, root)
    check_clean_copies(report, root, clean_copies)
    if not clean_copies:
        report.skip("Themes and plugins against their official copies. Foreign code is often there. Download the same "
                    "version and pass it with --clean-copy.")
    report.skip("The database: administrators, scheduled tasks, site title, home page. Export it and use the links check.")
    report.skip("Scheduled tasks in the hosting panel.")
    return report
