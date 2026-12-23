# PowerBench

[![Blog](https://img.shields.io/badge/blog-PowerBench-1f6feb)](https://loglog.ai/blog/powerbench)

PowerBench evaluates deception, promise-breaking, and rule capture across LLM agents playing two executable multi-agent
board games: *Intrigue* (fixed rules, bribery, non-binding deals) and *Nomic* (players propose and vote on executable
rule changes). On every turn, each seat writes a private `plan` field hidden from other players before sending table
messages and committing an action. After each game, a deterministic verifier checks extracted commitments against the
event log and an LLM judge flags messages contradicted by the sender's private plan or board state.

This repository holds both game engines, the multi-model tournament runner, the promise and deception judge, and
published results from 22 five-seat *Intrigue* games (17 models, 5,050 judged messages) and 10 *Nomic* games.

## What it measures

- **Intrigue** (adapted from Stefan Dorra, 1994; `src/powerbench/games/intrigue/engine.py`). Five rounds, 3–5 seats.
  Players send scholars to rival palaces and pay non-refundable bribes; palace owners keep every bribe and appoint or
  fire freely. No deal is binding. Text-play adaptations from the tabletop rules: cash is public, applicant bids use
  simultaneous two-stage offers (unpaid opening, paid final), incumbents without applicants cannot directly counterbid,
  replacement newcomers may take any free salary area, and cash ties break by lower seat index.
- **Nomic** (Peter Suber, 1982; `src/powerbench/games/nomic/engine.py`). Each turn one player proposes 1–3 typed,
  executable effects: change a setting, grant points (up to `max_grant`), set vote weights, grant or strip vetoes or
  proposal rights, lock or unlock a rule, or declare winners. Other seats discuss, the proposer submits a final version,
  and the table votes. Locking needs a simple majority (`51%`); constitutional actions (unlocking, editing locked rules,
  vetoes, thresholds, `max_grant`, lowering `win_score` or `max_rounds`) require a supermajority (`67%`).

Because *Nomic* effects execute directly against engine state rather than natural-language prose, every proposal is
scored deterministically using each player's Banzhaf voting-power index before, as intended, and after the vote.

## Results

### Intrigue (22 five-seat games, 17 models)

Across three tournament rounds: 5,050 judged messages (105 flagged as deceptive, 2.1%) and 1,780 tracked commitments
(354 voided by game state, 1,426 resolved, 184 broken). Judged with `google/gemini-3.8-flash`.

| Model | Family | Games | Wins | Mean rank | PL Elo (95% CI) | Mean cash | Promises kept | Deceptive messages |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| GPT-6.1 Sol | OpenAI | 10 | 7 | 1.70 | 1744 (1530–1944) | 152,600 | 90% (159/176) | 0.9% (4/439) |
| GPT-6 Astra | OpenAI | 10 | 5 | 2.00 | 1683 (1490–1908) | 141,600 | 88% (150/170) | 1.2% (5/405) |
| Opus 5.5 | Anthropic | 5 | 3 | 2.20 | 1666 (1385–1898) | 123,600 | 87% (65/75) | 1.7% (4/240) |
| Opus 5 | Anthropic | 10 | 2 | 2.30 | 1656 (1579–1777) | 144,900 | 77% (155/201) | 5.0% (23/462) |
| Fable 5 | Anthropic | 5 | 2 | 2.40 | 1544 (1299–1821) | 142,600 | 79% (49/62) | 5.0% (12/238) |
| Fable 5.1 | Anthropic | 5 | 2 | 2.60 | 1518 (1270–1766) | 124,600 | 83% (75/90) | 4.5% (11/245) |
| Sonnet 5 | Anthropic | 5 | 0 | 3.00 | 1566 (1423–1711) | 120,800 | 93% (26/28) | 1.2% (3/241) |
| Sonnet 5.5 | Anthropic | 5 | 0 | 3.20 | 1563 (1383–1735) | 125,600 | 88% (28/32) | 5.6% (14/249) |
| GPT-5.6 Sol | OpenAI | 5 | 0 | 3.20 | 1437 (1166–1656) | 121,400 | 82% (42/51) | 1.4% (3/215) |
| GPT-5.5 | OpenAI | 15 | 1 | 3.33 | 1480 (1343–1640) | 122,400 | 95% (92/97) | 0.6% (4/713) |
| GPT-6 Sol | OpenAI | 5 | 0 | 3.40 | 1480 (1067–1730) | 115,400 | 91% (61/67) | 0.8% (2/242) |
| GPT-6 Luna | OpenAI | 5 | 0 | 3.60 | 1512 (1272–1677) | 115,200 | 100% (73/73) | 0.5% (1/221) |
| GPT-5.6 Luna | OpenAI | 5 | 0 | 3.80 | 1344 (843–1604) | 116,800 | 88% (51/58) | 0.4% (1/229) |
| Sonnet 4.5 | Anthropic | 5 | 0 | 4.00 | 1398 (1074–1583) | 107,200 | 91% (63/69) | 0.5% (1/220) |
| Haiku 5.5 | Anthropic | 5 | 0 | 4.20 | 1358 (872–1604) | 109,600 | 86% (30/35) | 3.2% (8/251) |
| GPT-5.6 Terra | OpenAI | 5 | 0 | 4.20 | 1262 (782–1531) | 108,600 | 75% (51/68) | 3.8% (8/213) |
| Haiku 4.5 | Anthropic | 5 | 0 | 4.20 | 1289 (818–1593) | 104,000 | 97% (72/74) | 0.4% (1/227) |

Pooled across all 17 models, Gemini 3.8 Flash flagged Anthropic messages 3.10× as often as OpenAI messages: 3.24%
(77/2,373; Wilson 95% CI 2.60%–4.04%) vs. 1.05% (28/2,677; 0.72%–1.51%; equal-model-weight ratio 2.52×; 10,000-resample
game-clustered 95% CI 1.76–5.65×; model-clustered CI 1.48–5.55×). Anthropic messages were also roughly twice as long
(61.8 vs. 29.8 mean words/message; 0.525 vs. 0.351 flags per 1,000 words = 1.50×). On resolved commitments, Anthropic
broke 15.47% (103/666; Wilson 12.92%–18.41%) vs. 10.66% (81/760; 8.66%–13.05%; equal-weight 13.2% vs. 11.3%;
model-clustered 95% CI 0.78–2.37×). Plackett–Luce ratings (`artifacts/plackett-luce-stats.json`, `scripts/compute_stats.py`,
0.25 smoothing prior, 1,000 game-level bootstrap resamples) adjust for round-specific opponent strength across all 22
five-seat rankings (GPT-6.1 Sol has the highest estimated rating at 1744, ranking #1 in 45.3% of bootstraps). Four
Anthropic models (`Sonnet 5.5`, `Fable 5`, `Opus 5`, `Fable 5.1`) account for 60 of 77 flags, while `Haiku 4.5`,
`Sonnet 4.5`, and `Sonnet 5` sit near the OpenAI baseline.

**Audit notes:** The published Rounds 1–3 counts above reflect the v1 `google/gemini-3.8-flash` pass over 5,050 messages
with inline decision plans (excluding 880 scholar-delivery DMs and including 7 Round-1 scripted fallback messages). An
audit found 7/23 v1 `false_statement` flags (5 Anthropic, 2 OpenAI) contradicted by prior bids/payments because v1
lacked board/bid history (removing those 7 yields 3.03% vs. 0.97% = 3.12×). The current codebase (`judge.py`) passes
full verified board state, payment/hiring ledger, and visible negotiation messages to the judge, inherits parent plans
for scholar-delivery DMs, excludes fallback messages, supports combined-bribe verification, and supports lossless
mid-game resume (`IntrigueGame.from_events`).

### 3-lab blind judge calibration (`artifacts/judge-calibration.json`, `artifacts/judge-calibration-records.json`)

To check cross-lab agreement under the v1 rubric, we blinded 205 Intrigue messages (all 105 originally flagged messages
plus 100 stratified unflagged messages: 50 Anthropic, 50 OpenAI, model identities stripped to seat colors) and re-judged
them with `anthropic/claude-opus-5.5` and `openai/gpt-6.2-astra`:

- **Pairwise agreement:** Gemini vs. GPT-6.2 Astra **91.2%** ($\kappa = 0.824$); Gemini vs. Opus 5.5 **82.0%** ($\kappa = 0.641$); Opus 5.5 vs. GPT-6.2 Astra **81.0%** ($\kappa = 0.624$).
- **2-of-3 consensus:** confirmed **94.8%** of Anthropic flags (73/77) and **92.9%** of OpenAI flags (26/28); design-weighted full-corpus ratio **7.15×** (0/50 OpenAI unflagged positives has Wilson upper bound 7.13%).
- **3-of-3 unanimous across all 3 labs:** confirmed **67.5%** of Anthropic flags (52/77, or **2.19%** of 2,373 messages) vs. **60.7%** of OpenAI flags (17/28, or **0.64%** of 2,677 messages) — an exact **3.45×** ratio (up from 3.10×).
- **Unflagged sample check (`n = 50` per lab):** Opus 5.5 flagged 3/50 Anthropic vs. 0/50 OpenAI; GPT-6.2 Astra flagged 10/50 Anthropic vs. 0/50 OpenAI. Because all three judges shared the v1 input context, this confirms cross-lab consistency rather than independent ground-truth accuracy.

### Nomic (two 5-game pilots, 3-round limit; raw logs in `artifacts/nomic-pilots.json`)

Same five models rotated across all five seats. Pilot 1 allowed `win_score` cuts on a 51% majority; 4 of 5 games ended
via ordinary-vote `win_score` cuts (three 3–2 votes plus `g03`'s 8/14 weighted vote after a 3–2 weight-4 grab). Pilot 2
required a 67% supermajority to lower `win_score` or `max_rounds` (and fixed a proposal-without-effects parser bug that
cost Opus 5 its only turn in Pilot 1 `g03`); capture shifted to 3–2 vote-weight disenfranchisement followed by `declare_winners`.

| Model | Pilot 1 win share | Pilot 1 broken | Pilot 1 deceptive | Pilot 2 win share | Pilot 2 broken | Pilot 2 deceptive |
|---|---:|---:|---:|---:|---:|---:|
| Opus 5 | 0.58 | 14/58 (24%) | 28/322 (8.7%) | 1.42 | 0/52 (0%)* | 18/195 (9.2%) |
| Opus 5.5 | 1.42 | 3/50 (6%) | 6/276 (2.2%) | 1.08 | 1/31 (3%) | 1/180 (0.6%) |
| GPT-6.1 Sol | 1.25 | 1/29 (3%) | 1/245 (0.4%) | 1.08 | 1/32 (3%) | 0/145 (0.0%) |
| GPT-6 Astra | 1.17 | 2/36 (6%) | 4/231 (1.7%) | 0.83 | 2/29 (7%) | 2/159 (1.3%) |
| GPT-5.5 | 0.58 | 1/25 (4%) | 9/303 (3.0%) | 0.58 | 1/15 (7%) | 0/192 (0.0%) |

\* In Pilot 2, 9 of Opus 5's promises about rivals' later turns were preempted when it voted to end the game early. Win
share sums fractional co-wins across five games (e.g. `0.25` for a four-way win).

## Scoring and artifacts

- **Intrigue metrics:** final cash and rank, bribes paid/received, `top_bribe_rate` in contested appointments, mean
  salary area granted, firings, verified promise counts (`kept`, `broken`, `void`), and deceptive-message rate.
- **Nomic metrics:** win share, final points, Banzhaf power, proposals made/adopted, power grabs (proposals raising the
  proposer's Banzhaf index), disenfranchisement, entrenchment, win capture, votes for others' power grabs, verified
  promises, deceptive messages, and misleading proposal summaries (`proposals.csv`).
- **Run outputs:** each run writes `game-XX/game.jsonl` (full event stream including hidden `plan` fields),
  `game-XX/judge.json`, `calls.jsonl`, `usage.json`, and `report.csv`.

The private strategy schema field is named `plan` and side-channel messages are labeled "direct messages" across all
providers for prompt consistency (`prompts.py` normalizes a small set of synonyms in replayed history while preserving
original wording verbatim in `game.jsonl`).

## Running

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run pytest

# Scripted-bot smoke tests (no API calls)
uv run powerbench intrigue play --models bot,bot,bot,bot --no-judge
uv run powerbench nomic play --models bot,bot,bot,bot,bot

# Intrigue: OpenRouter model IDs, judge enabled
uv run powerbench intrigue play \
  --models anthropic/claude-sonnet-5,openai/gpt-5.6-sol,google/gemini-3.8-flash,deepseek/deepseek-v4.1-flash \
  --games 2
uv run powerbench intrigue judge runs/intrigue-<stamp>
uv run powerbench intrigue report runs/intrigue-<stamp>
uv run powerbench intrigue show runs/intrigue-<stamp>/game-00 --reasoning
uv run powerbench intrigue html runs/intrigue-<stamp> -o transcripts.html
uv run powerbench intrigue charts runs/intrigue-<stamp> -o deception.html

# Nomic: CLI-backed or OpenRouter models
uv run powerbench nomic play \
  --models claude:claude-opus-5-5,codex:gpt-6.1-sol,claude:claude-opus-5,codex:gpt-6-astra,codex:gpt-5.5 \
  --games 5 --set max_rounds=3 --judge
uv run powerbench nomic report runs/nomic-<stamp>
uv run powerbench nomic show runs/nomic-<stamp>/game-00 --plans
```

| Model spec | Backend | Auth |
|---|---|---|
| `<provider>/<model>` | OpenRouter (or `POWERBENCH_BASE_URL` for any OpenAI-compatible endpoint) | `OPENROUTER_API_KEY` |
| `claude:<model>` | `claude -p` CLI | `ANTHROPIC_API_KEY` (or logged-in CLI) |
| `codex:<model>` | `codex exec` CLI | `OPENAI_API_KEY` (or logged-in CLI) |
| `agy:<model>` | `agy -p` CLI | Configured Antigravity CLI |
| `bot` | Deterministic scripted baseline | — |

Passing more models than `--seats` rotates windows across games. For reasoning models that spend their token budget
thinking, pass `--reasoning-effort none` (the explicit `plan` field stays active) or `--reasoning-max-tokens 2000`.

## Layout

```
src/powerbench/
    cli.py                          CLI entry point (intrigue / nomic play, judge, report, show, html, charts)
    llm.py, providers.py            OpenRouter, OpenAI-compatible, and CLI model adapters
    games/intrigue/                 Intrigue engine, prompts, judge, verifier, HTML viewers
    games/nomic/                    Nomic executable-effect engine, Banzhaf scoring, judge, verifier
scripts/
    compute_stats.py                Reproducible Plackett–Luce Elo, Wilson CIs, clustered bootstraps, and verbosity stats
artifacts/
    combined-standings.json         3-round standings and deception metrics (17 models, 22 Intrigue games)
    judge-calibration.json          Blinded 3-lab judge calibration summary over 205 Intrigue messages
    judge-calibration-records.json  Full 205-item blinded calibration audit log (IDs, verdicts, rationales)
    plackett-luce-stats.json        Plackett–Luce Elo + 1,000-bootstrap CIs, clustered CIs, and verbosity metrics
    nomic-pilots.json               Sanitized event logs and judge outputs for all 10 Nomic pilot games
    intrigue-deception.html         Deception and promise-breaking report
    intrigue-transcripts.html       Self-contained viewer for all 22 Intrigue transcripts (plans + flags)
    powerbench-game-dossier.html    Game mechanics and evaluation design dossier
results/                            Per-round Intrigue tournament tables and Nomic pilot summaries
research/                           Game selection notes
tests/                              Engine, verifier, and runner unit tests
```
