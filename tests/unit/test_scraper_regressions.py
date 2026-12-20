"""Scraper contract: valid articles, partial results and bounded same-site crawl."""

import unittest
from unittest.mock import Mock, patch

import requests

from src.ingestion.scraper import ZendeskScraper


def article(value: int) -> dict:
    return {"id": value, "title": f"Article {value}", "body": "<p>Real content</p>"}


def response(payload=None, text: str = "", status: int = 200):
    result = Mock()
    result.status_code = status
    result.headers = {}
    result.text = text
    result.json.return_value = payload
    return result


class TestScraperRegressions(unittest.TestCase):
    def setUp(self) -> None:
        self.scraper = ZendeskScraper(
            "https://example.com/api/v2/help_center", "https://example.com",
            throttle_ms=0, max_retries=1,
        )

    def test_overlapping_pages_do_not_satisfy_limit_with_duplicates(self) -> None:
        second = "https://example.com/api/v2/help_center/en-us/articles.json?page=2"
        with patch.object(self.scraper.session, "get", side_effect=[
            response({"articles": [article(1), article(1)], "next_page": second}),
            response({"articles": [article(1), article(2), article(3)]}),
        ]) as get:
            articles = self.scraper.fetch_articles_api(limit=3)
        self.assertEqual([item["id"] for item in articles], [1, 2, 3])
        self.assertEqual(get.call_count, 2)

    def test_failed_second_page_marks_partial_and_keeps_first_page(self) -> None:
        with patch.object(self.scraper.session, "get", side_effect=[
            response({"articles": [article(1)], "next_page": "?page=2"}),
            requests.Timeout("do not log details"),
        ]):
            articles = self.scraper.fetch_articles_api()
        self.assertEqual(len(articles), 1)
        self.assertTrue(self.scraper.last_report["partial"])

    def test_pagination_loop_and_foreign_host_are_bounded(self) -> None:
        for following in (
            "https://example.com/api/v2/help_center/en-us/articles.json",
            "https://evil.example/api/page2",
        ):
            with self.subTest(following=following), patch.object(
                self.scraper.session, "get",
                return_value=response({"articles": [article(1)], "next_page": following}),
            ) as get:
                self.scraper.fetch_articles_api()
                self.assertTrue(self.scraper.last_report["partial"])
                self.assertEqual(get.call_count, 1)

    def test_invalid_body_title_or_id_are_not_counted(self) -> None:
        payload = {"articles": [
            {"id": 1, "title": "", "body": "<p>text</p>"},
            {"id": 2, "title": "Script", "body": "<script>text</script>"},
            {"id": "../escape", "title": "Unsafe", "body": "text"},
            {**article(3), "html_url": "https://evil.example/hc/en-us/articles/3"},
            article(4),
        ]}
        with patch.object(self.scraper.session, "get", return_value=response(payload)):
            articles = self.scraper.fetch_articles_api()
        self.assertEqual([item["id"] for item in articles], [4])
        self.assertEqual(self.scraper.last_report["invalid"], 4)

    def test_truncating_last_page_does_not_claim_exhaustive_snapshot(self) -> None:
        with patch.object(
            self.scraper.session, "get",
            return_value=response({"articles": [article(value) for value in range(1, 101)]}),
        ):
            articles = self.scraper.fetch_articles_api(limit=35)
        self.assertEqual(len(articles), 35)
        self.assertTrue(self.scraper.last_report["limited"])
        self.assertFalse(self.scraper.last_report["exhausted"])

    def test_html_crawl_keeps_numeric_identity_and_never_follows_foreign_link(self) -> None:
        homepage = response(text=(
            '<a href="/hc/en-us/articles/123-Guide?tracking=1#start">Guide</a>'
            '<a href="https://evil.example/hc/en-us/articles/444">Foreign</a>'
        ))
        guide = response(text=(
            '<h1 class="article-title">Guide</h1><div class="article-body">'
            '<h2>Heading</h2><p>Body</p></div>'
        ))
        with patch.object(self.scraper.session, "get", side_effect=[homepage, guide]) as get:
            articles = self.scraper.crawl_articles_html(limit=1)
        self.assertEqual(articles[0]["id"], 123)
        self.assertEqual(articles[0]["updated_at"], "")
        self.assertEqual(articles[0]["slug"], "article-123-guide")
        self.assertEqual(get.call_count, 2)
        self.assertNotIn("evil", str(get.call_args_list))

    def test_invalid_json_is_not_success(self) -> None:
        result = response()
        result.json.side_effect = ValueError("Invalid JSON")
        with patch.object(self.scraper.session, "get", return_value=result):
            self.assertEqual(self.scraper.fetch_articles_api(), [])
        self.assertTrue(self.scraper.last_report["partial"])

    def test_same_origin_redirect_is_followed_but_foreign_redirect_is_not(self) -> None:
        for location, expected_calls in (("/hc/en-us/articles/1-Guide", 2),
                                         ("https://evil.example/guide", 1)):
            redirect = response(status=302)
            redirect.headers = {"Location": location}
            with self.subTest(location=location), patch.object(
                self.scraper.session, "get", side_effect=[redirect, response(text="ok")]
            ) as get:
                result = self.scraper._get_with_retry("https://example.com/hc/en-us/articles/1")
                self.assertEqual(get.call_count, expected_calls)
                self.assertEqual(result is not None, expected_calls == 2)
