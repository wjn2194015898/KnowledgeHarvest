"""网页抓取、正文提取、常看网站更新与本地文件导入。

所有可能暴露给界面的错误都转换为中文说明，底层异常只写入日志。
"""

from __future__ import annotations

import calendar
import hashlib
import html as html_lib
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import feedparser
import httpx
import trafilatura

from core.database import canonicalize_link


LOGGER = logging.getLogger(__name__)
MAX_RESPONSE_BYTES = 8 * 1024 * 1024


class FriendlyFetchError(Exception):
    """An expected failure with a message that can be shown directly to a user."""

    def __init__(self, message: str, *, code: str = "fetch_failed"):
        super().__init__(message)
        self.user_message = message
        self.code = code


@dataclass(slots=True)
class FetchResult:
    title: str
    url: str
    source: str
    author: str
    published_at: str
    content: str
    excerpt: str
    via: str = "网页"

    def to_article(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "url": self.url,
            "source": self.source,
            "author": self.author,
            "published_at": self.published_at,
            "content": self.content,
            "excerpt": self.excerpt,
        }


@dataclass(slots=True)
class FeedBatch:
    source_name: str
    results: list[FetchResult]
    error: str = ""
    category: str = ""


def _clean_text(text: str) -> str:
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _site_name(link: str) -> str:
    try:
        host = (urlsplit(link).hostname or "").lower()
    except ValueError:
        return ""
    if host.startswith("www."):
        host = host[4:]
    known = {
        "mp.weixin.qq.com": "微信公众号",
        "zhuanlan.zhihu.com": "知乎专栏",
        "zhihu.com": "知乎",
        "sspai.com": "少数派",
        "github.com": "GitHub",
        "medium.com": "Medium",
    }
    return known.get(host, host)


def _metadata_value(metadata: Any, name: str) -> str:
    if metadata is None:
        return ""
    value = getattr(metadata, name, "") or ""
    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat()
        except Exception:
            return str(value)
    return str(value).strip()


def _normalize_date(value: Any) -> str:
    if not value:
        return ""
    if hasattr(value, "tm_year"):
        try:
            timestamp = calendar.timegm(value)
            return datetime.fromtimestamp(timestamp, tz=timezone.utc).date().isoformat()
        except (ValueError, OverflowError, OSError):
            return ""
    text = str(value).strip()
    if not text:
        return ""
    iso_candidate = text.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(iso_candidate).date().isoformat()
    except ValueError:
        match = re.search(r"(19|20)\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2}", text)
        if not match:
            return ""
        normalized = re.sub(r"[年月/.]", "-", match.group(0)).replace("日", "")
        parts = normalized.split("-")
        try:
            return datetime(int(parts[0]), int(parts[1]), int(parts[2])).date().isoformat()
        except (ValueError, IndexError):
            return ""


def _html_title(document: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", document or "", re.I | re.S)
    if not match:
        return ""
    return html_lib.unescape(re.sub(r"\s+", " ", match.group(1))).strip()


def _html_fragment_to_text(fragment: str) -> str:
    if not fragment:
        return ""
    extracted = trafilatura.extract(
        fragment,
        include_comments=False,
        include_tables=True,
        favor_precision=False,
    )
    if extracted and len(extracted.strip()) >= 20:
        return _clean_text(extracted)
    plain = re.sub(r"(?is)<(script|style|noscript).*?>.*?</\1>", " ", fragment)
    plain = re.sub(r"(?i)</?(p|div|br|li|h[1-6]|section|article|tr)[^>]*>", "\n", plain)
    plain = re.sub(r"(?s)<[^>]+>", " ", plain)
    return _clean_text(html_lib.unescape(plain))


class Fetcher:
    """Fetch one page, or check several saved websites for fresh reading material."""

    def __init__(self, timeout: float = 22.0):
        self.timeout = float(timeout)
        self.user_agent = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/126.0.0.0 Safari/537.36 KnowledgeHarvest/1.0"
        )
        # Build the shared client on the main thread. Besides reusing connections,
        # this avoids expensive SSL initialization inside short-lived worker threads.
        self._http = self._new_client()

    def normalize_user_link(self, raw: str) -> str:
        value = (raw or "").strip().strip("<>\"'")
        if not value:
            raise FriendlyFetchError("请先粘贴一个网页链接。", code="empty")
        if re.search(r"\s", value):
            raise FriendlyFetchError(
                "这段文字看起来不像一个完整链接，请只粘贴网页地址。",
                code="invalid_link",
            )
        if "://" not in value:
            value = "https://" + value
        try:
            parts = urlsplit(value)
            host = parts.hostname
            _ = parts.port
        except ValueError as error:
            raise FriendlyFetchError(
                "这个链接的格式不太对，请检查后完整复制再试一次。",
                code="invalid_link",
            ) from error
        if parts.scheme.lower() not in {"http", "https"} or not host or "." not in host and host != "localhost":
            raise FriendlyFetchError(
                "目前只能收藏公开的网页，请粘贴以 http 或 https 开头的完整链接。",
                code="unsupported_link",
            )
        return canonicalize_link(value)

    def _new_client(self, headers: dict[str, str] | None = None) -> httpx.Client:
        merged_headers = {
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
        }
        if headers:
            merged_headers.update(headers)
        return httpx.Client(
            headers=merged_headers,
            follow_redirects=True,
            timeout=httpx.Timeout(self.timeout, connect=min(8.0, self.timeout)),
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
        )

    @staticmethod
    def _status_message(status_code: int) -> tuple[str, str]:
        if status_code in {401, 403}:
            return (
                "这个网站需要登录或限制了自动读取。可以稍后再试、换一篇公开文章，或点击上方“粘贴全文入库”手动保存。",
                "access_limited",
            )
        if status_code == 404:
            return ("没有找到这个网页，请检查链接是否完整，或确认文章是否已被删除。", "not_found")
        if status_code == 429:
            return ("这个网站现在收到的访问太多了，请过几分钟再试一次。", "rate_limited")
        if 500 <= status_code < 600:
            return ("这个网站暂时出了点问题，请稍后再试一次。", "site_unavailable")
        return ("这个网页暂时无法打开，请检查链接后再试一次。", "http_error")

    def _download_static(self, link: str) -> tuple[httpx.Response, str]:
        try:
            response = self._http.get(link)
        except httpx.TimeoutException as error:
            raise FriendlyFetchError(
                "打开这个网页等得有点久，可能是网络较慢，请稍后再试一次。",
                code="timeout",
            ) from error
        except httpx.ConnectError as error:
            raise FriendlyFetchError(
                "暂时连不上这个网站，请检查网络后再试一次。",
                code="network",
            ) from error
        except httpx.TooManyRedirects as error:
            raise FriendlyFetchError(
                "这个链接来回跳转的次数太多，建议换一个原文链接试试。",
                code="redirect",
            ) from error
        except httpx.HTTPError as error:
            raise FriendlyFetchError(
                "这个网页暂时无法自动读取，建议检查网络或换个链接试试。",
                code="network",
            ) from error

        content_length = response.headers.get("content-length", "")
        if content_length.isdigit() and int(content_length) > MAX_RESPONSE_BYTES:
            raise FriendlyFetchError(
                "这个页面内容太大了，暂时不适合直接收藏。可以换一篇普通文章试试。",
                code="too_large",
            )
        body = response.content
        if len(body) > MAX_RESPONSE_BYTES:
            raise FriendlyFetchError(
                "这个页面内容太大了，暂时不适合直接收藏。可以换一篇普通文章试试。",
                code="too_large",
            )

        content_type = response.headers.get("content-type", "").lower()
        if content_type and not any(kind in content_type for kind in ("html", "xhtml", "text/plain")):
            raise FriendlyFetchError(
                "这个链接打开后不是一篇网页文章（可能是图片、视频或下载文件），暂时无法提取正文。",
                code="not_article",
            )
        try:
            document = response.text
        except (UnicodeDecodeError, LookupError):
            document = body.decode("utf-8", errors="replace")
        return response, document

    def _extract_article(self, document: str, link: str) -> FetchResult:
        metadata = None
        try:
            metadata = trafilatura.extract_metadata(document, default_url=link)
        except Exception:
            LOGGER.debug("Metadata extraction failed", exc_info=True)
        try:
            body = trafilatura.extract(
                document,
                url=link,
                include_comments=False,
                include_tables=True,
                favor_precision=False,
                favor_recency=True,
            )
        except Exception:
            LOGGER.debug("Main text extraction failed", exc_info=True)
            body = None
        content = _clean_text(body or "")
        if len(content) < 80:
            # Some short, plain pages are rejected by readability heuristics even
            # though their article body is perfectly usable.
            fallback = _html_fragment_to_text(document)
            if len(fallback) > len(content):
                content = fallback
        title = _metadata_value(metadata, "title") or _html_title(document) or _site_name(link)
        source = _metadata_value(metadata, "sitename") or _site_name(link)
        author = _metadata_value(metadata, "author")
        published = _normalize_date(_metadata_value(metadata, "date"))
        excerpt = re.sub(r"\s+", " ", content)[:180]
        if len(excerpt) > 176:
            excerpt = excerpt[:176].rstrip() + "…"
        return FetchResult(
            title=title[:300],
            url=canonicalize_link(link),
            source=source[:160],
            author=author[:160],
            published_at=published,
            content=content,
            excerpt=excerpt,
            via="智能提取",
        )

    def fetch(self, link: str) -> FetchResult:
        normalized = canonicalize_link(link)
        if not normalized:
            raise FriendlyFetchError("请先粘贴一个网页链接。", code="empty")
        response, document = self._download_static(normalized)
        if response.status_code >= 400:
            message, code = self._status_message(response.status_code)
            raise FriendlyFetchError(message, code=code)

        final_link = str(response.url)
        result = self._extract_article(document, final_link)
        if len(result.content.strip()) < 60:
            raise FriendlyFetchError(
                "该网页暂时无法自动读取，建议检查网络或换个链接；也可以点击上方“粘贴全文入库”手动保存正文。",
                code="unreadable",
            )

        result.url = canonicalize_link(result.url or final_link)
        if not result.title:
            result.title = _site_name(result.url) or "未命名文章"
        if not result.source:
            result.source = _site_name(result.url)
        result.content = _clean_text(result.content)
        result.excerpt = re.sub(r"\s+", " ", result.content)[:180]
        if len(result.excerpt) > 176:
            result.excerpt = result.excerpt[:176].rstrip() + "…"
        return result

    def fetch_feed(
        self,
        feed_link: str,
        source_name: str = "",
        known_links: set[str] | None = None,
        limit: int = 2,
        category: str = "",
    ) -> FeedBatch:
        """Read one website's update feed and collect at most ``limit`` new articles."""

        known = set(known_links or set())
        label = source_name.strip() or _site_name(feed_link) or "常看网站"
        try:
            response = self._http.get(
                feed_link,
                headers={
                    "Accept": "application/atom+xml,application/rss+xml,application/xml,text/xml;q=0.9,*/*;q=0.6"
                },
            )
            if response.status_code in {401, 403, 429}:
                return FeedBatch(label, [], "暂时无法读取，网站可能限制自动访问", category)
            if response.status_code >= 400:
                return FeedBatch(label, [], "暂时无法读取更新，请稍后再试", category)
            if len(response.content) > MAX_RESPONSE_BYTES:
                return FeedBatch(label, [], "更新内容过大，已跳过", category)
            parsed = feedparser.parse(response.content)
        except httpx.TimeoutException:
            return FeedBatch(label, [], "连接超时，请稍后再试", category)
        except httpx.HTTPError:
            return FeedBatch(label, [], "暂时无法连接，请检查网络", category)

        entries = list(parsed.entries or [])
        if not entries:
            return FeedBatch(label, [], "没有找到可读取的更新内容", category)

        results: list[FetchResult] = []
        for entry in entries:
            if len(results) >= max(1, int(limit)):
                break
            raw_link = str(entry.get("link") or "").strip()
            if not raw_link:
                continue
            entry_link = canonicalize_link(urljoin(feed_link, raw_link), add_scheme=True)
            if not entry_link.lower().startswith(("http://", "https://")) or entry_link in known:
                continue
            known.add(entry_link)
            title = _normalized_fragment(str(entry.get("title") or "")) or label
            author = str(entry.get("author") or "")
            published = _normalize_date(
                entry.get("published_parsed")
                or entry.get("updated_parsed")
                or entry.get("published")
                or entry.get("updated")
            )
            try:
                article = self.fetch(entry_link)
                if source_name and not article.source:
                    article.source = source_name
                results.append(article)
                continue
            except FriendlyFetchError:
                pass

            raw_summary = ""
            if entry.get("summary"):
                raw_summary = str(entry.get("summary") or "")
            elif entry.get("content"):
                try:
                    raw_summary = str(entry["content"][0].get("value") or "")
                except (IndexError, TypeError, KeyError):
                    raw_summary = ""
            summary = _html_fragment_to_text(raw_summary)
            if len(summary) < 80:
                continue
            results.append(
                FetchResult(
                    title=title[:300],
                    url=entry_link,
                    source=(source_name or str(parsed.feed.get("title") or label))[:160],
                    author=author[:160],
                    published_at=published,
                    content=summary,
                    excerpt=summary[:176].rstrip() + ("…" if len(summary) > 176 else ""),
                    via="网站更新",
                )
            )
        return FeedBatch(label, results, "", category)

    def extract_local_file(self, path_value: str | Path) -> FetchResult:
        path = Path(path_value).expanduser().resolve()
        if not path.is_file():
            raise FriendlyFetchError("找不到这个本地文件，请确认它没有被移动或删除。", code="missing_file")
        if path.stat().st_size > MAX_RESPONSE_BYTES:
            raise FriendlyFetchError("这个文件太大了，暂时无法作为文章导入。", code="too_large")
        suffix = path.suffix.lower()
        if suffix not in {".txt", ".md", ".html", ".htm"}:
            raise FriendlyFetchError("目前支持导入文本、Markdown 和网页文件。", code="unsupported_file")
        try:
            raw = path.read_bytes()
        except OSError as error:
            raise FriendlyFetchError("这个文件暂时无法读取，请检查文件权限后再试。", code="read_error") from error
        text = self._decode_bytes(raw)
        local_link = "local:" + hashlib.sha256(str(path).lower().encode("utf-8")).hexdigest()[:24]

        if suffix in {".html", ".htm"}:
            article = self._extract_article(text, local_link)
            if len(article.content) < 30:
                plain = _html_fragment_to_text(text)
                if len(plain) < 30:
                    raise FriendlyFetchError("这个网页文件里没有找到可以导入的正文。", code="empty_file")
                article.content = plain
            article.title = article.title or path.stem
            article.source = "本地导入"
            article.url = local_link
            article.excerpt = re.sub(r"\s+", " ", article.content)[:180]
            return article

        content = text.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not content:
            raise FriendlyFetchError("这个文件是空的，没有可以导入的内容。", code="empty_file")
        title = path.stem
        lines = content.splitlines()
        if suffix == ".md":
            heading = re.match(r"^\s*#\s+(.+?)\s*#*\s*$", lines[0]) if lines else None
            if heading:
                title = heading.group(1).strip()
                content = "\n".join(lines[1:]).strip()
        elif lines and len(lines[0].strip()) <= 80 and len(lines) > 1:
            title = lines[0].strip()
            content = "\n".join(lines[1:]).strip()
        content = _clean_text(content)
        if not content:
            raise FriendlyFetchError("这个文件里没有找到可以导入的正文。", code="empty_file")
        compact = re.sub(r"\s+", " ", content)
        return FetchResult(
            title=title[:300],
            url=local_link,
            source="本地导入",
            author="",
            published_at="",
            content=content,
            excerpt=compact[:176].rstrip() + ("…" if len(compact) > 176 else ""),
            via="本地文件",
        )

    @staticmethod
    def _decode_bytes(raw: bytes) -> str:
        for encoding in ("utf-8-sig", "utf-8", "gb18030", "utf-16"):
            try:
                return raw.decode(encoding)
            except (UnicodeDecodeError, UnicodeError):
                continue
        return raw.decode("utf-8", errors="replace")


def _normalized_fragment(value: str) -> str:
    if "<" in value and ">" in value:
        value = _html_fragment_to_text(value)
    return re.sub(r"\s+", " ", html_lib.unescape(value)).strip()
