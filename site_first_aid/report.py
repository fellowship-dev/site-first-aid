"""One report shape for every command: plain text for people, JSON for tools."""
import json
import textwrap
import unicodedata

PROBLEM, LOOK, INFO, OK = "problem", "look", "info", "ok"
LABELS = {PROBLEM: "PROBLEM", LOOK: "LOOK AT", INFO: "NOTE", OK: "OK"}
ORDER = [PROBLEM, LOOK, INFO, OK]
MAX_ITEMS = 15


def clean(value, limit=400):
    """Make text from a site or log safe to print: no terminal or direction codes."""
    text = "".join(" " if c in "\r\n\t" else c for c in str(value))
    # Cs: file names that are not valid text. They cannot be printed as they are.
    text = "".join("?" if unicodedata.category(c) == "Cs" else c for c in text if unicodedata.category(c) not in ("Cc", "Cf"))
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


class Report:
    def __init__(self, check, target):
        self.check, self.target = check, clean(target)
        self.findings, self.not_checked = [], []

    def add(self, level, code, title, detail="", next_step="", items=()):
        self.findings.append({
            "level": level, "code": code, "title": clean(title),
            "detail": clean(detail, 900), "next": clean(next_step, 900),
            "items": [clean(i) for i in items],
        })

    def skip(self, text):
        self.not_checked.append(clean(text))

    def count(self, level):
        return sum(f["level"] == level for f in self.findings)

    def codes(self):
        return [f["code"] for f in self.findings]

    def as_json(self):
        return json.dumps({
            "check": self.check, "target": self.target,
            "problems": self.count(PROBLEM), "to_look_at": self.count(LOOK),
            "findings": sorted(self.findings, key=lambda f: ORDER.index(f["level"])),
            "not_checked": self.not_checked,
        }, indent=2, ensure_ascii=False)

    def as_text(self):
        problems, looks = self.count(PROBLEM), self.count(LOOK)
        out = [f"{self.check}: {self.target}",
               f"Result: {problems} problem{'s' * (problems != 1)}, "
               f"{looks} thing{'s' * (looks != 1)} to look at", ""]

        def para(text, first="  ", rest="  "):
            out.extend(textwrap.wrap(text, 78, initial_indent=first, subsequent_indent=rest,
                                     break_long_words=False, break_on_hyphens=False))

        for f in sorted(self.findings, key=lambda f: ORDER.index(f["level"])):
            para(f["title"], f"{LABELS[f['level']]:<8} ", " " * 9)
            if f["detail"]:
                para(f["detail"], " " * 9, " " * 9)
            for item in f["items"][:MAX_ITEMS]:
                para(item, " " * 9 + "- ", " " * 11)
            if len(f["items"]) > MAX_ITEMS:
                out.append(" " * 9 + f"- and {len(f['items']) - MAX_ITEMS} more (see --json)")
            if f["next"]:
                para("Next: " + f["next"], " " * 9, " " * 9)
            out.append("")
        if self.not_checked:
            out.append("Not checked")
            for text in self.not_checked:
                para(text, "  - ", "    ")
        return "\n".join(out).rstrip() + "\n"
