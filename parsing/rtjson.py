"""Bodies whose markdown is a rich-text (RTJSON) document, as real markdown.

Some Reddit apps (Devvit accounts, e.g. match-thread bots) submit a post's rich text as its
text, so Reddit's `selftext` / GraphQL `content.markdown` is the literal string
`{"document":[...]}`. Reddit's own clients draw that document; rendered as markdown it is a
wall of JSON. `body_markdown` turns such a body into the markdown it stands for, so the JS
app (renderMd), the no-JS pages (mdbody) and the feeds render it like any other post."""
import json
import re

# inline format bit -> markdown delimiters, innermost first (gql.richtext.FORMATS)
FORMATS = ((64, "`", "`"), (32, "^(", ")"), (8, "~~", "~~"), (2, "*", "*"), (1, "**", "**"))
_ESCAPE_RE = re.compile(r"([\\`*_~\[\]|^<>#])")


def _esc(text):
    return _ESCAPE_RE.sub(r"\\\1", text or "")


def format_segments(text, ranges):
    """`text` cut at its [format bits, start, length] ranges, as (substring, bits) pairs.
    Offsets count UTF-16 code units, since Reddit's editor is JavaScript."""
    if not ranges:
        yield text or "", 0
        return
    units = text.encode("utf-16-le")
    size = len(units) // 2
    spans = [(int(f), max(int(s), 0), min(int(s) + int(n), size)) for f, s, n in ranges]
    cuts = sorted({0, size} | {c for _, s, e in spans for c in (s, e)})
    for a, b in zip(cuts, cuts[1:]):
        bits = 0
        for f, s, e in spans:
            if s <= a and b <= e:
                bits |= f
        yield units[2 * a:2 * b].decode("utf-16-le", "replace"), bits


def _formatted(text, ranges):
    """`text` with its format ranges as markdown."""
    out = []
    for raw, bits in format_segments(text, ranges):
        segment = raw if bits & 64 else _esc(raw)
        stripped = segment.strip()
        if bits and stripped:   # delimiters can't sit against whitespace
            lead = segment[:len(segment) - len(segment.lstrip())]
            trail = segment[len(segment.rstrip()):]
            for bit, start, end in FORMATS:
                if bits & bit:
                    stripped = f"{start}{stripped}{end}"
            segment = f"{lead}{stripped}{trail}"
        out.append(segment)
    return "".join(out)


def _inline(node):
    return "".join(_node(c) for c in node.get("c") or [])


def _cell(cell):
    return _inline(cell).replace("\n", " ")


def _node(n):
    kind = n.get("e")
    if kind == "text":
        return _formatted(n.get("t", ""), n.get("f"))
    if kind == "raw":
        return _esc(n.get("t", ""))
    if kind == "br":
        return "  \n"
    if kind == "link":
        url = (n.get("u") or "").replace(")", "%29").replace(" ", "%20")
        return f"[{_esc(n.get('t') or url)}]({url})"
    if kind in ("u/", "r/"):
        return f"{kind}{n.get('t', '')}"
    if kind == "spoilertext":
        return f">!{_inline(n)}!<"
    if kind == "img":
        return ""   # media ids need richtextMedia, which a text body has none of
    return _inline(n)   # an element type we don't know: keep its content


def _block(n):
    kind = n.get("e")
    if kind == "par":
        return _inline(n)
    if kind == "hr":
        return "---"
    if kind == "h":
        level = min(max(int(n.get("l") or 1), 1), 6)
        return f"{'#' * level} {_inline(n)}"
    if kind == "blockquote":
        inner = "\n\n".join(_block(c) for c in n.get("c") or [])
        return "\n".join(f"> {line}" if line else ">" for line in inner.split("\n"))
    if kind == "list":
        items = []
        for i, li in enumerate(n.get("c") or [], 1):
            marker = f"{i}. " if n.get("o") else "- "
            inner = "\n\n".join(_block(c) for c in li.get("c") or [])
            pad = " " * len(marker)
            items.append(marker + inner.replace("\n", "\n" + pad))
        return "\n".join(items)
    if kind == "code":
        lines = [c.get("t", "") for c in n.get("c") or []]
        return "\n".join("    " + line for line in lines)
    if kind == "table":
        head = n.get("h") or []
        rows = n.get("c") or []
        width = max([len(head)] + [len(r) for r in rows]) or 1

        def row(cells):
            cells = [_cell(c) for c in cells] + [""] * (width - len(cells))
            return "| " + " | ".join(cells) + " |"
        lines = [row(head), "|" + "---|" * width] + [row(r) for r in rows]
        return "\n".join(lines)
    return _inline(n)


def body_markdown(text):
    """`text` itself, or the markdown for it when it is an RTJSON document."""
    if not text or not text.lstrip().startswith('{"document"'):
        return text
    try:
        document = json.loads(text)["document"]
        if not isinstance(document, list):
            return text
        return "\n\n".join(b for b in (_block(n) for n in document) if b)
    except (ValueError, KeyError, TypeError, AttributeError):
        return text
