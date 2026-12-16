# Deployment

Mutante ships as a multi-stage Docker image running as a non-root user.

## Build and run locally

```bash
docker build -t mutante:local .
docker run --rm -p 8000:8000 \
  -e MUTANTE_SANDBOX=local \
  mutante:local
```

Or use Compose:

```bash
docker compose up --build
```

Verify with:

```bash
python3 scripts/smoke_test.py --base-url http://localhost:8000
```

## Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `PORT` | `8000` | HTTP port |
| `HOST` | `0.0.0.0` | Bind address |
| `MUTANTE_DB_PATH` | `data/mutante.db` | SQLite database path |
| `MUTANTE_SANDBOX` | `local` | `local` or `docker` |
| `MUTANTE_MAX_CONCURRENT_JOBS` | `2` | Worker pool size |
| `MUTANTE_RATE_LIMIT` | `20` | Burst per client (0 disables) |
| `MUTANTE_RATE_LIMIT_PER_MINUTE` | `20` | Refill rate |
| `MUTANTE_JOB_TTL_HOURS` | `72` | Completed job retention |
| `FIREWORKS_API_KEY` | unset | Enables LLM mutations when enabled |
| `MUTANTE_LLM_ENABLED` | `0` | Set to `1` to use LLM mutations |
| `MUTANTE_LLM_MODEL` | pinned default | Fireworks model id |
| `GITHUB_TOKEN` | unset | PR review and issue creation |

## Cloud Run example

```bash
gcloud run deploy mutante \
  --source . \
  --region us-central1 \
  --allow-unauthenticated \
  --port 8000 \
  --memory 1Gi \
  --cpu 1 \
  --timeout 300 \
  --set-env-vars MUTANTE_SANDBOX=local,MUTANTE_MAX_CONCURRENT_JOBS=1
```

## Security notes

- The default `local` sandbox does not isolate network access. For untrusted
  repositories run the service with `MUTANTE_SANDBOX=docker` and a Docker
  socket available to the container, or restrict the public instance to the
  sample repository.
- A public instance should keep conservative `MUTANTE_MAX_MUTANTS`,
  `MUTANTE_RATE_LIMIT` and `MUTANTE_MAX_REPO_MB` values.
- Never bake `FIREWORKS_API_KEY`, `GITHUB_TOKEN` or other secrets into the
  image; pass them at runtime.

## Rollback and teardown

- Cloud Run: `gcloud run services delete mutante --region us-central1`.
- Docker: stop the container and remove the `mutante-data` volume.
- Local Compose: `docker compose down -v`.
