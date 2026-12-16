# Mutante

**Paste a Python or JS repo. See which bugs your tests don't catch.**

Mutante is a zero-config mutation testing agent for public GitHub repositories.
It clones a repo, runs the baseline test suite, injects realistic bugs, runs the
suite against every mutant in an isolated copy, and returns an actionable report:

- **Mutation score**, verdict and per-operator statistics.
- **Surviving mutants** with `file:line`, a unified diff, and a plain-language
  explanation plus equivalent-mutant hints.
- **Verified killing tests**: generated tests that pass on the original and
  fail on the mutant, exportable as a runnable pytest file.
- **Optional Fireworks/Nexus LLM mutants** with rationale and LLM explanations.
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
   (`node --test`, Jest or Vitest). A red or timed-out baseline stops the run.
3. **Mutate** — generates single-edit mutants with these Python AST operators:
   - comparison boundaries: `>` <-> `>=`, `<` <-> `<=`, `==` <-> `!=`,
     `in` <-> `not in`, `is` <-> `is not`
   - boolean logic: `and` <-> `or`
   - arithmetic: `+` <-> `-`, `*` <-> `/`
   - constants: booleans, `0` <-> `1`, numbers `n` -> `n + 1`
   - negation removal, condition negation, `break`/`continue` swap
   - exception swallowing (`except` body -> `pass`)
   - call swap: `min`/`max`, `any`/`all`
   - return value removal (`return value` -> `return None`)

   Optional `MUTANTE_OPERATORS` / `--operators` allowlists operators, and
   coverage-guided selection restricts mutants to executed lines. The default
   cap is **20 mutants** (`MUTANTE_MAX_MUTANTS`), selected round-robin across
   operators.
4. **Run** — each mutant is applied to its own temporary copy and tested under a
   per-mutant timeout (`MUTANTE_TIMEOUT`, default 10s), up to 2 in parallel
   (`MUTANTE_WORKERS`). Failing or timing out = **killed**; passing = **survived**.
5. **Synthesize & report** — survivors are enriched with explanations,
   equivalent-mutant hints and verified killing tests. Python comparison
   survivors are probed on both original and mutated copies before a test is
   marked `test_verified`. Markdown, JSON and test exports are available.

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
`MUTANTE_LLM_TIMEOUT`. Secrets are never logged or returned.

## Sandbox

Two execution backends are available (`MUTANTE_SANDBOX=local|docker`):

- **local** (default): fresh temp copy per mutant, process-group timeout,
  best-effort `rlimit` CPU/file/memory limits for Python. Network is not
  isolated; use for trusted repos or local demos.
- **docker**: ephemeral container with `--network none`, memory/CPU/PID limits,
  read-only root, `no-new-privileges` and non-root user. Build the sandbox image
  with `docker build -f Dockerfile.sandbox -t mutante-sandbox:0.2.0 .`.

## CLI and GitHub Action

```bash
python3 -m app.cli analyze https://github.com/alfonsodg/mutante-demo \
  --format md --output report.md --min-score 70 --max-mutants 20
```

Or install the console script:

```bash
pip install -e .
mutante analyze samples/mutante-demo --format text --no-synth
```

Exit codes: `0` success/gate met, `2` score below `--min-score`, `1` error.
`action.yml` and `examples/mutante.yml` provide a reusable GitHub Action that
writes the report to the job summary, exposes `score`/`report_path` outputs and
supports a score gate. See `docs/DEPLOYMENT.md` for the container image.

## API

| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/api/analyze` | Start a job from `url` or `sample` |
| `GET` | `/api/jobs` | List recent jobs with summaries |
| `GET` | `/api/jobs/{id}` | Poll status, progress, result or error |
| `POST` | `/api/jobs/{id}/cancel` | Cancel a queued or running job |
| `GET` | `/api/jobs/{id}/events` | SSE progress stream |
| `GET` | `/api/jobs/{id}/killing-tests` | Download verified tests |
| `POST` | `/api/github/pr-review` | Dry-run or post a PR review |
| `GET` | `/api/health` | Health, version, sandbox and queue stats |
| `GET` | `/` | Web UI |

`/api/analyze` accepts optional `max_mutants` (1-40), `timeout_per_mutant`
(1-60), `operators`, `use_coverage`, `synth` and `sandbox`. Jobs are stored in
SQLite (`MUTANTE_DB_PATH`) and survive restarts. Completed jobs expire after
`MUTANTE_JOB_TTL_HOURS`. Analysis requests are rate limited per client
(`MUTANTE_RATE_LIMIT`, `0` disables).

## GitHub PR integration

`POST /api/github/pr-review` accepts `job_id`, a PR reference such as
`owner/repo#123` or a pull URL, and `dry_run` (default `true`). With
`dry_run=false` and a server-side `GITHUB_TOKEN`, it posts inline review
comments on changed lines for matched survivors, groups the rest in the review
summary, skips duplicates using a hidden marker, and can create an issue with
the Markdown report. Required token scope: `pull_requests: write` and
`issues: write` when creating issues.

## Configuration

See `.env.example` for the full list. Common variables:

| Env var | Default | Meaning |
| --- | --- | --- |
| `MUTANTE_MAX_MUTANTS` | `20` | Max mutants per run (hard cap 40) |
| `MUTANTE_TIMEOUT` | `10` | Seconds per mutant test run |
| `MUTANTE_BASELINE_TIMEOUT` | `30` | Seconds for the baseline run |
| `MUTANTE_WORKERS` | `2` | Parallel mutant runners (max 4) |
| `MUTANTE_MAX_CONCURRENT_JOBS` | `2` | Worker pool size for jobs |
| `MUTANTE_SANDBOX` | `local` | `local` or `docker` |
| `MUTANTE_USE_COVERAGE` | `0` | Restrict mutants to covered lines |
| `MUTANTE_SYNTH_ENABLED` | `1` | Verify killing tests for survivors |
| `MUTANTE_LLM_ENABLED` | `0` | Enable Fireworks LLM mutations |
| `MUTANTE_DB_PATH` | `data/mutante.db` | SQLite job database |

## Benchmarks

`python3 scripts/benchmark.py --offline` (see `benchmarks/README.md`) runs a
curated set of public Python repos, including the bundled sample, and writes
JSON/Markdown results under `benchmarks/results/`.

## Scope and limitations

- **Public GitHub repos** or local paths via CLI. Python + pytest and
  JavaScript/TypeScript (experimental) are supported.
- **Small repos**: file cap 40, 200 KB per file, default 20 mutants. Repos with
  services, credentials or heavy dependency installs are out of scope.
- **Local sandbox network** is not isolated; use Docker mode for hostile code.
- **Verified tests** are deterministic for Python comparison boundary mutants;
  other operator types keep template suggestions marked unverified.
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
  adapters/              Python and JavaScript/TypeScript adapters
  sandbox.py             Local and Docker sandbox backends
  security.py            URL validation, redaction, limits, rate limit
  llm.py                 Fireworks OpenAI-compatible mutation client
  test_synth.py          Verified killing test synthesis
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
