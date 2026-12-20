"""Contract checks for complete selections and ingestion-only exports."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.ingestion.normalizer import HtmlNormalizer
from src.ingestion.pipeline import collect_articles, export_bundle, load_selection
from src.ingestion.scraper import YOUTUBE_ARTICLE_ID, ZendeskScraper


def article(article_id: str) -> dict:
    return {
        "id": int(article_id), "title": "Video guide" if article_id == YOUTUBE_ARTICLE_ID else "Shared title",
        "body": "<h2>Steps</h2><p>Add video URL and save.</p>",
        "html_url": f"https://support.optisigns.com/hc/en-us/articles/{article_id}",
    }


class TestIngestionPipeline(unittest.TestCase):
    def setUp(self) -> None:
        self.scraper = ZendeskScraper(
            "https://support.optisigns.com/api/v2/help_center",
            "https://support.optisigns.com", throttle_ms=0, max_retries=1,
        )
        self.normalizer = HtmlNormalizer()
        self.selection = [YOUTUBE_ARTICLE_ID] + [str(value) for value in range(1, 35)]

    def test_export_has_35_unique_files_and_reuses_selection(self) -> None:
        with patch.object(self.scraper, "fetch_article", side_effect=article), \
             patch.object(self.scraper, "fetch_articles_api") as discover:
            result = collect_articles(self.scraper, self.selection)
        self.assertTrue(result.complete)
        discover.assert_not_called()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest_path = export_bundle(result, root, self.normalizer)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(len(list((root / "markdown").glob("*.md"))), 35)
            self.assertEqual(len({entry["filename"] for entry in manifest["articles"]}), 35)
            self.assertEqual(set(load_selection(manifest_path)), set(self.selection))
            self.assertFalse((root / "state" / "sync_state.json").exists())
            sample = root / "markdown" / self.normalizer.article_filename(article(YOUTUBE_ARTICLE_ID))
            self.assertIn("Article URL:", sample.read_text(encoding="utf-8"))

    def test_missing_selected_article_prevents_checkpoint_overwrite(self) -> None:
        with patch.object(self.scraper, "fetch_article", side_effect=article):
            complete = collect_articles(self.scraper, self.selection)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = export_bundle(complete, root, self.normalizer)
            checkpoint = path.read_bytes()
            with patch.object(
                self.scraper, "fetch_article",
                side_effect=lambda value: None if value == "2" else article(value),
            ), patch.object(self.scraper, "fetch_articles_api", return_value=[]), \
                 patch.object(self.scraper, "crawl_articles_html", return_value=[]):
                incomplete = collect_articles(self.scraper, self.selection)
            self.assertFalse(incomplete.complete)
            self.assertEqual(incomplete.failed_ids, ["2"])
            with self.assertRaisesRegex(ValueError, "incomplete"):
                export_bundle(incomplete, root, self.normalizer)
            self.assertEqual(path.read_bytes(), checkpoint)
            self.assertEqual(
                json.loads((root / "last_attempt.json").read_text())["status"], "partial"
            )

    def test_partial_page_is_not_disguised_by_enough_results(self) -> None:
        corpus = [article(str(value)) for value in range(1, 35)]
        self.scraper.last_report = {"partial": True}
        with patch.object(self.scraper, "fetch_article", side_effect=article), \
             patch.object(self.scraper, "fetch_articles_api", return_value=corpus), \
             patch.object(self.scraper, "crawl_articles_html", return_value=[]):
            result = collect_articles(self.scraper)
        self.assertGreaterEqual(len(result.articles), 30)
        self.assertFalse(result.complete)

    def test_fallback_merges_and_deduplicates_api_results(self) -> None:
        self.scraper.last_report = {"partial": False}
        with patch.object(self.scraper, "fetch_article", side_effect=article), \
             patch.object(self.scraper, "fetch_articles_api",
                          return_value=[article(str(value)) for value in range(1, 20)]), \
             patch.object(self.scraper, "crawl_articles_html",
                          return_value=[article(str(value)) for value in range(10, 40)]):
            result = collect_articles(self.scraper)
        self.assertTrue(result.complete)
        self.assertEqual(len(result.articles), 35)

    def test_too_few_articles_or_missing_youtube_cannot_succeed(self) -> None:
        with patch.object(self.scraper, "fetch_article", return_value=None), \
             patch.object(self.scraper, "fetch_articles_api", return_value=[article("1")]), \
             patch.object(self.scraper, "crawl_articles_html", return_value=[]):
            result = collect_articles(self.scraper)
        self.assertFalse(result.complete)
        self.assertIn(YOUTUBE_ARTICLE_ID, result.failed_ids)
        with self.assertRaises(ValueError):
            collect_articles(self.scraper, target=29)

    def test_full_html_fallback_can_recover_api_failure(self) -> None:
        def failed_api(limit):
            self.scraper.last_report = {"source": "api", "partial": True}
            return []

        def successful_html(limit):
            self.scraper.last_report = {"source": "html", "partial": False}
            return [article(str(value)) for value in range(1, 36)]

        with patch.object(self.scraper, "fetch_article", side_effect=article), \
             patch.object(self.scraper, "fetch_articles_api", side_effect=failed_api), \
             patch.object(self.scraper, "crawl_articles_html", side_effect=successful_html):
            result = collect_articles(self.scraper)
        self.assertTrue(result.complete)
        self.assertTrue(result.reports[0]["partial"])
        self.assertTrue(result.reports[0]["recovered"])

    def test_corrupt_selection_is_not_silently_reset(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "manifest.json"
            path.write_text('{"schema_version":1,"selected_article_ids":["../oops"]}')
            with self.assertRaises(ValueError):
                load_selection(path)

            path.write_text("bad json")
            with self.assertRaises(ValueError):
                load_selection(path)
            path.write_text("[]")
            with self.assertRaises(ValueError):
                load_selection(path)

    def test_daily_discovery_adds_new_ids_without_dropping_old_selection(self) -> None:
        self.scraper.last_report = {"partial": False}
        discovered = [article(str(value)) for value in range(10, 45)]
        with patch.object(self.scraper, "fetch_article", side_effect=article), \
             patch.object(self.scraper, "fetch_articles_api", return_value=discovered):
            result = collect_articles(self.scraper, self.selection, discover_new=True)
        self.assertTrue(result.complete)
        fetched = {str(item["id"]) for item in result.articles}
        self.assertTrue(set(self.selection).issubset(fetched))
        self.assertIn("44", fetched)

    @patch("src.main.AIClient")
    @patch("src.main.collect_articles")
    @patch("src.main.load_selection", return_value=[])
    def test_main_rejects_incomplete_ingestion_before_ai(
        self, selected, collect, ai_client
    ) -> None:
        from src.main import main
        with patch("src.main.export_bundle", side_effect=ValueError("incomplete")), \
             patch("src.main.load_dotenv"), \
             patch("src.main.read_knowledge", return_value={"articles": {}}), \
             patch.dict(os.environ, {"AI_API_KEY": "test-key"}):
            with self.assertRaises(SystemExit) as error:
                main()
        self.assertEqual(error.exception.code, 1)
        ai_client.assert_not_called()

    def test_main_missing_key_fails_before_network_or_upload(self) -> None:
        from src.main import main
        with patch("src.main.load_dotenv"), patch.dict(os.environ, {}, clear=True), \
             patch("src.main.collect_articles") as collect:
            with self.assertRaises(SystemExit) as error:
                main()
        self.assertEqual(error.exception.code, 1)
        collect.assert_not_called()
