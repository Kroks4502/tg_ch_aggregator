import pytest

from plugins.bot.text_formatter import md_to_html


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (None, None),
        ("", ""),
        ('<b>raw</b> & "quotes"', "&lt;b&gt;raw&lt;/b&gt; &amp; &quot;quotes&quot;"),
        (
            "**bold** __italic__ --under-- ~~strike~~ ||hidden||",
            "<b>bold</b> <i>italic</i> <u>under</u> <s>strike</s> <tg-spoiler>hidden</tg-spoiler>",
        ),
        (
            "`**literal** <tag>`\n```a & b\n__literal__```",
            "<code>**literal** &lt;tag&gt;</code>\n<pre>a &amp; b\n__literal__</pre>",
        ),
        (
            '[**link**](https://example.test/?a=1&b="2")',
            '<a href="https://example.test/?a=1&amp;b=&quot;2&quot;"><b>link</b></a>',
        ),
        ("> quoted <tag>\nplain", "<blockquote>quoted &lt;tag&gt;</blockquote>\nplain"),
    ],
)
def test_markdown_formats_and_escapes_telegram_html(text, expected):
    assert md_to_html(text) == expected
