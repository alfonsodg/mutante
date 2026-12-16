# Demo script (60-90 seconds)

Record with a human voice only. Show the real UI with a real run.

## Before recording

1. Start the app with `uvicorn app.main:app --port 8000` (or the deployed URL).
2. Keep <https://github.com/alfonsodg/mutante-demo> open in another tab.
3. Close noisy notifications and use a clean browser window.

## Timed script

- **0-8s** — Show the landing page. Say: "Your tests are green, but do they
  catch bugs?"
- **8-18s** — Paste the public repo URL and click Analyze. Say: "Mutante
  clones a public repo and runs its baseline suite."
- **18-30s** — Point at progress and score. Say: "It injects realistic bugs
  with AST operators and tests every mutant."
- **30-48s** — Open the `days > 30` -> `days >= 30` survivor. Say: "Here is
  the bug my tests missed: day 30 is never checked."
- **48-62s** — Show the diff and verified test. Say: "Mutante explains the gap
  and proves a test that kills it."
- **62-78s** — Mention Fireworks Nexus. Say: "My favorite feature about
  Fireworks Nexus is how quickly it turned the idea into a working agent. I
  used Nexus Auto to build Mutante end to end, including the LLM mutation
  operator that calls Fireworks models."
- **78-90s** — Show export and wrap up. Say: "Export Markdown, JSON or the
  verified tests — Mutante finds the bugs your tests miss."

## Recording checklist

- Literal phrase included: `My favorite feature about Fireworks Nexus is...`
- Real repository URL typed or pasted visibly.
- Real analysis run, not a static mock.
- Human voice only; no synthetic narration.
- Builder, track, coding agent and Nexus model option stated in the video or
  description.
