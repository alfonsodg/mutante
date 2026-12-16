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
- Sandbox: `MUTANTE_SANDBOX=docker`, host Docker socket mounted with
  `--group-add <socket-gid>` (currently
  `987`), shared work dir `/work` mounted at the same path inside the app
  container with `TMPDIR=/work` so the Docker sandbox can bind-mount mutant
  copies. The app image includes `git`, Node.js and the Docker CLI.
- Sandbox image: built on the host from `Dockerfile.sandbox` (Python, pytest
  and Node.js), tagged `mutante-sandbox:0.2.0`.
- TLS: Let's Encrypt certificate for `mutante.apulab.info`, auto-renewed
- DNS: Cloudflare A record `mutante.apulab.info` -> node IP, DNS-only
- Nginx template: `configs/nginx/mutante.apulab.info.conf`
- LLM: enabled on the live instance through `FIREWORKS_API_KEY` and
  `MUTANTE_LLM_ENABLED=1` in a mode-600 host env file
  (`~/.config/mutante.env`), passed with `--env-file`

### Sandbox image on the host

Copy `Dockerfile.sandbox` to `~/mutante-sandbox/Dockerfile.sandbox` and run
`scripts/remote_setup_sandbox.sh`. It builds `mutante-sandbox:0.2.0`, prints
the Docker socket group id and creates `/work` owned by uid `10001`.

### Update

```bash
docker pull ghcr.io/alfonsodg/mutante:<commit-sha>
docker rm -f mutante
SOCKET_GID=$(stat -c "%g" /var/run/docker.sock)
docker run -d --name mutante --restart unless-stopped \
  -p 127.0.0.1:8037:8000 \
  -v mutante-data:/app/data \
  -v /work:/work \
  -v /var/run/docker.sock:/var/run/docker.sock \
  --group-add "$SOCKET_GID" \
  --env-file ~/.config/mutante.env \
  -e PORT=8000 -e HOST=0.0.0.0 \
  -e MUTANTE_DB_PATH=/app/data/mutante.db \
  -e MUTANTE_SANDBOX=docker \
  -e MUTANTE_SANDBOX_IMAGE=mutante-sandbox:0.2.0 \
  -e TMPDIR=/work \
  -e MUTANTE_MAX_CONCURRENT_JOBS=2 \
  -e MUTANTE_RATE_LIMIT=30 \
  -e MUTANTE_RATE_LIMIT_PER_MINUTE=30 \
  -e MUTANTE_MAX_MUTANTS=20 \
  ghcr.io/alfonsodg/mutante:<commit-sha>
```

Verify the backend with `curl -fsS http://127.0.0.1:8037/api/health` and
check `sandbox.backend` is `docker`.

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
| `MUTANTE_MAX_ACTIVE_PER_CLIENT` | `2` | Concurrent jobs per client |
| `MUTANTE_ALLOWED_ORIGINS` | unset | Extra allowed CORS origins |
| `MUTANTE_JOB_TTL_HOURS` | `72` | Completed job retention |
| `MUTANTE_TEMP_TTL_HOURS` | `24` | Stale temp workspace cleanup |
| `MUTANTE_WORKERS` | `2` | Parallel mutant workers (1-8) |
| `MUTANTE_CACHE` | `0` | Mutation outcome cache toggle |
| `MUTANTE_CACHE_PATH` | `data/mutation-cache.db` | Cache SQLite path |
| `MUTANTE_FLAKY_CHECK` | `0` | Re-check unmutated suite for flakiness |
| `MUTANTE_LOCALE` | `en` | Default report locale (`en`/`es`) |
| `MUTANTE_API_KEYS` | unset | Required `X-API-Key` values |
| `MUTANTE_QUOTA_DAILY` | `20` | Daily analyses per API key |
| `MUTANTE_ALLOW_PRIVATE` | `0` | Enable private repo allowlist |
| `MUTANTE_PRIVATE_REPOS` | unset | Allowed private slugs |
| `FIREWORKS_API_KEY` | unset | Enables LLM mutations when enabled |
| `MUTANTE_LLM_ENABLED` | `0` | Set to `1` to use LLM mutations |
| `MUTANTE_LLM_MODEL` | pinned default | Fireworks model id |
| `MUTANTE_LLM_MAX_CALLS` | `6` | Provider call budget per run |
| `MUTANTE_LLM_CACHE` | `1` | Cache LLM mutation proposals |
| `MUTANTE_LLM_TEST_ATTEMPTS` | `3` | Refinement attempts per test |
| `GITHUB_TOKEN` | unset | PR review, status and private clone |
| `GITHUB_WEBHOOK_SECRET` | unset | HMAC secret for PR webhook |
| `MUTANTE_STATUS_MIN_SCORE` | `70` | Green commit-status threshold |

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
