import json

from parsing.media_detection import process_post
from parsing.rtjson import body_markdown


def doc(*blocks):
    return json.dumps({"document": list(blocks)})


def text(t, f=None):
    return {"e": "text", "t": t, **({"f": f} if f else {})}


def test_plain_markdown_is_unchanged():
    for body in ("", "hello **world**", '{"not": "a document"}', '{"document": oops'):
        assert body_markdown(body) == body


def test_headings_paragraphs_and_formatting():
    body = doc({"e": "h", "l": 2, "c": [{"e": "raw", "t": "Spurs 1 - 1 Fulham"}]},
               {"e": "par", "c": [text("bold and plain", [[1, 0, 4]])]},
               {"e": "par", "c": [{"e": "link", "t": "site", "u": "https://example.com/a b"}]})
    assert body_markdown(body) == ("## Spurs 1 - 1 Fulham\n\n**bold** and plain\n\n"
                                   "[site](https://example.com/a%20b)")


def test_table_pads_short_rows_and_escapes_pipes():
    body = doc({"e": "table", "h": [{"c": [text("A")]}, {"c": [text("B")]}],
                "c": [[{"c": [text("x|y")]}]]})
    assert body_markdown(body) == "| A | B |\n|---|---|\n| x\\|y |  |"


def test_lists_and_spoilers():
    body = doc({"e": "list", "o": True, "c": [{"e": "li", "c": [{"e": "par", "c": [text("one")]}]},
                                              {"e": "li", "c": [{"e": "par", "c": [
                                                  {"e": "spoilertext", "c": [text("two")]}]}]}]})
    assert body_markdown(body) == "1. one\n2. >!two!<"


def test_process_post_converts_a_document_body():
    body = doc({"e": "par", "c": [text("Goals")]})
    post = process_post({"id": "abc", "is_self": True, "selftext": body})
    assert post["selftext"] == "Goals"
