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
