"""Simplified/Traditional Chinese conversion for rendered HTML pages.

Templates and Python strings are written in Simplified Chinese. The cookie
``st_script`` (``hans`` default, ``hant``) picks the script shown to the user:

* ``hant``: Simplified text is converted with OpenCC ``s2twp``.
* ``hans``: any leftover Traditional text is converted with OpenCC ``t2s``.

Only HTML *text nodes* are converted. Tags, attribute values (``value``, ``href``,
``data-*`` ...), comments and the contents of ``<script>``, ``<style>``, ``<pre>``,
``<code>`` and ``<textarea>`` are copied byte for byte, so pre-filled form values
are submitted unchanged and never look like a content edit.
"""
import re

from django.utils.cache import patch_vary_headers
from opencc import OpenCC

COOKIE_NAME = "st_script"
SCRIPTS = ("hans", "hant")
DEFAULT_SCRIPT = "hans"
_CONFIG = {"hant": "s2twp", "hans": "t2s"}

_converters = {}


def converter(script):
    """Module-level cache: building an OpenCC instance loads dictionaries."""
    conv = _converters.get(script)
    if conv is None:
        conv = _converters[script] = OpenCC(_CONFIG[script])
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
_HTML_TAG = re.compile(r"<html\b((?:\"[^\"]*\"|'[^']*'|[^'\">])*)>", re.IGNORECASE)
_DATA_SCRIPT = re.compile(r"""\sdata-script\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", re.IGNORECASE)


def convert_html(html, script):
    conv = converter(script)
    out = []
    pos = 0
    for match in _TOKEN.finditer(html):
        text = html[pos:match.start()]
        out.append(conv.convert(text) if not text.isascii() else text)
        out.append(match.group(0))  # tag / raw block: untouched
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
