"""Read Zendesk articles with bounded pagination, retries and HTML fallback."""

import json
import logging
import re
import time
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin, urlsplit, urlunsplit

import requests
from bs4 import BeautifulSoup

from src.ingestion.normalizer import HtmlNormalizer

logger = logging.getLogger(__name__)
YOUTUBE_ARTICLE_ID = "360051014713"


class ZendeskScraper:
    """Fetch public articles; expose completeness independently of result count."""

    def __init__(
        self, api_url: str, page_url: str, token: Optional[str] = None,
        throttle_ms: int = 500, max_retries: int = 3,
    ) -> None:
        self.api_url = api_url.rstrip("/")
        self.page_url = page_url.rstrip("/")
        self.throttle_ms = max(0, throttle_ms)
        self.max_retries = max(1, max_retries)
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "DocStream-Bot/1.0"})
        if token:
            self.session.headers["Authorization"] = f"Bearer {token}"
        self.last_report: Dict[str, Any] = {}

    def _canonical_url(self, value: str, base_url: Optional[str] = None) -> Optional[str]:
        candidate = urlsplit(urljoin(base_url or self.page_url + "/", value))
        origin = urlsplit(self.page_url)
        if (candidate.scheme, candidate.netloc) != (origin.scheme, origin.netloc):
            return None
        if not candidate.path.startswith("/hc/en-us"):
            return None
        return urlunsplit((candidate.scheme, candidate.netloc, candidate.path, "", ""))

    def validate_article(self, article: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        article_id = str(article.get("id") or "")
        title = str(article.get("title") or "").strip()
        body = article.get("body")
        if not article_id.isdigit() or not title or not isinstance(body, str):
            return None
        soup = BeautifulSoup(body, "html.parser")
        for element in soup.select("script, style, nav, footer, aside"):
            element.decompose()
        if not soup.get_text(" ", strip=True):
            return None
        source = self._canonical_url(
            str(article.get("html_url") or f"/hc/en-us/articles/{article_id}")
        )
        if source is None or not re.match(
            rf"^/hc/en-us/articles/{re.escape(article_id)}(?:-|$)",
            urlsplit(source).path,
        ):
            return None
        result = dict(article)
        result.update(id=int(article_id), title=title, html_url=source)
        # Existing coordinator uses slug for filenames. No sync logic changes here.
        result["slug"] = HtmlNormalizer.article_filename(result)[:-3]
        return result

    def fetch_articles_api(self, limit: int = 40) -> List[Dict[str, Any]]:
        if limit < 1:
            raise ValueError("limit must be positive")
        articles: Dict[str, Dict[str, Any]] = {}
        visited = set()
        next_url: Optional[str] = f"{self.api_url}/en-us/articles.json"
        failed = False
        invalid = 0
        truncated_page = False
        while next_url and len(articles) < limit:
            parsed = urlsplit(next_url)
            allowed = {urlsplit(self.api_url).netloc, urlsplit(self.page_url).netloc}
            if parsed.scheme not in ("https", "http") or parsed.netloc not in allowed:
                failed = True
                break
            if next_url in visited or len(visited) >= 100:
                failed = True
                break
            visited.add(next_url)
            payload = self._make_request_with_retry(next_url)
            if payload is None or not isinstance(payload.get("articles"), list):
                failed = True
                break
            for index, raw in enumerate(payload["articles"]):
                article = self.validate_article(raw) if isinstance(raw, dict) else None
                if article is None:
                    invalid += 1
                else:
                    articles.setdefault(str(article["id"]), article)
                if len(articles) >= limit:
                    truncated_page = index + 1 < len(payload["articles"])
                    break
            following = payload.get("next_page")
            next_url = urljoin(next_url, following) if isinstance(following, str) and following else None
            if next_url and self.throttle_ms and len(articles) < limit:
                time.sleep(self.throttle_ms / 1000)
        self.last_report = {
            "source": "api", "fetched": len(articles), "invalid": invalid,
            "partial": failed,
            "exhausted": next_url is None and not failed and not truncated_page,
            "limited": len(articles) >= limit, "pages": len(visited),
        }
        return list(articles.values())[:limit]

    def fetch_article(self, article_id: str) -> Optional[Dict[str, Any]]:
        if not str(article_id).isdigit():
            raise ValueError("article_id must be numeric")
        payload = self._make_request_with_retry(
            f"{self.api_url}/en-us/articles/{article_id}.json"
        )
        raw = payload.get("article") if payload else None
        article = self.validate_article(raw) if isinstance(raw, dict) else None
        if article and str(article["id"]) == str(article_id):
            return article
        response = self._get_with_retry(f"{self.page_url}/hc/en-us/articles/{article_id}")
        if response is None:
            return None
        return self._article_from_html(response, f"{self.page_url}/hc/en-us/articles/{article_id}")

    def _article_from_html(
        self, response: requests.Response, url: str
    ) -> Optional[Dict[str, Any]]:
        if response.status_code != 200:
            return None
        soup = BeautifulSoup(response.text, "html.parser")
        body = soup.select_one(".article-body")
        title = soup.select_one("h1.article-title") or soup.find("h1")
        source = self._canonical_url(url)
        identity = re.search(r"/articles/([0-9]+)(?:-|$)", urlsplit(source or "").path)
        if body is None or title is None or identity is None:
            return None
        return self.validate_article({
            "id": int(identity.group(1)), "title": title.get_text(" ", strip=True),
            "body": str(body), "html_url": source,
            "updated_at": response.headers.get("Last-Modified", ""),
        })

    def crawl_articles_html(self, limit: int = 40) -> List[Dict[str, Any]]:
        if limit < 1:
            raise ValueError("limit must be positive")
        queue = [f"{self.page_url}/hc/en-us"]
        visited = set()
        articles: Dict[str, Dict[str, Any]] = {}
        failed = 0
        while queue and len(articles) < limit and len(visited) < 250:
            current = queue.pop(0)
            if current in visited:
                continue
            visited.add(current)
            if self.throttle_ms:
                time.sleep(self.throttle_ms / 1000)
            response = self._get_with_retry(current)
            if response is None:
                failed += 1
                continue
            article = self._article_from_html(response, current)
            if article is not None:
                articles.setdefault(str(article["id"]), article)
            soup = BeautifulSoup(response.text, "html.parser")
            for link in soup.find_all("a", href=True):
                candidate = self._canonical_url(link["href"], current)
                if candidate and candidate not in visited and candidate not in queue:
                    if "/articles/" in candidate:
                        queue.insert(0, candidate)
                    else:
                        queue.append(candidate)
        self.last_report = {
            "source": "html", "fetched": len(articles),
            "partial": failed > 0 or bool(queue and len(visited) >= 250),
            "exhausted": not queue, "limited": len(articles) >= limit,
            "failed_pages": failed, "pages": len(visited),
        }
        return list(articles.values())[:limit]

    def cache_raw_articles(self, articles: List[Dict[str, Any]], cache_dir: Path) -> None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        for article in articles:
            article_id = str(article.get("id") or "")
            if not article_id.isdigit():
                raise ValueError("Cannot cache an article without a numeric ID")
            (cache_dir / f"{article_id}.json").write_text(
                json.dumps(article, indent=2, ensure_ascii=False), encoding="utf-8"
            )

    @staticmethod
    def _retry_delay(value: str, attempt: int) -> float:
        try:
            return min(60.0, max(0.0, float(value)))
        except (ValueError, TypeError):
            try:
                return min(60.0, max(0.0, parsedate_to_datetime(value).timestamp() - time.time()))
            except (ValueError, TypeError, OverflowError):
                return min(60.0, 2.0 ** attempt)

    def _get_with_retry(self, url: str) -> Optional[requests.Response]:
        for attempt in range(self.max_retries):
            try:
                current = url
                response = None
                for _ in range(4):
                    response = self.session.get(current, timeout=15, allow_redirects=False)
                    if response.status_code not in (301, 302, 303, 307, 308):
                        break
                    location = response.headers.get("Location")
                    if not location:
                        return None
                    redirected = urljoin(current, location)
                    # Redirect only within the original origin. A crawler must
                    # not visit arbitrary sites or forward its source token.
                    if urlsplit(redirected)[:2] != urlsplit(url)[:2]:
                        return None
                    current = redirected
                if response.status_code == 200:
                    return response
                if response.status_code != 429 and response.status_code < 500:
                    return None
                delay = self._retry_delay(response.headers.get("Retry-After", ""), attempt)
            except requests.RequestException:
                logger.warning("Source request failed (attempt %s/%s)", attempt + 1, self.max_retries)
                delay = 2.0 ** attempt
            if attempt + 1 < self.max_retries:
                time.sleep(delay)
        return None

    def _make_request_with_retry(self, url: str) -> Optional[Dict[str, Any]]:
        response = self._get_with_retry(url)
        if response is None:
            return None
        try:
            payload = response.json()
        except ValueError:
            return None
        return payload if isinstance(payload, dict) else None
