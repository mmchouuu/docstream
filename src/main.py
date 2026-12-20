"""Run one scrape/export/delta-sync cycle; deployment scheduling belongs to P5."""

import logging
import os
import sys

from dotenv import load_dotenv

from src.ai_integration.client import AIClient, AIError
from src.ai_integration.knowledge import data_directory, index_manifest, read_knowledge
from src.ingestion.normalizer import HtmlNormalizer
from src.ingestion.pipeline import collect_articles, export_bundle, load_selection
from src.ingestion.scraper import ZendeskScraper

logger = logging.getLogger("docstream")


def main() -> None:
    load_dotenv()
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), stream=sys.stdout)
    try:
        data_dir = data_directory()
        ingestion_dir = data_dir / "ingestion"
        key = os.getenv("AI_API_KEY") or os.getenv("API_KEY")
        if not key:
            raise ValueError("AI_API_KEY is required for sync; use src.ingest for local-only export.")
        state_path = data_dir / "state/file_search.json"
        history = read_knowledge(state_path)
        selected_ids = list(dict.fromkeys(
            load_selection(ingestion_dir / "manifest.json") + list(history["articles"])
        ))
        page_url = os.getenv("HELP_CENTER_PAGE_URL", "https://support.optisigns.com")
        scraper = ZendeskScraper(
            api_url=os.getenv("HELP_CENTER_API_URL", page_url + "/api/v2/help_center"),
            page_url=page_url, token=os.getenv("HELP_CENTER_TOKEN"),
            throttle_ms=int(os.getenv("SYNC_THROTTLE_MS", "500")),
            max_retries=int(os.getenv("MAX_CONNECTION_RETRIES", "3")),
        )
        normalizer = HtmlNormalizer(base_page_url=page_url)
        ingestion = collect_articles(scraper, selected_ids, target=35, discover_new=True)
        manifest = export_bundle(ingestion, ingestion_dir, normalizer)
        index_manifest(AIClient(key), manifest, state_path)
    except (AIError, ValueError, KeyError, TypeError, OSError) as error:
        logger.error("Synchronization failed: %s", error)
        sys.exit(1)


if __name__ == "__main__":
    main()
