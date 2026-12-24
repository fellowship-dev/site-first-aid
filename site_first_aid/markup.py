"""HTML parsing and host names, shared by the outside and the links check."""
from html.parser import HTMLParser


class Parser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)

    def parse_html_declaration(self, i):
        # Broken "<![...>" stops some Python versions. Browsers read it as a comment.
        if self.rawdata.startswith("<![", i):
            return self.parse_bogus_comment(i)
        return super().parse_html_declaration(i)


def ascii_host(host):
    """The form used on the network, so that müller.example and xn--mller-kva.example are equal."""
    try:
        return host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return host
