# Runbook

## Start locally

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open <http://localhost:8000> or run:

```bash
python3 scripts/smoke_test.py --base-url http://localhost:8000
```

## Reset state

The SQLite database defaults to `data/mutante.db`. To reset, stop the server
and remove that file. Override the location with `MUTANTE_DB_PATH`.

## Common errors

| Symptom | Cause | Fix |
| --- | --- | --- |
| Could not clone repository | Private repo or network | Use a public URL |
| Baseline tests are failing | Repo suite is red | Fix tests or use the sample |
| Baseline timed out | Suite is slow | Raise `MUTANTE_BASELINE_TIMEOUT` |
| Docker sandbox requested | Docker missing | Install Docker or use local |
| 429 Too Many Requests | Rate limit hit | Wait or raise `MUTANTE_RATE_LIMIT` |
| Job interrupted by restart | Server restarted mid-run | Re-run the analysis |

## Demo verification

1. Click **Try the sample repo**.
2. Confirm 12 mutants, 7 killed, 5 survived and a score of 58%.
3. Open the `days > 30` -> `days >= 30` survivor.
4. Confirm the diff and the verified killing test are shown.
5. Download Markdown, JSON and the killing tests file.

## Cleanup

- Temporary analysis directories are removed when a job finishes.
- Remove `data/` only when you want to clear job history.
- For Docker deployments, delete the service/volume using the commands in
  `docs/DEPLOYMENT.md`.
