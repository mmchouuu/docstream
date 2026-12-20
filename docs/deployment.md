# Daily job: GitHub Actions

Workflow: [.github/workflows/daily-sync.yml](../.github/workflows/daily-sync.yml).
Runs at **01:17 Vietnam time daily** (18:17 UTC), and supports **Run workflow**.

## One-time setup

1. Publish the tested project/workflow to the default branch.
2. In repository **Settings → Secrets and variables → Actions**, set:
   - `AI_API_KEY`: Gemini API key, without quotes.
   - `DOCSTREAM_STATE_JSON`: the complete, clean `data/state/file_search.json` from the successful local sync. This is a checkpoint, not another API key.
3. Open **Actions → Daily support sync → Run workflow**. Run twice to verify checkpoint reuse.

The seed preserves the existing vector store. Later runs restore the latest valid checkpoint artifact, including checkpoints from failed sync runs; they do not reset to the initial secret. A missing checkpoint after a sync attempt stops the job to avoid stale state. For explicit recovery, refresh DOCSTREAM_STATE_JSON from a verified checkpoint and enter the failed run ID in recover_run_id when starting a new manual run. Scheduled runs cannot bypass this guard. Use a new **Run workflow**, rather than **Re-run jobs**, after fixing an error.

## What runs

Checkout → restore/seed state → build Docker → tests → one sync cycle → validate/save checkpoint and logs, including on failure. Only the default branch can sync; a concurrency group prevents overlapping jobs.

`runtime-data/` is bind-mounted at `/data`; the sync container uses the runner UID/GID so its private checkpoint remains readable by artifact steps. Checkpoints/logs are retained as Actions artifacts for 90 days. Artifacts require authenticated access; the public Actions run page also contains logs and summary counts. Retention expiry or a canceled run without a checkpoint requires restoring a known checkpoint before continuing. GitHub scheduled jobs can be delayed, and public-repo schedules can disable after inactivity.

## Local Docker

```sh
docker build -t docstream-sync .
docker run --rm --env-file .env -e DATA_DIR=/data --mount type=bind,source=/absolute/path/to/data,target=/data docstream-sync
```

Use plain, unquoted values in a Docker env file. Secrets and local data are excluded from the build context. Successful sync exits 0; missing credentials or sync failures exit nonzero.
