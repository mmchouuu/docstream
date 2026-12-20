# DocStream

Python 3.12 scraper and Gemini File Search assistant for OptiSigns support articles.

Copy `.env.sample` to `.env`, set `AI_API_KEY` (or `API_KEY`), then run:

```sh
python -m pip install -r requirements.txt
python -m src.main       # scrape, discover, and index only new/changed articles
python -m src.test_chat  # ask: How do I add a YouTube video?
python -m unittest discover -s tests -v
```

`src.main` creates/reuses a File Search store and waits for ACTIVE documents. Local-only Markdown export: `python -m src.ingest --output data/ingestion`. Optional UI: `python -m streamlit run src/app.py`. Gemini indexing/query quota and billing apply.

**Docker:** build and run once; create `data/` first and replace the mount source with its absolute path:

```sh
docker build -t docstream .
docker run --rm --env-file .env -e DATA_DIR=/data --mount type=bind,source=/absolute/path/to/data,target=/data docstream
```

**Delta/state:** 36 indexed articles in the verified deployment. Hashes cover title, source URL and Markdown; timestamps do not trigger uploads. Replacements become ACTIVE before old documents are retired. Preserve `data/state/file_search.json` between runs; `DATA_DIR` selects its root. Errors exit nonzero.

**Chunking/metrics:** Gemini manages whitespace chunks, maximum 200 words and 20-word overlap. Logs report added/updated/skipped/failed and successfully indexed files. Exact internal embedded-chunk totals are unavailable in the documented Document resource and remain `unknown`; this assignment requirement is still incomplete.

**Daily job:** 01:17 Vietnam time (18:17 UTC). [Verified run/logs](https://github.com/mmchouuu/docstream/actions/runs/50600175664): 76 tests pass; 0 added, 0 updated, 36 skipped, 0 failed, with checkpoint restored from the previous run. [Deployment/recovery](docs/deployment.md) explains the two Actions secrets and 90-day checkpoint retention. Cron is configured; verification runs were manual.

**Screenshot/submission:** AI Studio evidence is pending; [capture checklist](docs/submission.md). Existing CLI/Streamlit images are historical, not the required platform screenshot. Trial/OptiBot warm-up is not yet completed; total working time is unconfirmed.
