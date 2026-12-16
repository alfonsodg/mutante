# Deployment

Mutante ships as a multi-stage Docker image running as a non-root user and is
published to GitHub Container Registry (GHCR) by
`.github/workflows/publish.yml` on every push to `main`, on `v*` tags and on
manual dispatch.

## Published images

| Image | Tags | Notes |
| --- | --- | --- |
| `ghcr.io/alfonsodg/mutante` | `0.2.0`, `commit SHA` | FastAPI app + web UI |
| `ghcr.io/alfonsodg/mutante-sandbox` | `0.2.0`, SHA | Python/pytest sandbox |

The app image can be pulled anonymously. Pull the sandbox image from a runner
logged in to GHCR if it is private.

## Live deployment

- URL: <https://mutante.apulab.info>
- Health check: <https://mutante.apulab.info/api/health>
- Host role: Sandbox/agent node (`ai1-aws`), Docker Engine + system Nginx
- Container: `mutante`, bound to `127.0.0.1:8037:8000` (loopback only)
- Volume: `mutante-data` mounted at `/app/data` (SQLite job history)
- TLS: Let's Encrypt certificate for `mutante.apulab.info`, auto-renewed
- DNS: Cloudflare A record `mutante.apulab.info` -> node IP, DNS-only
- Nginx template: `configs/nginx/mutante.apulab.info.conf`
- LLM: enabled on the live instance through `FIREWORKS_API_KEY` and
  `MUTANTE_LLM_ENABLED=1` in a mode-600 host env file
  (`~/.config/mutante.env`), passed with `--env-file`

### Update

```bash
docker pull ghcr.io/alfonsodg/mutante:<commit-sha>
docker rm -f mutante
docker run -d --name mutante --restart unless-stopped \
  -p 127.0.0.1:8037:8000 \
  -v mutante-data:/app/data \
  --env-file ~/.config/mutante.env \
  -e PORT=8000 -e HOST=0.0.0.0 \
  -e MUTANTE_DB_PATH=/app/data/mutante.db \
  -e MUTANTE_SANDBOX=local \
  -e MUTANTE_MAX_CONCURRENT_JOBS=2 \
  -e MUTANTE_RATE_LIMIT=30 \
  -e MUTANTE_RATE_LIMIT_PER_MINUTE=30 \
  -e MUTANTE_MAX_MUTANTS=20 \
  ghcr.io/alfonsodg/mutante:<commit-sha>
```

Then verify:

```bash
python3 scripts/smoke_test.py --base-url https://mutante.apulab.info
```

### Rollback

Re-run the update block with the previous `commit SHA` tag. The `mutante-data`
volume keeps job history across container replacements; remove the container
and volume only when tearing the demo down.

## Build and run locally

```bash
docker build -t mutante:0.2.0 .
docker run --rm -p 8000:8000 \
  -e MUTANTE_SANDBOX=local \
  mutante:0.2.0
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
  --image ghcr.io/alfonsodg/mutante:0.2.0 \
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

- Docker host: `docker rm -f mutante` and remove the `mutante-data` volume.
- Cloud Run: `gcloud run services delete mutante --region us-central1`.
- Local Compose: `docker compose down -v`.
