# Benchmarks

Public agent benchmarks, run against this harness.

Different from two neighbours it is easy to confuse:

| | measures |
|---|---|
| `benchmarks/` | this agent against **somebody else's** published suite |
| `scripts/bench/` | one configuration against another, on suites we vendor |
| `test/load/` | capacity — how many users, how fast |

## What is here

| | |
|---|---|
| [`appworld/`](./appworld) | 9 apps, 457 APIs, 732 tasks. REPL protocol, state-based scoring. **Working.** |

## What is not, and why

**WebArena** needs a capability this agent does not have. Its
agents drive a browser, and `browser_automation_enabled` is a flag
in `config/agent/runtime/features.yaml` that **no code reads** —
`make capability-gates` lists it as "E16, browser automation, is
not built", and it additionally `requires: sandbox_backend`, which
is also unbuilt. Self-hosting is six sites via their
`environment_docker` tree, which is the smaller half of the
problem.

So WebArena is not a adapter away; it is a browser tool, an
observation encoder and an action space away. Worth doing on
purpose, not as a benchmark side-quest.

## Before quoting a number anywhere

`docs/development/bench.md` makes the argument and it applies here too:

> An absolute score against a public leaderboard flatters or
> insults depending on how close the suite is to what this agent
> is for.

The honest use of these is a **delta** — the same suite, the same
split, two configurations of this harness, and which did better.
An absolute figure needs the protocol to match theirs exactly, and
the caveats belong next to the number rather than in a footnote.

Each suite's directory says what it does and does not match.

## Against Claude Code

The same tasks, the same steps and the same evaluator, with Claude
Code answering instead:

```sh
make benchmark appworld BENCH_OPENING=flat
make benchmark appworld BENCH_AGENT=claude-code BENCH_MODEL=<model> BENCH_OPENING=flat
benchmarks/.venv/bin/python benchmarks/appworld/runner.py --compare \
  benchmarks/results-appworld-dev-harness-flat.jsonl \
  benchmarks/results-appworld-dev-claude-code-flat.jsonl
```

Four things keep it a comparison of harnesses:

- **The same model on both sides.** Set `MODEL_OVERRIDE` on the agent
  to the model named in `BENCH_MODEL`. Otherwise it is mostly a
  comparison of models.
- **The same account.** With an `ant auth login` sign-in, export
  `ANTHROPIC_PROFILE=default` for the agent and for the Claude Code run.
  Without it, Claude Code uses its own `/login`. Both sides then bill the
  Console organization, which needs API credit.
- **The same opening.** Claude Code cannot be handed AppWorld's
  few-shot dialogue as turns, so both sides get it as one message.
  A `flat` score is not comparable to a published one.
- **No tools beyond the REPL**, and none of this machine's plugins or
  settings. That is less than Claude Code normally has, so the result
  is about this protocol and not about coding in general.

`--compare` says when the difference could be chance. On the 57 tasks
of `dev`, a gap of a few tasks usually is.

## Isolation

Each suite gets its own virtualenv under `benchmarks/.venv`.
AppWorld alone pulls a large dependency tree, and resolving it
into the agent's environment would change what the agent runs —
which is the one thing a measurement must not do.

```sh
uv venv benchmarks/.venv --python 3.12
uv pip install --python benchmarks/.venv/bin/python appworld
```
