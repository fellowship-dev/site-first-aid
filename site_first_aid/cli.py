import argparse
import sys

from . import __version__, inside, links, outside
from .report import PROBLEM


def parser():
    top = argparse.ArgumentParser(
        prog="site-first-aid",
        description="Read-only checks for a website that shows an error or may have been hacked.",
        epilog="Exit code: 0 no problem found, 1 problem found, 2 the check could not run.")
    top.add_argument("--version", action="version", version=__version__)
    sub = top.add_subparsers(dest="command", required=True)

    def command(name, text):
        p = sub.add_parser(name, help=text, description=text)
        p.add_argument("--json", action="store_true", help="print the full result as JSON")
        return p

    p = command("outside", "open one public address of a site you own, like a visitor")
    p.add_argument("url")
    p.add_argument("--timeout", type=float, default=15, help="seconds to wait for each answer (default 15)")
    p = command("inside", "read a WordPress folder on the server, or a copy of it")
    p.add_argument("folder")
    p.add_argument("--php", help="PHP version of the website, from the hosting panel, for example 8.3")
    p.add_argument("--days", type=float, default=7, help="how far back to list changed files (default 7)")
    p.add_argument("--log", action="append", default=[], help="an error log stored elsewhere (repeatable)")
    p.add_argument("--offline", action="store_true", help="do not ask api.wordpress.org for the official file list")
    p.add_argument("--checksums", help="use this saved answer from api.wordpress.org instead of asking")
    p.add_argument("--clean-copy", action="append", default=[], metavar="FOLDER",
                   help="official copy of a theme or plugin, same version, to compare with the installed folder "
                        "of the same name (repeatable)")
    p = command("links", "list outside links, hidden ones first, in saved pages or a database dump")
    p.add_argument("files", nargs="+", metavar="file", help="saved .html page, .sql or .sql.gz dump")
    p.add_argument("--own", action="append", default=[], help="your own domain (repeatable)")
    p.add_argument("--allow", action="append", default=[], help="a domain you know and trust (repeatable)")
    return top


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "outside":
            report = outside.check(args.url, args.timeout)
        elif args.command == "inside":
            report = inside.check(args.folder, php=args.php, days=args.days, logs=args.log, offline=args.offline,
                                  checksums=args.checksums, clean_copies=args.clean_copy)
        else:
            report = links.check(args.files, args.own, args.allow)
    except (OSError, ValueError) as e:
        print(f"site-first-aid: {e}", file=sys.stderr)
        return 2
    sys.stdout.write(report.as_json() + "\n" if args.json else report.as_text())
    return 1 if report.count(PROBLEM) else 0
