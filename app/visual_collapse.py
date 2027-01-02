"""Remove empty merge fields and orphaned separators from tokenized template HTML."""

from __future__ import annotations

import re

_TAG = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9]*)((?:[^>\"']|\"[^\"]*\"|'[^']*')*)>")
_COLLAPSE = re.compile(r'\sdata-collapse="([a-z0-9_,]+)"')
_SEP = re.compile(r'\sdata-sep="1"')
_VOID = frozenset({"br", "img", "hr", "input", "meta", "link"})


class _Node:
    __slots__ = ("tag", "open", "close", "kids", "sep")

    def __init__(self, tag: str, open_: str, sep: bool = False):
        self.tag, self.open, self.close, self.kids, self.sep = tag, open_, "", [], sep


def _tree(html: str, empty: set[str]) -> _Node:
    root = _Node("", "")
    stack = [root]
    pos = 0
    for m in _TAG.finditer(html):
        if m.start() > pos:
            stack[-1].kids.append(html[pos:m.start()])
        pos = m.end()
        closing, tag, attrs = m.group(1), m.group(2).lower(), m.group(3)
        if closing:
            for i in range(len(stack) - 1, 0, -1):
                if stack[i].tag == tag:
                    stack[i].close = m.group(0)
                    del stack[i:]
                    break
            else:
                stack[-1].kids.append(m.group(0))
            continue
        node = _Node(tag, m.group(0), bool(_SEP.search(attrs)))
        field = _COLLAPSE.search(attrs)
        if not (field and empty.issuperset(field.group(1).split(","))):
            stack[-1].kids.append(node)
        if tag not in _VOID and not attrs.endswith("/") and len(stack) < 200:
            stack.append(node)
    if pos < len(html):
        stack[-1].kids.append(html[pos:])
    return root


def _blank(kid) -> bool:
    return isinstance(kid, str) and not kid.strip()


def _emit(node: _Node, out: list[str]) -> None:
    out.append(node.open)
    seen = False
    pending: _Node | None = None
    for kid in node.kids:
        if isinstance(kid, _Node) and kid.sep:
            if seen and pending is None:
                pending = kid
            continue
        if not _blank(kid):
            if pending is not None:
                _emit(pending, out)
                pending = None
            seen = True
        if isinstance(kid, str):
            out.append(kid)
        else:
            _emit(kid, out)
    out.append(node.close)


def collapse_empty(html: str, empty: set[str]) -> str:
    """Drop ``data-collapse`` elements for empty fields; keep one separator between survivors."""
    if "data-collapse" not in html and "data-sep" not in html:
        return html
    out: list[str] = []
    _emit(_tree(html, empty), out)
    return "".join(out)


_WIDTH_ATTR = re.compile(r'\swidth="(\d+)"', re.I)
_WIDTH_STYLE = re.compile(r"(width:)\d+px", re.I)


def _emit_all(node: _Node, out: list[str]) -> None:
    out.append(node.open)
    for kid in node.kids:
        if isinstance(kid, str):
            out.append(kid)
        else:
            _emit_all(kid, out)
    out.append(node.close)


def _layout_column(td: _Node) -> bool:
    """Layout columns carry a width. Icon badges also set height and must stay square."""
    opened = td.open
    if "so-badge" in opened or re.search(r'\sheight="', opened, re.I):
        return False
    return bool(_WIDTH_ATTR.search(opened))


def _expand_tr(node: _Node, full_width: int) -> None:
    if node.tag == "tr":
        tds = [k for k in node.kids if isinstance(k, _Node) and k.tag == "td" and not k.sep]
        seps = [k for k in node.kids if isinstance(k, _Node) and k.tag == "td" and k.sep]
        if len(tds) == 1 and not seps and _layout_column(tds[0]):
            tds[0].open = _WIDTH_ATTR.sub(f' width="{full_width}"', tds[0].open, count=1)
            tds[0].open = _WIDTH_STYLE.sub(rf"\g<1>{full_width}px", tds[0].open, count=1)
    for kid in node.kids:
        if isinstance(kid, _Node):
            _expand_tr(kid, full_width)


def expand_sole_columns(html: str, full_width: int = 480) -> str:
    """When a multi-column row collapses to one width-sized cell, let that cell span the table."""
    if 'width="' not in html:
        return html
    root = _tree(html, set())
    _expand_tr(root, full_width)
    out: list[str] = []
    _emit_all(root, out)
    return "".join(out)
