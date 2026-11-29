"""Small allow-list HTML sanitizer for Quill-generated request/letter content.

Only formatting tags and a narrow set of attributes are retained. Text nodes
are always HTML-escaped. Script-like elements and their contents are dropped.
"""
from __future__ import annotations

from html import escape
from html.parser import HTMLParser
import re
from urllib.parse import urlsplit


_ALLOWED_TAGS = {
    "p", "br", "strong", "b", "em", "i", "u", "s", "del",
    "blockquote", "ol", "ul", "li", "h1", "h2", "h3", "a", "span",
}
_VOID_TAGS = {"br"}
_DROP_CONTENT_TAGS = {"script", "style", "iframe", "object", "embed", "svg", "math", "template"}
_ALLOWED_CLASSES = {
    "ql-align-right", "ql-align-center", "ql-align-justify", "ql-direction-rtl",
}


def _safe_href(value: str) -> str | None:
    value = (value or "").strip()
    if not value or any(ord(ch) < 32 for ch in value):
        return None
    parsed = urlsplit(value)
    if parsed.scheme.lower() in {"http", "https", "mailto"}:
        return value
    if not parsed.scheme and (value.startswith("/") or value.startswith("#")):
        return value
    return None


class _Sanitizer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.stack: list[str] = []
        self.drop_depth = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if self.drop_depth:
            if tag in _DROP_CONTENT_TAGS:
                self.drop_depth += 1
            return
        if tag in _DROP_CONTENT_TAGS:
            self.drop_depth = 1
            return
        if tag not in _ALLOWED_TAGS:
            return
        safe_attrs: list[str] = []
        attrs = dict(attrs)
        if tag in {"p", "h1", "h2", "h3", "span"}:
            allowed_classes = set(_ALLOWED_CLASSES)
            if tag == "span":
                allowed_classes.add("ql-ui")
            classes = [c for c in (attrs.get("class") or "").split() if c in allowed_classes]
            if classes:
                safe_attrs.append(f'class="{escape(" ".join(classes), quote=True)}"')
            direction = (attrs.get("dir") or "").lower()
            if direction in {"rtl", "ltr"}:
                safe_attrs.append(f'dir="{direction}"')
        if tag == "li":
            list_kind = (attrs.get("data-list") or "").lower()
            if list_kind in {"bullet", "ordered"}:
                safe_attrs.append(f'data-list="{list_kind}"')
        if tag == "a":
            href = _safe_href(attrs.get("href") or "")
            if href:
                safe_attrs.append(f'href="{escape(href, quote=True)}"')
                safe_attrs.append('rel="noopener noreferrer"')
                safe_attrs.append('target="_blank"')
        attr_text = (" " + " ".join(safe_attrs)) if safe_attrs else ""
        self.parts.append(f"<{tag}{attr_text}>")
        if tag not in _VOID_TAGS:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag.lower() not in _VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self.drop_depth:
            if tag in _DROP_CONTENT_TAGS:
                self.drop_depth -= 1
            return
        if tag not in _ALLOWED_TAGS or tag in _VOID_TAGS or tag not in self.stack:
            return
        while self.stack:
            current = self.stack.pop()
            self.parts.append(f"</{current}>")
            if current == tag:
                break

    def handle_data(self, data):
        if not self.drop_depth:
            self.parts.append(escape(data, quote=False))

    def handle_entityref(self, name):
        if not self.drop_depth:
            self.parts.append(f"&amp;{escape(name)};")

    def handle_charref(self, name):
        if not self.drop_depth:
            self.parts.append(f"&amp;#{escape(name)};")

    def finish(self) -> str:
        while self.stack:
            self.parts.append(f"</{self.stack.pop()}>")
        return "".join(self.parts).strip()


def sanitize_rich_html(value: str | None) -> str:
    value = value or ""
    # Preserve line breaks in legacy plain-text letters while still escaping
    # every character. Quill documents already contain explicit block tags.
    if not re.search(r"</?[a-zA-Z][^>]*>", value):
        return "<br>".join(escape(part, quote=False) for part in value.splitlines())
    parser = _Sanitizer()
    parser.feed(value or "")
    parser.close()
    return parser.finish()


def rich_html_has_text(value: str | None) -> bool:
    clean = sanitize_rich_html(value)
    text = re.sub(r"<[^>]*>", "", clean)
    return bool(re.sub(r"\s+", "", text))
