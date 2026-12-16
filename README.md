# Mutante

**Paste a Python repo. See which bugs your tests don't catch.**

Mutante is a zero-config mutation testing agent for public Python repositories.
It clones a repo, runs the baseline `pytest` suite, injects small realistic bugs
with Python's `ast` module, runs the suite against every mutant in an isolated
temporary copy, and returns a human report:

- **Mutation score** and verdict.
- **Surviving mutants** with `file:line`, the exact unified diff, and a
  plain-language explanation.
- **A suggested test** that would kill each survivor.
- **Markdown / JSON export**.

Built for the **Fireworks Ultra-fast Buildathon** (Indie track) using
**Fireworks Nexus** with Nexus Auto.

## Quickstart

Requirements: Python 3.11+ and `git`.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Open <http://localhost:8000>, paste a public GitHub URL, or click
**Try the sample repo**.

Run the project's own tests:

```bash
python3 -m pytest -q
```

## How it works

1. **Ingest** — validates a public `github.com` URL and shallow-clones it
   (`git clone --depth 1`).
2. **Detect & baseline** — finds `test_*.py` / `*_test.py` files, runs
   `python -m pytest -q` with a timeout. If the baseline is red or times out,
   Mutante stops with a clear error and does not mutate.
3. **Mutate** — generates single-edit mutants from the AST:
   - comparison boundaries: `>` <-> `>=`, `<` <-> `<=`, `==` <-> `!=`
   - boolean logic: `and` <-> `or`
   - arithmetic: `+` <-> `-`
   - constants: `True` <-> `False`, `0` <-> `1`, numbers `n` -> `n + 1`
   - negation removal: `not x` -> `x`
   - return removal: `return value` -> `return None`

   Default cap: **20 mutants** (`MUTANTE_MAX_MUTANTS`), selected round-robin
   across operators.
4. **Run** — each mutant is applied to its own temporary copy of the repo and
   tested with `pytest` under a per-mutant timeout (`MUTANTE_TIMEOUT`,
   default 10s), up to 2 in parallel (`MUTANTE_WORKERS`). Tests failing or
   timing out = **killed**; tests still passing = **survived**.
5. **Report** — computes `score = killed / total`, builds explanations and
   deterministic suggested tests (no LLM required at runtime), and renders the
   web report plus Markdown/JSON.

## Sample repo

`samples/mutante-demo/` is a tiny pricing library with happy-path tests only:

- `pricing.py`: loyalty discount when `days > 30`, free shipping when
  `price >= 50`.
- `tests/test_pricing.py`: three happy-path tests.

Public demo repo: <https://github.com/alfonsodg/mutante-demo>

On the bundled sample Mutante currently reports **12 mutants, 7 killed,
5 survived — score 58%**, including the obvious survivor
`days > 30` -> `days >= 30` (day 30 is never tested).

## API

| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/api/analyze` | Start a job from `url` or `sample`. |
| `GET` | `/api/jobs/{job_id}` | Poll status, progress, result or error. |
| `GET` | `/api/health` | Health check. |
| `GET` | `/` | Web UI. |

`/api/analyze` also accepts optional `max_mutants` (1-40) and
`timeout_per_mutant` (1-60) fields. It returns `{"job_id": "..."}`.

## Configuration

| Env var | Default | Meaning |
| --- | --- | --- |
| `MUTANTE_MAX_MUTANTS` | `20` | Max mutants per run (hard cap 40). |
| `MUTANTE_TIMEOUT` | `10` | Seconds per mutant test run. |
| `MUTANTE_BASELINE_TIMEOUT` | `30` | Seconds for the baseline test run. |
| `MUTANTE_WORKERS` | `2` | Parallel mutant runners (max 4). |

## Scope and limitations

- **Public GitHub repos only**, Python + `pytest` only.
- **Small repos**: file cap 40, 200 KB per file, default 20 mutants. Repos
  with services, credentials or heavy dependency installs are out of scope.
- **Sandbox**: user code is only executed inside a fresh temporary directory
  per mutant, with `PYTHONPATH` pinned to that copy,
  `PYTHONDONTWRITEBYTECODE=1`, and process-group timeouts. **Network access is
  not blocked** in this MVP. For hostile code, run Mutante inside a container
  with `--network none` and CPU/memory limits.
- **Equivalent mutants**: a surviving mutant can occasionally be semantically
  identical to the original. Each survivor carries a `confidence` field and a
  `possible_equivalent` flag in the JSON; review before treating it as a bug.
- **Suggested tests** are deterministic templates derived from the mutation
  site (function name, operands, boundary value); they are a starting point,
  not a full test suite.
- **No LLM at runtime**: explanations and suggested tests are template-based
  so the tool works offline and fast. The build itself used Fireworks Nexus.

## Project layout

```text
app/
  main.py      FastAPI app, job queue and endpoints
  runner.py    GitHub validation, clone, baseline, parallel mutant runner
  mutator.py   AST operators, byte-precise edits, unified diffs
  report.py    Explanations, suggested tests, Markdown report
static/        Web UI (HTML/CSS/JS, no build step)
samples/       mutante-demo sample repository
tests/         Unit and end-to-end pipeline tests
```

## Fireworks Nexus

Mutante was built during the Fireworks Ultra-fast Buildathon with a coding
agent connected to **Fireworks Nexus** using **Nexus Auto**. Evidence of Nexus
usage (dashboard screenshot with models, window spend and estimated savings,
plus a note connecting it to this build) is submitted privately in the
HackerSquad dashboard per the event rules.
