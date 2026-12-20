# DocStream

Python 3.12 recommended. Copy `.env.sample` to `.env` and set `AI_API_KEY` (or `API_KEY`). Gemini quota/billing applies.

```sh
python -m pip install -r requirements.txt
python -m src.main  # one scrape + discovery + delta sync cycle; API key required
python -m src.ingest --output data/ingestion
python -m src.load_knowledge --manifest data/ingestion/manifest.json
python -m src.test_chat
# Existing optional web UI:
python -m streamlit run src/app.py
```

The loader creates/reuses a Gemini File Search store, uploads Markdown by API and waits for ACTIVE documents. IDs are saved in `data/state/file_search.json`, separate from legacy state. Optional `FILE_SEARCH_STORE_NAME` selects an existing store.

**Chunking:** managed whitespace chunks, maximum 200 words with 20-word overlap. Logs count indexed/skipped files. The Document API does not expose exact internal chunk totals; these are recorded as unknown. The assignment's exact chunk-count evidence remains pending.

**Sanity check:**
```sh
python -m src.load_knowledge --manifest data/ingestion/manifest.json --question "How do I add a YouTube video?"
```
The response is saved beside the manifest as `assistant_response.json`. Chat uses retrieval, the verbatim system prompt and verified source URLs.

**Tests:** `python -m unittest discover -s tests -v`.

**Delta/state:** title, URL and Markdown content hashes detect changes; timestamps alone do not trigger uploads. Replacement waits for an ACTIVE new document and checkpoints it before retiring the old one. Atomic JSON checkpoints and an import journal support retries. `DATA_DIR` selects the data root; preserve/mount it between container runs. P3 state is backed up as `file_search.v1.bak` on migration. Logs include added/updated/skipped/failed; missing API credentials make the sync fail.

**Daily job:** GitHub Actions at 01:17 Vietnam time; Docker runs once with a persisted checkpoint. See [deployment setup](docs/deployment.md) and [daily job runs/logs](https://github.com/mmchouuu/docstream/actions/workflows/daily-sync.yml). Actions secrets: `AI_API_KEY` and the initial checkpoint `DOCSTREAM_STATE_JSON`.

**Remaining:** P6 AI Studio/Playground screenshot and final evidence, plus the exact internal chunk-count limitation above.
