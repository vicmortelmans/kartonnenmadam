import pytest

from app.web import (
    SearchResult,
    WebError,
    _parse_feed,
    _strip_html,
    _validate_public_url,
)


def test_parse_feed_extracts_items():
    payload = b"""<?xml version="1.0"?>
    <rss><channel><title>De Morgen</title><item>
      <title>Een artikel</title><link>https://example.org/a</link>
      <description>Korte samenvatting.</description>
      <pubDate>Mon, 01 Jan 2026 10:00:00 GMT</pubDate>
    </item></channel></rss>"""
    page = _parse_feed(payload, "https://example.org/rss.xml", 2000)
    assert page.title == "De Morgen"
    assert "Een artikel" in page.text
    assert "Korte samenvatting" in page.text


def test_strip_html_removes_scripts_and_tags():
    text = _strip_html(
        "<html><style>x</style><script>alert(1)</script>"
        "<h1>Hallo</h1><p>wereld &amp; meer</p></html>"
    )
    assert text == "Hallo wereld & meer"
    assert "alert" not in text


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://localhost/",
        "http://192.168.68.131/",
        "file:///etc/passwd",
        "http://127.0.0.1:8890/search",
    ],
)
def test_private_or_non_web_urls_are_rejected(url):
    with pytest.raises(WebError):
        _validate_public_url(url)


def test_public_ip_is_accepted():
    _validate_public_url("https://1.1.1.1/")
