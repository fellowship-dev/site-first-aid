# site-first-aid

[![Tests](https://github.com/fellowship-dev/site-first-aid/actions/workflows/tests.yml/badge.svg)](https://github.com/fellowship-dev/site-first-aid/actions/workflows/tests.yml)

Your WordPress or PHP site shows an error, or you think it was hacked. This command-line tool checks it for known faults and signs of a break-in. For each finding it says in plain words what is wrong, where, and what to do next. It only reads: it never changes the site.

```text
$ python3 -m site_first_aid inside demo/site --php 7.4 --checksums demo/checksums.json

PROBLEM  The last fatal error comes from the plugin "Demo Bookings" 3.2.0
         The code uses array_is_list(), which exists only from PHP 8.1 on. It
         needs PHP 8.1 or newer and the site runs 7.4. Logged 2026-12-24 19:25
         UTC in debug.log, 1 time(s).
         - Uncaught Error: Call to undefined function array_is_list()
         - wp-content/plugins/demo-bookings/demo-bookings.php, line 27
         Next: Choose PHP 8.1 or newer in the hosting panel, or go back to an
         older version of the plugin.
```

That is one finding from the invented demo site. [Full reports](#full-example-reports) are below.

| Command | Give it | It finds |
|---|---|---|
| `outside` | the public address of a site, any system | error text (also when the server answers "200 OK"), blank pages, certificate problems, forwards that loop, differences between http, https, www and no www, files loaded without encryption |
| `inside` | a WordPress folder, on the server or a copy | the last fatal error and the plugin or theme it points to, PHP version needs, a leftover `.maintenance` file, memory limits, half-finished updates, changed core files, a plain HTML page in front of WordPress, PHP in uploads, recently changed files |
| `links` | saved pages or a WordPress database dump | every link to another site, hidden ones first, and the place it sits in. For a dump also site title, home page, administrators and scheduled tasks |

**Check only sites you own or have permission to check.** See [Safety](#safety).

## Use

You need Python 3.9 or newer, and nothing else. If the web server has no Python or no command line, download a copy of the site and run `inside` on your own computer.

```sh
git clone https://github.com/fellowship-dev/site-first-aid
cd site-first-aid

python3 -m site_first_aid outside https://your-site.example
python3 -m site_first_aid inside /path/to/public_html --php 8.3
python3 -m site_first_aid links home.html contact.html --own your-site.example
python3 -m site_first_aid links database.sql.gz
```

`--php` is the version shown in your hosting panel. The command line of a server often runs another one, so the tool does not guess. Without it, `inside` skips the PHP version check. `python3 -m site_first_aid inside --help` lists the other options.

Add `--json` to any command for the full result as data. Exit code: 0 no problem found, 1 problem found, 2 the check could not run.

### Try it on the demo site

```sh
python3 examples/make_demo.py demo
python3 -m site_first_aid inside demo/site --php 7.4 --checksums demo/checksums.json
```

The demo has stand-in core files, so it brings its own checksum list. For a real site leave `--checksums` out.

## Limits

- **A clean report is not proof of a clean site.** The tool does not see content shown only to search engines, scripts that run in the browser, encoded text, tasks in the hosting panel, or how someone got in. Each report ends with what it did not check.
- **It repairs nothing.** You get a next step, and you decide.
- **`inside` reads WordPress only.** For other PHP sites use `outside`. `links` also reads any saved HTML page.
- **It is new.** The tests use invented sites. The one real WordPress it was checked against is the untouched 7.2 package, where it reported no problem. Windows is untested.
- **WordPress error pages are recognised in English and Spanish.** PHP errors are recognised in English.
- **The plugin named in an error is where PHP stopped.** That is usually the cause, not always.

## Safety

- Use it on sites you own or are asked to look after. A public address is not permission.
- It never changes, deletes, runs or uploads files. `outside` sends only GET requests, for up to four spellings of the address plus their forwards, and opens extra connections to read the certificates.
- `inside` contacts one server, `api.wordpress.org`, and sends the WordPress version and language. `--offline` stops that. `links` contacts nobody.
- Stack traces and database passwords are left out of the report. It does contain file names, error messages, links and administrator names, so read it before you share it.
- Keep database dumps and logs out of public folders, and delete copies you no longer need.
- Make a backup of files and database before you follow a "Next" step.

## Full example reports

All of it comes from the invented demo site above.

<details>
<summary>outside: a page that shows an error and answers 200</summary>

The demo page prints an error and still answers 200. Serve it first with `python3 -m http.server 8765 --bind 127.0.0.1 -d demo/broken`.

```text
$ python3 -m site_first_aid outside http://127.0.0.1:8765/
Outside check: http://127.0.0.1:8765/
Result: 1 problem, 1 thing to look at

PROBLEM  The page shows: "There has been a critical error on this website"
         WordPress stopped on a fatal PHP error and hides the details. The
         server still answers 200, so monitoring tools can miss this.
         Next: Read wp-content/debug.log or error_log. The inside check does
         that.

LOOK AT  1 PHP warning(s) are printed on the page
         Visitors see it, and it shows folder names of the server. The server
         still answers 200.
         - Warning: Undefined variable $room
           (/home/demo/public_html/wp-content/themes/demo-theme/header.php,
           line 14)
         Next: Fix the cause, and switch off display_errors so that errors go
         to a log.

NOTE     The page says it is made with: WordPress 6.7.1
         Useful to know what to update. The number can be hidden or out of
         date.

Not checked
  - The certificate, because the address given is http on its own port or
    number.
  - Differences between http and https, and with and without www, for the same
    reason.
  - Other pages of the site. Try the menu pages and the contact form yourself.
  - What only search engines see, and what scripts add in the browser.
```

</details>

<details>
<summary>inside: a WordPress folder with a fatal error, a changed core file and PHP in uploads</summary>

```text
$ python3 -m site_first_aid inside demo/site --php 7.4 --checksums demo/checksums.json
Inside check: demo/site
Result: 3 problems, 1 thing to look at

PROBLEM  The last fatal error comes from the plugin "Demo Bookings" 3.2.0
         The code uses array_is_list(), which exists only from PHP 8.1 on. It
         needs PHP 8.1 or newer and the site runs 7.4. Logged 2026-12-24 19:25
         UTC in debug.log, 1 time(s).
         - Uncaught Error: Call to undefined function array_is_list()
         - wp-content/plugins/demo-bookings/demo-bookings.php, line 27
         Next: Choose PHP 8.1 or newer in the hosting panel, or go back to an
         older version of the plugin.

PROBLEM  1 core file(s) are not as WordPress published them
         version.php says 6.7.1. Core files that differ from it: 1. Missing:
         0. Not part of it: 0. Nobody should edit these files, so treat this
         as a possible break-in.
         - changed: wp-includes/load.php
         Next: Keep a copy for review. Make a backup, then replace wp-admin,
         wp-includes and the root files with the official package of 6.7.1.
         Keep wp-config.php and wp-content.

PROBLEM  1 file(s) with PHP code in the uploads folder
         This folder is for pictures and documents. A few plugins keep
         harmless PHP here, but it is also the usual place for a back door.
         - wp-content/uploads/2026/11/photo-cache.php (45 bytes)
         Next: Do not open them in a browser. Copy them for review, then find
         out who made them.

LOOK AT  PHP 7.4 is too old for 1 installed part(s)
         A part that is switched off does no harm. The folder does not show
         which ones are active.
         - Demo Bookings 3.2.0 (plugins/demo-bookings) needs PHP 8.1
         Next: Choose a newer PHP version in the hosting panel, after a
         backup.

NOTE     Memory limits set in this folder
         - wp-config.php: WP_MEMORY_LIMIT 64M

NOTE     No rule here stops PHP from running in uploads
         The host may block it elsewhere. On nginx servers it has to be set
         there.

NOTE     1 code file(s) with a date in the last 7 day(s)
         A hint only: updates change files too, and dates can be faked.
         - 2026-12-23 22:25 UTC
           wp-content/plugins/demo-bookings/demo-bookings.php

OK       No maintenance file left behind

Not checked
  - Faked file dates: this folder looks freshly copied or restored. Run the
    check on the server itself for that.
  - Themes and plugins against their official copies. Foreign code is often
    there. Download the same version and pass it with --clean-copy.
  - The database: administrators, scheduled tasks, site title, home page.
    Export it and use the links check.
  - Scheduled tasks in the hosting panel.
```

</details>

<details>
<summary>links: hidden links in a saved page</summary>

```text
$ python3 -m site_first_aid links demo/page.html
Links to other sites: demo/page.html
Result: 1 problem, 1 thing to look at

PROBLEM  2 outside link(s) that visitors cannot see
         Search engines can still read them. This is how link spam is usually
         placed. Closed menus, pop-ups and animations hide links too, so look
         at the names first.
         - https://cheap-pills.example/buy | text "cheap pills" | hidden by
           moved off the page (left:-9999px) | page.html
         - https://casino-spam.example/ | text "casino" | hidden by height:0 |
           page.html
         Next: If they are spam, do not only delete them. Something put them
         there: check administrators, scheduled tasks, plugins and theme
         files, or they can come back.

LOOK AT  Visible links or code from 1 other domain(s)
         Most sites have some. Look for names you do not recognise: a spam
         link stays a spam link after its hiding style is gone.
         - https://loans-spam.example/fast | text "fast loans" | page.html

NOTE     Own domain read from the file: posada.example
         If that is not your domain, someone changed it, and links to it are
         missing below.
         Next: Run again with --own yourdomain.example to be exact.

NOTE     Links or code from widely used services
         - www.instagram.com

Not checked
  - Links that only appear for search engines, or that a script or a theme
    file adds later.
  - Hiding rules in separate CSS files. Every outside link is listed for that
    reason.
  - Pages you did not save. Also check some posts, the search page (/?s=word),
    the feed and a page that does not exist.
```

</details>

<details>
<summary>links: hidden links, a changed title and an unknown administrator in a database dump</summary>

```text
$ python3 -m site_first_aid links demo/dump.sql
Links to other sites: demo/dump.sql
Result: 1 problem, 1 thing to look at

PROBLEM  2 outside link(s) that visitors cannot see
         Search engines can still read them. This is how link spam is usually
         placed. Closed menus, pop-ups and animations hide links too, so look
         at the names first.
         - https://cheap-pills.example/buy | text "pills" | hidden by moved
           off the page (left:-9999px) | wp_posts row 12 (post, "Breakfast")
         - https://cheap-pills.example/buy | text "pills" | hidden by moved
           off the page (left:-9999px) | wp_posts row 13 (revision,
           "Breakfast")
         Next: If they are spam, do not only delete them. Something put them
         there: check administrators, scheduled tasks, plugins and theme
         files, or they can come back.

LOOK AT  Visible links or code from 1 other domain(s)
         Most sites have some. Look for names you do not recognise: a spam
         link stays a spam link after its hiding style is gone.
         - https://casino-spam.example/ | text "casino" | wp_options row 6
           (widget_text)

NOTE     Own domain read from the file: posada.example
         If that is not your domain, someone changed it, and links to it are
         missing below.
         Next: Run again with --own yourdomain.example to be exact.

NOTE     Read these settings and check that they are yours
         A replaced home page often shows up here: another title, or another
         page number.
         - Site title: Changed by a stranger
         - Address: https://posada.example
         - WordPress address: https://posada.example
         - Home page: page 31, "Welcome"

NOTE     2 administrator account(s)
         Ask who each one is. An account nobody knows needs attention.
         - owner
         - support-x

NOTE     Scheduled tasks that do not come from WordPress itself
         Plugins add tasks too. A task nobody can explain can bring removed
         links back.
         - refresh_promo

Not checked
  - Links that only appear for search engines, or that a script or a theme
    file adds later.
  - Theme and plugin files, and text stored encoded (base64 or compressed).
```

</details>

## Why it checks this way

- **All outside links, not only `display:none`.** Links are also hidden with `left:-9999px`, `height:0` or a class. WordPress can remove the hiding style and keep the link, and then it looks like a normal one.
- **File dates are a hint.** An old date can be copied onto a new file. On Linux and macOS the system also records when a file was last touched, and `inside` compares the two. This only works on the server itself, not on a downloaded copy.
- **Core checksums do not cover themes and plugins.** Download the official copy of the same version and pass it with `--clean-copy path/to/theme-name`. Differences can be your own edits, so read them first.
- **An error text counts even with status 200.** WordPress can fail halfway through a page that has already started.

## Tests and contributions

```sh
python3 -m unittest
```

The tests use invented sites and a local server. They need no internet. [CONTRIBUTING.md](CONTRIBUTING.md) says how to report a wrong diagnosis or add an error text, and how to report a security problem privately.

## Who made this

Max F. Findel at [Eon Foundry](https://eonfoundry.dev), which maintains and upgrades existing websites and applications. [MIT licence](LICENSE).
