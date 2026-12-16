# Architecture

Mutante is a FastAPI service with a build-free web UI and a stdlib-first
analysis engine.

```text
Browser UI (static/)
        |
        v
FastAPI app/main.py
  - rate limit (security.py)
  - SQLite job store (store.py)
  - bounded worker queue (jobs.py)
  - SSE events + polling fallback
        |
        v
app/runner.py analyze()
  - validate URL / local path
  - shallow clone (local sandbox)
  - language adapter detection (app/adapters/)
  - baseline tests
  - optional coverage run
  - AST mutants + optional LLM mutants (llm.py)
  - parallel mutant execution through sandbox.py
  - verified test synthesis (test_synth.py)
        |
        v
app/report.py
  - explanations, confidence, equivalent heuristics
  - suggested and verified tests
  - per-operator stats and Markdown report
```

## Components

| Module | Responsibility |
| --- | --- |
| `app/main.py` | HTTP API, job lifecycle, SSE, static UI |
| `app/store.py` | SQLite persistence for jobs and events |
| `app/jobs.py` | Bounded worker pool, queue positions, cancel |
| `app/runner.py` | Clone, baseline, mutation loop, reporting |
| `app/mutator.py` | Python AST operators and diffs |
| `app/adapters/` | Python and JavaScript/TypeScript adapters |
| `app/sandbox.py` | Local process-group and Docker backends |
| `app/security.py` | URL validation, redaction, limits, rate limit |
| `app/llm.py` | Fireworks OpenAI-compatible mutation and explanation |
| `app/test_synth.py` | Generate and verify killing tests |
| `app/github_integration.py` | PR review payloads and issue creation |
| `app/report.py` | Explanations, tests and Markdown rendering |
| `app/cli.py` | `mutante analyze` CLI |
| `static/` | Vanilla HTML/CSS/JS interface |

## Execution model

1. `POST /api/analyze` validates input and rate limits the client.
2. A job row is written to SQLite and enqueued on the bounded worker pool.
3. A worker clones the repository into a temporary directory, enforces size
   limits, detects a language adapter and runs the baseline suite.
4. Mutants are generated, selected round-robin across operators and executed
   in parallel, each in its own temporary copy through the configured sandbox.
5. Survivors are enriched, optionally explained by the LLM, and Python
   comparison survivors get a synthesized test that is verified on both the
   original and mutated copies.
6. The result is stored as JSON, emitted over SSE and rendered in the UI.

## Sandbox modes

- `local` (default): temp copies, process-group timeout, best-effort
  `rlimit` limits. Network is not isolated.
- `docker`: ephemeral container with `--network none`, memory/CPU/PID limits,
  read-only root, `no-new-privileges` and non-root user.

See `docs/DEPLOYMENT.md` and the README for configuration.
