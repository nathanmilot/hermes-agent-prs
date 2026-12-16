---
title: "GEPA guidance optimizer"
description: "Optimize prompt guidance with GEPA and analyze session verbosity"
---

# GEPA guidance optimizer

`evals/gepa_optimizer` contains an eval harness that evolves guidance blocks
against real verbosity failures from the session database. It uses GEPA to
propose stronger guidance text and an LLM judge to score each candidate.

## Prerequisites

- Install the optional dependencies: `pip install gepa litellm`.
- Set the API key for your judge or reflection model, or configure a provider in
  Hermes and let the resolver read the active provider credentials.
- The session database must contain enough recent assistant responses to extract
  failure examples. By default the optimizer reads `state.db` from your active
  Hermes home.

## Run the optimizer

Run from the repository root:

```bash
python3 -m evals.gepa_optimizer.run --dry-run --verbose
python3 -m evals.gepa_optimizer.run \
  --model deepseek/deepseek-chat \
  --reflection-model anthropic/claude-sonnet-4 \
  --max-calls 100 \
  --output /path/to/gepa_optimized_guidance.json
```

`--seed-file` continues from a previous output file. `--days` and
`--max-examples` control how many sessions and failure examples are sampled.
Use `--verbose` to print the judge result for each example.

The optimizer writes the seed guidance, candidate scores, and optimized
guidance to the `--output` path. Review the suggested text before applying it
to `agent/prompt_builder.py`.

## Analyze session verbosity

The companion script summarizes recent assistant responses by category and
writes its JSON report to `gepa_session_analysis.json` in the active Hermes
home:

```bash
python3 -m evals.gepa_optimizer.session_analysis
```

Use the report to identify which failure patterns are most common before
running optimization.

## Disable GEPA configuration

`gepa.enabled` defaults to `true`. Set it to `false` in the active Hermes
`config.yaml` to skip GEPA optimization in callers that check the flag:

```yaml
gepa:
  enabled: false
```
