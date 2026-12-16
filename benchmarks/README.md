# Benchmarks

Run Mutante against a curated set of small public Python repositories to
exercise real package layouts, fixtures and slower test suites.

## Selected repositories

| Name | Repository | Why |
| --- | --- | --- |
| mutante-demo | `alfonsodg/mutante-demo` | Offline sample with survivor |
| itsdangerous | `pallets/itsdangerous` | Small library, fast pytest suite |
| markupsafe | `pallets/markupsafe` | Pure-Python fallback, pytest tests |
| more-itertools | `more-itertools/more-itertools` | Large pure-Python suite |

## Usage

```bash
python3 scripts/benchmark.py --offline
python3 scripts/benchmark.py --max-mutants 10 --timeout 10
python3 scripts/benchmark.py --only itsdangerous,markupsafe
```

Results are written to `benchmarks/results/` as JSON and Markdown. Network
runs clone into temporary directories and record clone, baseline and timeout
failures instead of crashing.

Use `--offline` to benchmark only the bundled sample repository without
network access.
