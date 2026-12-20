# DocStream

Python 3.12 scraper and Gemini File Search assistant for OptiSigns support docs.

**Setup & local run:** copy `.env.sample` to `.env` and set `AI_API_KEY` (or `API_KEY`). Gemini quota/billing applies.

```sh
python -m pip install -r requirements.txt
python -m src.main       # scrape ≥30 articles, normalize Markdown, sync delta
python -m src.test_chat  # chat with the indexed knowledge base
```

**Docker:** create `data/`, replace the mount source with its absolute path, then run once:

```sh
docker build -t docstream .
docker run --rm --env-file .env -e DATA_DIR=/data --mount type=bind,source=/absolute/path/to/data,target=/data docstream
```

**Indexing & delta:** Python uploads Markdown into a persistent Gemini File Search store and waits for ACTIVE documents. Content/title/URL hashes detect changes; unchanged files are skipped. Replacements are indexed before old documents are retired. Preserve `data/state/file_search.json` between runs; `DATA_DIR` selects the data root. Failures exit nonzero.

**Chunking:** Gemini-managed whitespace chunks, maximum 200 words with 20-word overlap. Logs report added/updated/skipped/failed and successfully indexed files. Exact internal embedded-chunk totals remain `unknown`, an outstanding assignment limitation.

**Daily job:** GitHub Actions at 01:17 Vietnam time (18:17 UTC). [Verified logs](https://github.com/mmchouuu/docstream/actions/runs/50600175664): 0 added, 0 updated, 36 skipped, 0 failed; checkpoint restored across runners. [Setup/recovery](docs/deployment.md). Verification runs were manual; cron is configured.

**Validation:** `python -m unittest discover -s tests -v` — 76 tests passed.

**Sample answer:** `How do I add a YouTube video?`

![OptiBot answering the YouTube question with its source article](images/ai-studio-youtube.png)

[Evidence notes](docs/submission.md): owner reports AI Studio capture; platform configuration remains unverified. Trial/OptiBot warm-up and actual focused hours remain unconfirmed as completed.
