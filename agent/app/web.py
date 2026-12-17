"""Read-only web search and page fetching for the voice assistant.

Search uses the local SearXNG JSON endpoint. Page fetching is deliberately
narrow: public HTTP(S) only, bounded size/time, no JavaScript, no cookies, no
private addresses, and plain readable text only. Fetched text is untrusted
data and must never be treated as instructions.
"""
from __future__ import annotations

import html
import ipaddress
import re
import socket
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from app.config import Settings


class WebError(Exception):
    pass


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str


@dataclass
class PageContent:
    url: str
    title: str
    text: str


WEB_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": (
                "Zoek actuele of feitelijke informatie op het web. "
                "Gebruik dit voor vragen die niet met vaste kennis te beantwoorden zijn."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Zoekopdracht."},
                    "max_results": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 5,
                        "default": 3,
                    },
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_page",
            "description": (
                "Lees de tekst van één publieke webpagina. Gebruik dit alleen "
                "als de gebruiker een URL noemt of als een zoekresultaat "
                "onvoldoende is."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Publieke http(s)-URL."},
                },
                "required": ["url"],
                "additionalProperties": False,
            },
        },
    },
]

_ALLOWED_TYPES = (
    "text/html",
    "application/xhtml+xml",
    "text/plain",
    "application/rss+xml",
    "application/atom+xml",
    "application/xml",
    "text/xml",
)
_FEED_TYPES = {
    "application/rss+xml",
    "application/atom+xml",
    "application/xml",
    "text/xml",
}


def _strip_html(value: str) -> str:
    value = re.sub(
        r"<(script|style|noscript)[^>]*>.*?</\1>",
        " ",
        value or "",
        flags=re.IGNORECASE | re.DOTALL,
    )
    value = re.sub(r"<[^>]+>", " ", value)
    value = html.unescape(value)
    return re.sub(r"\s+", " ", value).strip()


def _validate_public_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise WebError("alleen publieke http(s)-adressen zijn toegestaan")
    if parts.username or parts.password:
        raise WebError("adressen met inloggegevens zijn niet toegestaan")
    host = parts.hostname.rstrip(".").lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise WebError("lokale adressen zijn niet toegestaan")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    if port not in {80, 443}:
        raise WebError("alleen poorten 80 en 443 zijn toegestaan")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise WebError(f"host niet gevonden: {host}") from exc
        addresses = {info[4][0] for info in infos}
    else:
        addresses = {host}
    if not addresses:
        raise WebError("host heeft geen adres")
    for address in addresses:
        try:
            parsed = ipaddress.ip_address(address)
        except ValueError as exc:
            raise WebError("ongeldig hostadres") from exc
        if not parsed.is_global:
            raise WebError("lokale of private adressen zijn niet toegestaan")


def _parse_feed(payload: bytes, url: str, cap: int) -> "PageContent":
    try:
        root = ET.fromstring(payload)
    except ET.ParseError as exc:
        raise WebError("ongeldige RSS/Atom-feed") from exc

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1].lower()

    channel_title = ""
    items: list[ET.Element] = []
    for element in root.iter():
        name = local(element.tag)
        if name in {"item", "entry"}:
            items.append(element)
        elif name == "title" and not channel_title:
            channel_title = _strip_html(element.text or "")
    lines: list[str] = []
    for item in items[:15]:
        title = ""
        link = ""
        summary = ""
        published = ""
        for child in item:
            name = local(child.tag)
            if name == "title":
                title = _strip_html(child.text or "")
            elif name == "link":
                link = (child.text or child.attrib.get("href", "")).strip()
            elif name in {"description", "summary", "content"}:
                summary = _strip_html(child.text or "")[:300]
            elif name in {"pubdate", "published", "updated"}:
                published = (child.text or "").strip()
        if title:
            lines.append(
                f"{title}\n{published}\n{link}\n{summary}".strip()
            )
    text = "\n\n".join(lines).strip()[:cap]
    if not text:
        raise WebError("geen leesbare feeditems gevonden")
    return PageContent(
        url=url,
        title=channel_title or url,
        text=text,
    )
class WebClient:
    def __init__(self, settings: Settings):
        self.search_url = settings.search_url
        self.search_results = max(1, min(5, settings.search_results))
        self.search_timeout = settings.search_timeout
        self.fetch_timeout = settings.fetch_timeout
        self.fetch_max_bytes = settings.fetch_max_bytes
        self.fetch_max_chars = settings.fetch_max_chars
        self.cache_ttl = max(0, settings.web_cache_ttl)
        self.user_agent = settings.web_user_agent
        self._cache: dict[tuple[Any, ...], tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def _cache_get(self, key: tuple[Any, ...]) -> Any | None:
        with self._lock:
            item = self._cache.get(key)
            if item is None:
                return None
            created, value = item
            if self.cache_ttl and time.monotonic() - created > self.cache_ttl:
                self._cache.pop(key, None)
                return None
            return value

    def _cache_put(self, key: tuple[Any, ...], value: Any) -> None:
        if not self.cache_ttl:
            return
        with self._lock:
            self._cache[key] = (time.monotonic(), value)

    def search(
        self, query: str, max_results: int | None = None
    ) -> list[SearchResult]:
        query = re.sub(r"\s+", " ", query or "").strip()
        if not query:
            raise WebError("lege zoekopdracht")
        limit = max(1, min(5, int(max_results or self.search_results)))
        key = ("search", query.lower(), limit)
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        try:
            with httpx.Client(
                timeout=self.search_timeout,
                headers={"User-Agent": self.user_agent},
            ) as client:
                response = client.get(
                    self.search_url,
                    params={
                        "q": query,
                        "format": "json",
                        "language": "nl",
                        "safesearch": "1",
                    },
                )
        except httpx.HTTPError as exc:
            raise WebError(f"zoekdienst niet bereikbaar: {exc}") from exc
        if response.status_code >= 400:
            raise WebError(f"zoekdienst HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise WebError("zoekdienst gaf geen JSON") from exc
        results: list[SearchResult] = []
        for item in payload.get("results", [])[:limit]:
            url = str(item.get("url", "")).strip()
            title = str(item.get("title", "")).strip()
            if not url:
                continue
            snippet = _strip_html(str(item.get("content", "")))[:500]
            results.append(
                SearchResult(title=title or url, url=url, snippet=snippet)
            )
        if not results:
            raise WebError("geen zoekresultaten")
        self._cache_put(key, results)
        return results



    def _request_limited(self, url: str) -> tuple[str, bytes, str]:
        current = url
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml,text/plain;q=0.8",
        }
        with httpx.Client(
            timeout=self.fetch_timeout,
            headers=headers,
            follow_redirects=False,
        ) as client:
            for _redirect in range(4):
                _validate_public_url(current)
                with client.stream("GET", current) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        location = response.headers.get("location")
                        if not location:
                            raise WebError("redirect zonder locatie")
                        current = urljoin(current, location)
                        continue
                    if response.status_code >= 400:
                        raise WebError(f"pagina HTTP {response.status_code}")
                    content_type = (
                        response.headers.get("content-type", "")
                        .split(";", 1)[0]
                        .strip()
                        .lower()
                    )
                    if content_type and content_type not in _ALLOWED_TYPES:
                        raise WebError(
                            f"niet-ondersteund inhoudstype: {content_type}"
                        )
                    length = response.headers.get("content-length")
                    if length and int(length) > self.fetch_max_bytes:
                        raise WebError("pagina is te groot")
                    chunks = bytearray()
                    for chunk in response.iter_bytes():
                        chunks.extend(chunk)
                        if len(chunks) > self.fetch_max_bytes:
                            raise WebError("pagina is te groot")
                    return current, bytes(chunks), content_type
        raise WebError("te veel redirects")

    def fetch(self, url: str, max_chars: int | None = None) -> PageContent:
        url = (url or "").strip()
        _validate_public_url(url)
        cap = max(500, min(20_000, int(max_chars or self.fetch_max_chars)))
        key = ("page", url, cap)
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        final_url, payload, content_type = self._request_limited(url)
        raw = payload.decode("utf-8", "replace")
        if content_type in _FEED_TYPES:
            page = _parse_feed(payload, final_url, cap)
            self._cache_put(key, page)
            return page
        title = ""
        text = ""
        if content_type == "text/plain":
            text = raw
        else:
            try:
                title_match = re.search(
                    r"<title[^>]*>(.*?)</title>",
                    raw,
                    flags=re.IGNORECASE | re.DOTALL,
                )
                if title_match:
                    title = _strip_html(title_match.group(1))
            except Exception:  # noqa: BLE001 - optional metadata
                title = ""
            try:
                from trafilatura import extract

                text = extract(
                    raw,
                    include_comments=False,
                    include_tables=False,
                    favor_precision=True,
                    output_format="txt",
                ) or ""
            except Exception:  # noqa: BLE001 - extraction fallback
                text = ""
            if not text:
                text = _strip_html(raw)
        text = re.sub(r"\s+", " ", text).strip()[:cap]
        if not text:
            raise WebError("geen leesbare tekst gevonden")
        title_lower = (title or "").lower()
        final_host = (urlsplit(final_url).hostname or "").lower()
        if (
            final_host.endswith("dpgmedia.be")
            or "privacy gate" in title_lower
            or (len(text) < 200 and "privacy" in text.lower())
        ):
            raise WebError("pagina vraagt privacytoestemming")
        page = PageContent(url=final_url, title=title or final_url, text=text)
        self._cache_put(key, page)
        return page
