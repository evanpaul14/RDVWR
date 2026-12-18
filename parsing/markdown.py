"""Server-side counterpart of static/render.js renderMd.

Parse raw bodies rather than Reddit's sometimes incomplete *_html fields. Generated
HTML still passes through the no-JS allowlist before it reaches a template.
"""
import re

from wenmode import HTMLRenderer, Wenmode
from wenmode.nodes import Link, Text
from wenmode.plugins.superscript import SuperscriptNode, render_html as render_superscript
from wenmode.presets import github
from wenmode.renderers.html import render_image, render_link
from wenmode.rules import ExtendedAutolink, Footnote, InlineRule
from wenmode.rules.inlines.link import IN_LINK_DEPTH

from parsing.reddit_html import sanitize_reddit_html


def _in_link(state):
    return state.store.get(IN_LINK_DEPTH) > 0


class _Autolink(ExtendedAutolink):
    """Bare URLs, www. hosts and emails, kept as text inside a link's own text."""

    def parse(self, parser, text, candidate, state):
        node, end = super().parse(parser, text, candidate, state)
        if node is not None and _in_link(state):
            return Text(value=text[candidate.start:end]), end
        return node, end


class _Mention(InlineRule):
    """r/sub, r/sub/comments/id and u/user links; names may carry Reddit's escaped underscores (u/foo\\_bar)."""
    name = 'reddit_mention'
    pattern = r'(?<![\w/])/?(?:r/(?:[A-Za-z0-9_]|\\_)+(?:/comments/[A-Za-z0-9_]+)?|u/(?:[A-Za-z0-9_-]|\\_)+)'

    def parse(self, parser, text, candidate, state):
        raw = candidate.match.group(0)
        end = candidate.start + len(raw)
        if _in_link(state):
            return Text(value=raw), end
        label = raw.lstrip('/').replace('\\_', '_')
        path = '/user/' + label[2:] if label.startswith('u/') else '/' + label
        return Link(url=path, children=[Text(value=label)]), end


class _Superscript(InlineRule):
    """Reddit's ^word and ^(several words); chained carets (^a^b) nest, as in render.js's _nestSup."""
    name = 'reddit_superscript'
    pattern = r'\^(?:\((?P<group>[^)]*)\)|(?P<word>\S+))'
    opener = '^'

    def parse(self, parser, text, candidate, state):
        match = candidate.match
        if match.group('group') is not None:
            return SuperscriptNode(children=parser.parse_inlines(match.group('group'), state)), match.end()
        word = match.group('word')
        if not word.strip('^'):
            return Text(value=match.group(0)), match.end()
        *outer, inner = word.split('^')
        node = SuperscriptNode(children=parser.parse_inlines(inner, state))
        for part in reversed(outer):
            node = SuperscriptNode(children=[*parser.parse_inlines(part, state), node])
        return node, match.end()


def _image(renderer, node, context):
    url = node.url.replace('%7C', '|').replace('%7c', '|')
    if url.startswith('giphy|'):
        node.url = f'https://media.giphy.com/media/{url[6:].split("|")[0]}/giphy.gif'
    elif url.startswith('redgifs|'):
        return render_link(renderer, Link(url='https://www.redgifs.com/watch/' + url[8:],
                                          children=[Text(value=node.alt or 'video')]), context)
    elif url.startswith('redditvid|'):
        # The JS player muxes separate audio/video streams. Offer the original
        # player when that machinery isn't available.
        return render_link(renderer, Link(url='https://v.redd.it/' + url[10:],
                                          children=[Text(value=node.alt or 'video')]), context)
    return render_image(renderer, node, context)


# Reddit has no footnotes: [^1] stays literal text.
_wen = Wenmode(rules=[r for r in github() if r is not Footnote and not isinstance(r, ExtendedAutolink)]
               + [_Autolink, _Mention, _Superscript],
               renderer=HTMLRenderer(escape=False, soft_break='br'))
_wen.register_renderer_handlers({'html': {'image': _image, SuperscriptNode.type: render_superscript}})
# An escaped "\>!" is literal text on Reddit, not a spoiler opener.
_SPOILER = re.compile(r'(```[\s\S]*?```|`[^`]*`)|(?<!\\)>!([\s\S]*?)(?:!<|$)')
# renderMd's unescapeLineQuotes: a line-start "\>" from Reddit's rich-text
# editor is a quote the author meant, so render it as one ("\>!" stays literal).
_ESCAPED_QUOTE = re.compile(r'(```[\s\S]*?```|`[^`]*`)|^( {0,3})\\>(?!!)([^\n]*)(\n(?![ \t]*(?:\n|$)| {0,3}\\?>))?', re.M)
_CODE_OR_URL = re.compile(r'(```[\s\S]*?```|`[^`]*`)|(https?://\S+)')


def render_markdown(text):
    if not text:
        return ''
    # Match renderMd's fix for Reddit's escaped underscores in bare URLs.
    text = _CODE_OR_URL.sub(lambda m: m[1] if m[1] is not None else m[2].replace(r'\_', '_'), text)
    text = _ESCAPED_QUOTE.sub(lambda m: m[1] if m[1] is not None else m[2] + '>' + m[3] + ('\n\n' if m[4] else ''), text)
    text = _SPOILER.sub(lambda m: m[1] if m[1] is not None else '<span class="md-spoiler-text">' + m[2] + '</span>', text)
    return sanitize_reddit_html(_wen.render(text))
