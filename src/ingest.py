"""Scrape and export Markdown only: python -m src.ingest --output data/p2."""

import argparse
import logging
import sys
from pathlib import Path

from src.ingestion.normalizer import HtmlNormalizer
from src.ingestion.pipeline import collect_articles, export_bundle, load_selection
from src.ingestion.scraper import ZendeskScraper


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("data/ingestion"))
    parser.add_argument("--target", type=int, default=35)
    parser.add_argument("--discover-new", action="store_true", help="Also discover new IDs after refetching the selection")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, stream=sys.stdout)
    try:
        # Public ingestion needs no .env and cannot activate remote AI uploads.
        scraper = ZendeskScraper(
            api_url="https://support.optisigns.com/api/v2/help_center",
            page_url="https://support.optisigns.com",
        )
        selected = load_selection(args.output / "manifest.json")
        result = collect_articles(scraper, selected, target=args.target, discover_new=args.discover_new)
        path = export_bundle(result, args.output, HtmlNormalizer())
        logging.info("Ingestion succeeded: %s articles; manifest=%s", len(result.articles), path)
        return 0
    except (ValueError, OSError) as error:
        logging.error("Ingestion failed: %s", error)
        return 1


if __name__ == "__main__":
    sys.exit(main())
