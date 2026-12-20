"""Validate an article selection and export an ingestion-only evidence bundle."""

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List

from src.ingestion.normalizer import HtmlNormalizer
from src.ingestion.scraper import YOUTUBE_ARTICLE_ID, ZendeskScraper


@dataclass
class IngestionResult:
    articles: List[Dict[str, Any]]
    selected_ids: List[str]
    failed_ids: List[str]
    reports: List[Dict[str, Any]] = field(default_factory=list)
    minimum: int = 30

    @property
    def complete(self) -> bool:
        fetched = {str(article["id"]) for article in self.articles}
        return (
            len(fetched) >= self.minimum
            and YOUTUBE_ARTICLE_ID in fetched
            and not self.failed_ids
            and not any(
                report.get("partial", False) and not report.get("recovered", False)
                for report in self.reports
            )
            and set(self.selected_ids).issubset(fetched)
        )

    def summary(self) -> Dict[str, Any]:
        return {
            "status": "success" if self.complete else "partial",
            "fetched": len(self.articles), "minimum": self.minimum,
            "selected_article_ids": self.selected_ids,
            "failed_article_ids": self.failed_ids,
            "source_reports": self.reports,
            "scope": "selected corpus; not a full help-center snapshot",
        }


def collect_articles(
    scraper: ZendeskScraper, selected_ids: Iterable[str] = (), target: int = 35,
    discover_new: bool = False,
) -> IngestionResult:
    """Refetch previous IDs, keep the YouTube guide, then fill a small corpus."""
    if target < 30:
        raise ValueError("The assignment requires at least 30 articles.")
    selected = list(dict.fromkeys([str(value) for value in selected_ids] + [YOUTUBE_ARTICLE_ID]))
    if any(not value.isdigit() for value in selected):
        raise ValueError("Selected article IDs must be numeric.")
    articles: Dict[str, Dict[str, Any]] = {}
    failed = []
    reports = []
    for article_id in selected:
        article = scraper.fetch_article(article_id)
        validated = scraper.validate_article(article) if article is not None else None
        if validated is None or str(validated["id"]) != article_id:
            failed.append(article_id)
        else:
            articles[article_id] = validated
    if len(articles) < target or discover_new:
        discovered = scraper.fetch_articles_api(limit=target)
        reports.append(dict(scraper.last_report))
        if len(discovered) < target:
            # Merge fallback rather than discarding useful API pages.
            discovered += scraper.crawl_articles_html(limit=target)
            reports.append(dict(scraper.last_report))
            recovered_ids = {
                str(item["id"])
                for raw in discovered
                if (item := scraper.validate_article(raw)) is not None
            } | set(articles)
            if not reports[-1].get("partial", False) and len(recovered_ids) >= target:
                # Full selected-corpus coverage via HTML can recover an API
                # outage. Keep the original partial flag visible for auditing.
                reports[0]["recovered"] = True
        for raw in discovered:
            article = scraper.validate_article(raw)
            if article is not None:
                articles.setdefault(str(article["id"]), article)
            if len(articles) >= target and not discover_new:
                break
    # A second path may have recovered a selected article. Otherwise retain its
    # failed ID so a partial run can never reach the old destructive coordinator.
    failed = [article_id for article_id in failed if article_id not in articles]
    selected = list(dict.fromkeys(selected + list(articles)))
    return IngestionResult(list(articles.values()), selected, failed, reports)


def load_selection(path: Path) -> List[str]:
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid ingestion manifest; expected an object.")
    selected = data.get("selected_article_ids")
    if data.get("schema_version") != 1 or not isinstance(selected, list):
        raise ValueError("Invalid ingestion manifest; refusing to reset the selection.")
    if any(not isinstance(value, str) or not value.isdigit() for value in selected):
        raise ValueError("Invalid selected article IDs.")
    return list(dict.fromkeys(selected))


def export_bundle(
    result: IngestionResult, output_dir: Path, normalizer: HtmlNormalizer
) -> Path:
    """Write only ingestion output. Never load AI keys or modify sync_state.json."""
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path = output_dir / "last_attempt.json"
    attempt = result.summary()
    if result.complete:
        attempt["status"] = "exporting"
    report_path.write_text(
        json.dumps(attempt, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    if not result.complete:
        raise ValueError("Ingestion is incomplete; see last_attempt.json. No corpus checkpoint saved.")
    raw_dir = output_dir / "raw"
    markdown_dir = output_dir / "markdown"
    raw_dir.mkdir(exist_ok=True)
    markdown_dir.mkdir(exist_ok=True)
    entries = []
    for article in result.articles:
        filename = normalizer.article_filename(article)
        markdown = normalizer.normalize(article)
        (raw_dir / f"{article['id']}.json").write_text(
            json.dumps(article, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        (markdown_dir / filename).write_text(markdown, encoding="utf-8")
        entries.append({
            "id": str(article["id"]), "title": article["title"],
            "source_url": article["html_url"], "filename": filename,
        })
    manifest = {"schema_version": 1, **result.summary(), "articles": entries}
    path = output_dir / "manifest.json"
    # Same-directory replace prevents publishing a truncated selection manifest.
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)
    report_path.write_text(
        json.dumps(result.summary(), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return path
