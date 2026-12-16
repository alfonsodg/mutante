# Mutante

**Paste a Python or JS repo. See which bugs your tests don't catch.**

Mutante is a zero-config mutation testing agent for public GitHub repositories.
It clones a repo, runs the baseline test suite, injects realistic bugs, runs the
suite against every mutant in an isolated copy, and returns an actionable report:

- **Mutation score**, verdict and per-operator statistics.
- **Surviving mutants** with `file:line`, a unified diff, and a plain-language
  explanation plus equivalent-mutant hints.
- **Verified killing tests**: deterministic synthesis covers Python AST
  operators and JavaScript/TypeScript mutants (using existing call templates
  and boundary inference), with generated tests that pass on the original and
  fail on the mutant, exportable as runnable pytest or `node:test` files.
- **Automatic dependencies**: installs missing Python requirements
  (`requirements.txt` / `pyproject.toml`) and npm packages before the baseline
  run, with safe flags and a warning-only failure mode.
- **Optional Fireworks/Nexus LLM mutants** with rationale and LLM explanations.
- **Iterated verified killing tests**: LLM-suggested tests are verified and
  refined using failure feedback until they pass on the original and fail on
  the mutant, with a call budget and proposal cache.
- **Separate outcomes**: killed, survived, timeout and error, with a score
  that excludes runner errors; flaky baselines are detected and retried.
- **Incremental PR mode**: mutate only lines changed relative to a git ref,
  wired into the CLI (`--changed-since`) and the GitHub Action.
- **Run comparison and history**: executive summary, score delta against the
  previous run for the same repo, fixed and new survivors, `/api/history`.
- **Automation**: GitHub PR webhook, commit status checks, SVG score badge,
  localised Spanish UI and Markdown report, API-key quotas and optional
  private-repo allowlist.
- **GitHub PR previews**, CLI, GitHub Action, Docker sandbox and public deploy.

Built for the **Fireworks Ultra-fast Buildathon** (Indie track) using
**Fireworks Nexus** with Nexus Auto.

**Live demo:** <https://mutante.apulab.info>

**Container image:** `ghcr.io/alfonsodg/mutante:0.2.0` (GitHub Container
Registry, published by GitHub Actions).

## Quickstart

Requirements: Python 3.11+ and `git` (Node 18+ for JavaScript repos).

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Open <http://localhost:8000> (or the live demo above), paste a public GitHub
URL, or click **Try the sample repo**.

Run the published image instead of a local virtualenv:

```bash
docker run --rm -p 8000:8000 ghcr.io/alfonsodg/mutante:0.2.0
```

Run the project's own tests:

```bash
python3 -m pytest -q
```

Run the UI checks (Playwright, desktop/tablet/mobile):

```bash
python3 scripts/ui_check.py
```

## How it works

1. **Ingest** — validates a public `github.com` URL, shallow-clones it with
   submodules/LFS disabled, and enforces repository size and file limits.
2. **Detect & baseline** — auto-detects Python (`pytest`) or JavaScript/TypeScript
   (`node --test`, Jest or Vitest). Missing Python or npm dependencies are
   installed into a repo-local directory first (`MUTANTE_INSTALL_DEPS`,
   default on); install failures warn and let the baseline report the error.
   A red or timed-out baseline stops the run.
3. **Mutate** — generates single-edit mutants with these Python AST operators:
   - comparison boundaries: `>` <-> `>=`, `<` <-> `<=`, `==` <-> `!=`,
     `in` <-> `not in`, `is` <-> `is not`
   - boolean logic: `and` <-> `or`
   - arithmetic: `+` <-> `-`, `*` <-> `/`, augmented `+=` <-> `-=`
   - constants: booleans, `0` <-> `1`, numbers `n` -> `n + 1`, strings -> `""`
   - negation removal, condition negation, `break`/`continue` swap
   - conditional expression branch swap (`a if c else b` -> `b if c else a`)
   - exception swallowing (`except` body -> `pass`)
   - call swap: `min`/`max`, `any`/`all`
   - return value removal (`return value` -> `return None`)

   JavaScript/TypeScript mutations cover comparisons, boolean/arithmetic
   operators, boolean/numeric/string constants, negation, return values and
   `Math.max`/`Math.min` or `Math.floor`/`Math.ceil` call swaps.

   Optional `MUTANTE_OPERATORS` / `--operators` allowlists operators, and
   coverage-guided selection restricts mutants to executed lines. The default
   cap is **20 mutants** (`MUTANTE_MAX_MUTANTS`), selected round-robin across
   operators.
4. **Run** — each mutant is applied to its own temporary copy and tested under a
   per-mutant timeout (`MUTANTE_TIMEOUT`, default 10s), up to 2 in parallel
   (`MUTANTE_WORKERS`, configurable 1-8). Test failure = **killed**, passing =
   **survived**, timeout = **timeout**, runner errors = **error**. Score is
   `killed / (total - errors)`; timeouts count as valid but not killed. A
   failed baseline is retried once; a pass on retry flags a flaky suite.
5. **Synthesize & report** — survivors are enriched with explanations,
   equivalent-mutant hints and verified killing tests. Python and JavaScript
   survivors are probed on both original and mutated copies before a test is
   marked `test_verified`. Markdown, JSON and test exports are available,
   including an executive summary and comparison with the previous run.

## Sample repos

- `samples/mutante-demo/`: pricing library with happy-path tests only.
  Public mirror: <https://github.com/alfonsodg/mutante-demo>
- `samples/mutante-demo-js/`: Node pricing module tested with `node --test`.
- `samples/mutante-ledger/`: ledger helpers with fee, payment-split and refund
  boundaries, plus a deliberately thin test suite.

On the Python sample, Mutante reports a low mutation score and flags the
untested boundary `days > 30` -> `days >= 30` (day 30 is never checked), along
with a verified killing test.

## Fireworks/Nexus LLM mutation operator

Set `FIREWORKS_API_KEY` and `MUTANTE_LLM_ENABLED=1` to add LLM-proposed realistic
bugs and LLM explanations for survivors. The client uses the Fireworks
OpenAI-compatible chat completions endpoint with strict validation:

- proposals must target files inside the repo and not test files;
- patches must be unique and parse with `ast.parse`;
- duplicates of AST mutants are removed;
- invalid JSON, timeouts or provider errors fall back to AST-only with a
  non-fatal warning in the report.

Model and timeout are configurable via `MUTANTE_LLM_MODEL` and
`MUTANTE_LLM_TIMEOUT`. `MUTANTE_LLM_MAX_CALLS` caps provider calls per run and
`MUTANTE_LLM_CACHE=1` caches proposals by model and repo content hash. Secrets
are never logged or returned.

## Sandbox

Two execution backends are available (`MUTANTE_SANDBOX=local|docker`):

- **local** (default): fresh temp copy per mutant, process-group timeout,
  best-effort `rlimit` CPU/file/memory limits for Python. Network is not
  isolated; use for trusted repos or local demos.
- **docker**: ephemeral container with `--network none`, memory/CPU/PID limits,
  read-only root, `no-new-privileges` and non-root user. Build the sandbox image
  with `docker build -f Dockerfile.sandbox -t mutante-sandbox:0.2.0 .`. The
  app image bundles `git`, Node.js and the Docker CLI so it can clone public
  repositories and drive the Docker sandbox. The live instance at
  <https://mutante.apulab.info> runs with the Docker sandbox enabled.

Dependency bootstrap runs before the sandbox step with a sanitized environment,
a bounded timeout, pip `--only-binary=:all:` (no source builds) and npm
`--ignore-scripts`. Installed trees are hardlinked or copied into mutant
checkouts so tests see them without paying a full copy per mutant. Disable it
with `MUTANTE_INSTALL_DEPS=0` or `--no-install-deps`.

## CLI and GitHub Action

```bash
python3 -m app.cli analyze https://github.com/alfonsodg/mutante-demo \
  --format md --output report.md --min-score 70 --max-mutants 20
python3 -m app.cli analyze . --changed-since origin/main --locale es --workers 4
```

Or install the console script:

```bash
pip install -e .
mutante analyze samples/mutante-demo --format text --no-synth
```

Exit codes: `0` success/gate met, `2` score below `--min-score`, `1` error.
`action.yml` and `examples/mutante.yml` provide a reusable GitHub Action that
installs Mutante from the action path, writes the report to the job summary
(default `mutante-report.md`, configurable with `output`), exposes
`score`/`report_path` outputs and supports a score gate. On pull requests it
automatically passes `--changed-since` with the base ref unless
`incremental: false` is set; use
`actions/checkout` with `fetch-depth: 0` so the base ref is available. See
`docs/DEPLOYMENT.md` for the container image.

## API

| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/api/analyze` | Start a job from `url` or `sample` |
| `GET` | `/api/jobs` | List recent jobs with summaries |
| `GET` | `/api/jobs/{id}` | Poll status, progress, result or error |
| `POST` | `/api/jobs/{id}/cancel` | Cancel a queued or running job |
| `GET` | `/api/jobs/{id}/events` | SSE progress stream |
| `GET` | `/api/jobs/{id}/killing-tests` | Download verified tests |
| `GET` | `/api/jobs/{id}/markdown` | Localised Markdown report |
| `GET` | `/api/badge/{id}.svg` | SVG mutation-score badge |
| `GET` | `/api/history` | Score trend history (`repo` filter) |
| `POST` | `/api/github/pr-review` | Dry-run or post a PR review |
| `POST` | `/api/webhooks/github` | Signed GitHub PR webhook |
| `GET` | `/api/health` | Health, version, sandbox and queue stats |
| `GET` | `/` | Web UI |

`/api/analyze` accepts optional `max_mutants` (1-40), `timeout_per_mutant`
(1-60), `operators`, `use_coverage`, `synth`, `sandbox`, `workers` (1-8),
`locale` (`en`/`es`) and `install_deps`. Jobs are stored in SQLite
(`MUTANTE_DB_PATH`) and survive
restarts. Completed jobs expire after `MUTANTE_JOB_TTL_HOURS`. Analysis requests
are rate limited per client (`MUTANTE_RATE_LIMIT`, `0` disables) and capped per
client by `MUTANTE_MAX_ACTIVE_PER_CLIENT`. Responses include security headers
(CSP, `X-Content-Type-Options`, `X-Frame-Options`, referrer and permissions
policies); cross-origin state-changing requests are rejected unless listed in
`MUTANTE_ALLOWED_ORIGINS`. When `MUTANTE_API_KEYS` is set, clients must send
`X-API-Key` and each key gets `MUTANTE_QUOTA_DAILY` analyses per day.

## GitHub PR integration

`POST /api/github/pr-review` accepts `job_id`, a PR reference such as
`owner/repo#123` or a pull URL, and `dry_run` (default `true`). With
`dry_run=false` and a server-side `GITHUB_TOKEN`, it posts inline review
comments on changed lines for matched survivors, groups the rest in the review
summary, skips duplicates using a hidden marker, and can create an issue with
the Markdown report. Required token scope: `pull_requests: write`,
`statuses: write` and `issues: write` when creating issues.

### Automatic webhook, status checks and badge

Set `GITHUB_WEBHOOK_SECRET` and point a GitHub repository webhook at
`POST /api/webhooks/github` with the `pull_request` event and
`application/json` content type. Mutante verifies `X-Hub-Signature-256`,
queues an analysis for opened/synchronized/reopened PRs, checks out the PR
head via `refs/pull/<n>/head`, ignores draft PRs and duplicate delivery ids,
posts a `pending` status and then `success`/`failure` based on
`MUTANTE_STATUS_MIN_SCORE` (default 70). Set `MUTANTE_WEBHOOK_COMMENT=1` to
also post the PR review comment, and `MUTANTE_PUBLIC_URL` for the status
target link. Each completed
job exposes an SVG badge at `/api/badge/{job_id}.svg` with a Markdown snippet
shown in the UI.

### Private repositories and quotas

Public repositories work without credentials. To allow listed private repos,
set `MUTANTE_ALLOW_PRIVATE=1`, list slugs in `MUTANTE_PRIVATE_REPOS`
(`owner/repo,owner/other`) and provide a server-side `GITHUB_TOKEN` with
`contents: read`; the token is passed to `git clone` through an HTTP header
and redacted from errors. Set `MUTANTE_API_KEYS` and `MUTANTE_QUOTA_DAILY` to
require API keys and enforce a per-key daily quota.

## Configuration

See `.env.example` for the full list. Common variables:

| Env var | Default | Meaning |
| --- | --- | --- |
| `MUTANTE_MAX_MUTANTS` | `20` | Max mutants per run (hard cap 40) |
| `MUTANTE_TIMEOUT` | `10` | Seconds per mutant test run |
| `MUTANTE_BASELINE_TIMEOUT` | `30` | Seconds for the baseline run |
| `MUTANTE_WORKERS` | `2` | Parallel mutant runners (1-8) |
| `MUTANTE_MAX_CONCURRENT_JOBS` | `2` | Worker pool size for jobs |
| `MUTANTE_SANDBOX` | `local` | `local` or `docker` |
| `MUTANTE_USE_COVERAGE` | `0` | Restrict mutants to covered lines |
| `MUTANTE_SYNTH_ENABLED` | `1` | Verify killing tests for survivors |
| `MUTANTE_INSTALL_DEPS` | `1` | Install missing Python/npm dependencies |
| `MUTANTE_INSTALL_TIMEOUT` | `120` | Seconds allowed for dependency install |
| `MUTANTE_PIP_BINARY_ONLY` | `1` | Install pip wheels only (no sdists) |
| `MUTANTE_LLM_ENABLED` | `0` | Enable Fireworks LLM mutations |
| `MUTANTE_DB_PATH` | `data/mutante.db` | SQLite job database |
| `MUTANTE_CACHE` | `0` | Cache killed/survived outcomes by repo hash |
| `MUTANTE_CACHE_PATH` | `data/mutation-cache.db` | Mutation cache SQLite |
| `MUTANTE_FLAKY_CHECK` | `0` | Re-run original tests after killed mutants |
| `MUTANTE_LOCALE` | `en` | Default report locale (`en` or `es`) |
| `MUTANTE_API_KEYS` | unset | Require `X-API-Key` with these comma keys |
| `MUTANTE_QUOTA_DAILY` | `20` | Analyses per API key per day |
| `MUTANTE_ALLOW_PRIVATE` | `0` | Enable private-repo allowlist |
| `MUTANTE_PRIVATE_REPOS` | unset | Comma-separated allowed private slugs |
| `GITHUB_WEBHOOK_SECRET` | unset | HMAC secret for `/api/webhooks/github` |
| `MUTANTE_STATUS_MIN_SCORE` | `70` | Minimum score for a green PR status |

## Benchmarks

`python3 scripts/benchmark.py --offline` (see `benchmarks/README.md`) runs a
curated set of public Python repos, including the bundled sample, and writes
JSON/Markdown results under `benchmarks/results/`.

## Scope and limitations

- **Public GitHub repos** or local paths via CLI; optional allowlisted
  private repos with a server-side token. Python + pytest and
  JavaScript/TypeScript (experimental) are supported.
- **Small repos**: file cap 40, 200 KB per file, default 20 mutants. Repos with
  services, credentials or heavy dependency installs are out of scope.
- **Local sandbox network** is not isolated; use Docker mode for hostile code.
- **Verified tests** are deterministic for Python and JavaScript mutants when
  an existing test call provides literal arguments; other cases keep template
  suggestions marked unverified.
- **Dependencies** are installed on the host with restricted flags; compiled
  wheels must match the sandbox runtime, and install failures fall back to the
  repository's preinstalled environment.
- **Equivalent mutants**: survivors include `possible_equivalent` and
  `equivalent_reason` hints; review before treating one as a bug.
- **Coverage** requires the optional `coverage` package and falls back to all
  candidate lines with a warning when unavailable.

## Project layout

```text
app/
  main.py                FastAPI app, API, SSE and static UI
  store.py               SQLite job store and event log
  jobs.py                Bounded worker queue, cancel and queue positions
  runner.py              Clone, baseline, mutation loop, reporting
  mutator.py             Python AST operators and unified diffs
  dependencies.py        Python/npm dependency bootstrap before baseline
  adapters/              Python and JavaScript/TypeScript adapters
  sandbox.py             Local and Docker sandbox backends
  security.py            URL validation, redaction, limits, rate limit
  llm.py                 Fireworks OpenAI-compatible mutation client
  test_synth.py          Verified killing test synthesis (dispatch)
  js_synth.py            JavaScript node:test synthesis and verification
  github_integration.py  PR review comments and issue creation
  report.py              Explanations, tests and Markdown rendering
  cli.py                 Command-line interface
static/                  Web UI (HTML/CSS/JS, no build step)
samples/                 Python and JS sample repositories
scripts/                 Smoke test, UI check, benchmark, Action helper
benchmarks/              Curated benchmark repos and results
docs/                    Architecture, deployment, runbook, submission kit
tests/                   Unit, API and end-to-end tests
```

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Deployment](docs/DEPLOYMENT.md)
- [Runbook](docs/RUNBOOK.md)
- [Demo script](docs/DEMO_SCRIPT.md)
- [Nexus evidence template](docs/NEXUS_EVIDENCE.md)
- [Submission checklist](docs/SUBMISSION_CHECKLIST.md)

## Fireworks Nexus

Mutante was built during the Fireworks Ultra-fast Buildathon with a coding
agent connected to **Fireworks Nexus** using **Nexus Auto**. Evidence of Nexus
usage (dashboard screenshot with models, window spend and estimated savings,
plus a note connecting it to this build) is submitted privately in the
HackerSquad dashboard per the event rules. The product also exposes an optional
Fireworks LLM mutation operator in `app/llm.py`.
