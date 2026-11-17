"""Simplified/Traditional Chinese conversion for rendered HTML pages.

Templates and Python strings are written in Simplified Chinese. The cookie
``st_script`` (``hans`` default, ``hant``) picks the script shown to the user:

* ``hant``: Simplified text is converted with OpenCC ``s2t`` (glyphs only, no
  Taiwan-specific vocabulary), then a few known-bad results are patched.
* ``hans``: any leftover Traditional text is converted with OpenCC ``t2s``.

Only HTML *text nodes* and a whitelist of display-only attributes (``placeholder``,
``title``, ``aria-label``, ``alt``, ``data-confirm``, ``data-busy``) are converted.
Everything else (tags, ``value``, ``href``, ``class``, other ``data-*``, comments and
the contents of ``<script>``, ``<style>``, ``<pre>``, ``<code>`` and ``<textarea>``)
is copied byte for byte, so pre-filled form values are submitted unchanged and never
look like a content edit.
"""
import re

from django.utils.cache import patch_vary_headers
from opencc import OpenCC

COOKIE_NAME = "st_script"
SCRIPTS = ("hans", "hant")
DEFAULT_SCRIPT = "hans"
_CONFIG = {"hant": "s2t", "hans": "t2s"}

_converters = {}

# s2t maps some characters by their most common reading; fix the ones that matter here.
_HANT_FIXES = (("覈查", "核查"), ("發佈", "發布"), ("後臺", "後台"))


class _Converter:
    def __init__(self, script):
        self._opencc = OpenCC(_CONFIG[script])
        self._fixes = _HANT_FIXES if script == "hant" else ()

    def convert(self, text):
        text = self._opencc.convert(text)
        for wrong, right in self._fixes:
            text = text.replace(wrong, right)
        return text


def converter(script):
    """Module-level cache: building an OpenCC instance loads dictionaries."""
    conv = _converters.get(script)
    if conv is None:
        conv = _converters[script] = _Converter(script)
    return conv


# Raw blocks copied verbatim, then comments / doctype / CDATA, then any other tag.
# Tag matching understands quoted attribute values, so a ">" inside one is safe.
_TOKEN = re.compile(
    r"""(
        <(script|style|pre|code|textarea)\b(?:"[^"]*"|'[^']*'|[^'">])*>.*?</\2\s*>
      | <!--.*?-->
      | <!\[CDATA\[.*?\]\]>
      | <[a-zA-Z/!?](?:"[^"]*"|'[^']*'|[^'">])*>
    )""",
    re.DOTALL | re.IGNORECASE | re.VERBOSE,
)
CONVERTED_ATTRS = frozenset(
    {"placeholder", "title", "aria-label", "alt", "data-confirm", "data-busy"})
# One attribute: name, optional "= value". Matching is sequential, so text that looks
# like an attribute inside a quoted value is never seen as one.
_ATTR = re.compile(r"""([^\s"'<>/=]+)(\s*=\s*)("[^"]*"|'[^']*'|[^\s"'>]+)""")
_START_TAG = re.compile(r"""<[a-zA-Z][^\s/>]*(?:"[^"]*"|'[^']*'|[^'">])*>""")
_HTML_TAG = re.compile(r"<html\b((?:\"[^\"]*\"|'[^']*'|[^'\">])*)>", re.IGNORECASE)
_DATA_SCRIPT = re.compile(r"""\sdata-script\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", re.IGNORECASE)


def _convert_attrs(tag, conv):
    """Convert whitelisted quoted attribute values of one start tag."""
    if tag.isascii():
        return tag
    name_end = re.match(r"<[^\s/>]+", tag).end()

    def repl(match):
        name, eq, value = match.groups()
        if name.lower() not in CONVERTED_ATTRS or value[0] not in "\"'":
            return match.group(0)
        return name + eq + value[0] + conv.convert(value[1:-1]) + value[0]

    return tag[:name_end] + _ATTR.sub(repl, tag[name_end:])


def _convert_token(token, conv):
    if token.startswith("<!") or token.startswith("<?") or token.startswith("</"):
        return token
    if token[1:2].isalpha():
        # For raw blocks (textarea ...) only the start tag is touched, never the content.
        start = _START_TAG.match(token)
        return _convert_attrs(start.group(0), conv) + token[start.end():]
    return token


def convert_html(html, script):
    conv = converter(script)
    out = []
    pos = 0
    for match in _TOKEN.finditer(html):
        text = html[pos:match.start()]
        out.append(conv.convert(text) if not text.isascii() else text)
        out.append(_convert_token(match.group(0), conv))
        pos = match.end()
    tail = html[pos:]
    out.append(conv.convert(tail) if not tail.isascii() else tail)
    return "".join(out)


def mark_script(html, script):
    """Set data-script on the <html> start tag (replacing an existing one)."""
    def repl(match):
        attrs = _DATA_SCRIPT.sub("", match.group(1))
        return f'<html{attrs} data-script="{script}">'
    return _HTML_TAG.sub(repl, html, count=1)


def current_script(request):
    value = request.COOKIES.get(COOKIE_NAME)
    return value if value in SCRIPTS else DEFAULT_SCRIPT


class ScriptConversionMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if response.streaming or response.has_header("Content-Encoding"):
            return response
        if response.has_header("Content-Disposition"):  # downloads
            return response
        if response.headers.get("Content-Type", "").split(";")[0].strip().lower() != "text/html":
            return response
        script = current_script(request)
        html = response.content.decode(response.charset)
        html = mark_script(convert_html(html, script), script)
        response.content = html.encode(response.charset)  # also refreshes Content-Length
        patch_vary_headers(response, ("Cookie",))
        return response
