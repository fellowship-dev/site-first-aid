# Contributing

## Report a wrong diagnosis

Open an issue with:

- the command you ran, and `python3 -m site_first_aid --version`
- the part of the report that is wrong, and what the cause turned out to be
- the shortest log line, HTML or SQL that shows it

Replace domains, names, paths, email addresses and passwords with invented ones before you post. Use domains that end in `.example`. Do not attach a database dump, a full log or a `wp-config.php`, and do not name a hacked site that is not yours.

## Report a security problem

Use "Report a vulnerability" on the Security tab of the repository. Examples: a report that prints a password, or a file that makes the tool run something or write outside its report.

## Change the code

```sh
python3 -m unittest
python3 examples/make_demo.py demo
```

- Python 3.9 and its standard library only. No dependencies.
- The tool stays read-only: no writing, deleting, logging in or running site code. `outside` sends only GET requests.
- Every new check needs a test for the fault, and one for a healthy site that must stay quiet.
- Test data is invented. No text from a real customer site.
- Findings say what is wrong, where, and the next step, in words a site owner understands. When the tool cannot know something, it says so under "Not checked".

Error texts live in `site_first_aid/symptoms.py`. A WordPress error text in another language is a good first change: add it there, with a page in `tests/test_outside.py`.

Contributions are published under the [MIT licence](LICENSE).
