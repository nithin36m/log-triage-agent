# log-triage

A local-only prototype that triages raw security log lines the way a tier-1 SOC analyst
would: it reads one line, pulls the relevant runbook out of a knowledge base, and returns a
severity (`low` / `medium` / `high`) with a one-sentence justification, a recommended
action, and the runbook IDs it relied on.

**Why.** Severity triage is the highest-volume, lowest-leverage task in a SOC, and the
usual LLM approach — paste the line, ask the model to guess — produces verdicts nobody can
audit. This prototype tests whether grounding each verdict in retrieved runbook text makes
it both more accurate *and* defensible, and whether a 9B model running on a laptop is good
enough to be worth it. Everything runs on `127.0.0.1` through Ollama and an on-disk Chroma
index: no log line ever leaves the machine, which is the only way this would be allowed
near real security data.

## Results

100 labelled log lines, `qwen3.5:9b` at temperature 0, one request at a time.
The only change between runs is how many runbook entries get retrieved per line.

| metric | v1 (top-2 runbooks) | v2 (top-3 runbooks) | change |
| --- | ---: | ---: | ---: |
| **Overall accuracy** | **95.0%** (95/100) | **97.0%** (97/100) | +2.0 pp |
| High-severity recall | 80.0% (12/15) | **86.7%** (13/15) | +6.7 pp |
| High-severity precision | 100.0% | 100.0% | same |
| High-severity false-positive rate | 0.0% (0/85) | 0.0% (0/85) | same |
| Missed high-severity events | 3 | 2 | −1 |
| Avg seconds per log line | 5.03s | 5.42s | +0.39s |
| Wall clock, 100 rows | 8.4 min | 9.0 min | +0.6 min |
| Errored rows / retries needed | 0 / 0 | 0 / 0 | same |

Accuracy per true severity level:

| true severity | n | v1 | v2 |
| --- | ---: | ---: | ---: |
| low | 60 | 96.7% (58/60) | 98.3% (59/60) |
| medium | 25 | 100.0% (25/25) | 100.0% (25/25) |
| high | 15 | 80.0% (12/15) | 86.7% (13/15) |

The majority-class baseline (label everything `low`) is 60%. No row in either run came back
`unknown` or unparseable, and the chain never escalated a non-high event to `high` — the
two remaining errors are both *under*-calls, which is the failure direction that matters in
a SOC.

Full reports: [`results/eval_v1.md`](results/eval_v1.md),
[`results/eval_v2.md`](results/eval_v2.md),
[`results/compare_v1_v2.md`](results/compare_v1_v2.md) (per-row JSON alongside each).

## How it works

```
  raw log line
  "2026-12-27T02:25:31 src=10.0.147.163 type=endpoint Process python3
   spawned by bob attempted token impersonation to obtain SYSTEM on db-01"
        │
        ▼
  ┌───────────────────────────────────────────┐
  │ step 1  EXTRACT          qwen3.5:9b       │   who / what / where, as JSON.
  │                                           │   Severity is never mentioned here, so
  │   who   : bob                             │   the parse can't smuggle in a verdict.
  │   what  : token impersonation             │
  │   where : db-01                           │
  └───────────────────────────────────────────┘
        │  facts become the retrieval query, not the raw line
        ▼
  ┌───────────────────────────────────────────┐
  │ step 2  RETRIEVE    nomic-embed-text      │   top-k nearest runbook entries from
  │                     + Chroma (on disk)    │   8 SOC runbooks, cosine distance.
  │                                           │
  │   RB-004 Malware signature        0.3745  │
  │   RB-003 Privilege escalation     0.3791  │ ← the one that matters
  │   RB-008 Data exfiltration        0.3818  │
  └───────────────────────────────────────────┘
        │  facts + raw line + retrieved runbook text
        ▼
  ┌───────────────────────────────────────────┐
  │ step 3  CLASSIFY         qwen3.5:9b       │   Severity from the runbooks' own
  │                                           │   guidance; citations are filtered
  │   severity : high                         │   against what was actually retrieved,
  │   reason   : "...matches RB-003's         │   so the model cannot invent an ID.
  │               definition of privilege     │
  │               escalation..."              │
  │   action   : "Determine if escalation     │
  │               succeeded; revoke rights…"  │
  │   refs     : ["RB-003"]                   │
  └───────────────────────────────────────────┘
```

## Run it from a fresh clone

Prerequisites: Python 3.13 (built and measured on 3.13.0) and
[Ollama](https://ollama.com) running locally on `127.0.0.1:11434`.

```bash
git clone <this-repo> log-triage && cd log-triage

# 1. models (~7.9 GB total: qwen3.5:9b 7.6 GB for chat, nomic-embed-text 274 MB for retrieval)
ollama pull qwen3.5:9b
ollama pull nomic-embed-text

# 2. environment — chromadb is the only third-party dependency;
#    all Ollama calls go through the standard library
python3 -m venv .venv
.venv/bin/pip install chromadb

# 3. build the runbook index into ./chroma_db (8 entries, ~2s)
.venv/bin/python embed_runbooks.py
.venv/bin/python embed_runbooks.py --show        # verify: 8 documents

# 4. triage one line end to end, showing all three steps
.venv/bin/python triage.py --row 90 --n-runbooks 3
.venv/bin/python triage.py "2026-12-03T02:14:09 src=185.3.9.1 type=auth Failed password for admin from 185.3.9.1 port 54122 (attempt 17)"
```

`data/logs.csv` is committed, so you can skip generation; to rebuild it, run `.venv/bin/python generate_logs.py` — the
generator is seeded (`SEED = 42`) and reproduces the committed file byte for byte.

Reproducing the evaluation — **each full run takes 8–9 minutes** (100 rows, sequential):

```bash
.venv/bin/python evaluate.py --limit 5                            # ~30s smoke test first
.venv/bin/python evaluate.py --n-runbooks 2 --out-tag v1          # → results/eval_v1.{json,md}
.venv/bin/python evaluate.py --n-runbooks 3 --out-tag v2          # → results/eval_v2.{json,md}
.venv/bin/python compare_evals.py v1 v2 --out results/compare_v1_v2.md
```

The harness sends one request at a time, retries a failed row up to 3 times with 2s/4s/8s
backoff, and records any row that still fails as an error excluded from the accuracy
figures rather than silently dropping it.

## What I learned

**The retrieval cutoff was the bug, not the model.** v1 retrieved the top 2 runbooks and
missed 3 of 15 high-severity events. I assumed that was the 9B model being too cautious.
It wasn't — on row 90 (`token impersonation to obtain SYSTEM`), the correct runbook,
RB-003 *Privilege escalation*, ranked **third** at cosine distance 0.3791, behind RB-004
(0.3723) and RB-001 (0.3734). Losses of 0.0068 and 0.0057. The right guidance was sitting
just outside the cutoff, so the model was asked to classify a privilege-escalation event
using the malware and failed-login runbooks, and it said so in its own reasoning: *"does
not match the specific criteria for RB-004 or RB-001, and lacks sufficient context."*
Given the wrong context, it correctly declined to escalate and returned `medium`.

Widening retrieval to 3 entries fixed row 90 and row 93, cost 0.39s per line, and broke
nothing — 2 rows changed verdict, both wrong→right. Because the 8 runbooks sit so close
together in embedding space (the misses were decided in the third decimal place), top-2
was effectively a coin flip on which of several near-tied entries made it in. The general
lesson I'll carry forward: **when a RAG system under-calls, check whether the evidence was
retrieved at all before blaming the model.** Logging the retrieved IDs and distances on
every row is what made this diagnosable at all, and it took one measurement to find —
after I'd already written off the retrieval weakness as harmless without measuring it.

**A second, narrower finding:** the extract step's `who`/`what`/`where` schema has nowhere
to put a count. Row 18's line ends in `(attempt 4)`, but the extracted fact is just
`"sudo command failed due to user not in sudoers"`. The raw line is still passed to the
classifier, so the count is technically available — it just isn't where the model is
looking.

## Limitations

I'd want all three of these fixed before trusting any of the numbers above.

- **The data is synthetic.** `generate_logs.py` writes all 100 lines from templates, and
  the ground-truth label is the template that produced each line — so the labels are
  exact, but they're also the *only* interpretation. Real logs are messier, ambiguous, and
  arrive with context from surrounding events that a single-line classifier can't see. The
  generator deliberately overlaps wording across severities so no single keyword gives the
  label away, but I wrote both the logs and the runbooks, which risks an invisible shared
  vocabulary that inflates retrieval quality. **97% here is not 97% on real traffic.**
- **The high-severity sample is 15 rows.** That's the class that actually matters, and the
  class the evaluation is weakest on. One row is 6.7 percentage points of recall, so the
  v1→v2 improvement in high recall (+6.7 pp) is literally a single event changing its mind.
  The headline accuracy figure is also dominated by the 60 easy `low` rows. Treat 95%→97%
  as a direction, not a measurement — it isn't a big enough sample to be confident the
  improvement generalizes.
- **Local-model latency rules out real-time use.** 5.42s per line in a warm sequential
  loop, 9.0 minutes for 100 rows, and ~8s for a cold single-line invocation including
  model load. Three round trips per line (extract → embed → classify) is the cost of the
  structure. A real SOC ingests thousands of events a minute, so this is a batch or
  triage-queue tool at best. It also means every experiment costs ~9 minutes, which is why
  there are two runs here and not twenty.
- **One model, one seed, no repeats.** Every number comes from a single pass of
  `qwen3.5:9b` at temperature 0. No variance estimate, no second model for comparison.

## What I'd do next

1. **Tighten RB-003's wording.** Both remaining misses (rows 18 and 26) are
   `user NOT in sudoers` events predicted `medium`, and in both the model's reasoning
   quotes RB-003's own carve-out: *"A single failed `sudo` by an engineer on their own
   workstation can be medium after the user confirms it."* The lines say `(attempt 4)` and
   `(attempt 2)` — neither is a single attempt, and neither user has confirmed anything —
   so the carve-out's preconditions aren't met, but the model applies it anyway. I'd make
   the conditions explicit and unmeetable-by-default ("`medium` **only** after the user has
   confirmed, and only for a first attempt; otherwise `high`"), add the attempt count to
   the extract schema so the condition is checkable, then re-run. That's a falsifiable
   prediction: if the wording is the cause, accuracy should go to 99%.
2. **Test on a public dataset.** Synthetic data is the biggest threat to these numbers.
   Re-running against real labelled logs — LANL's auth dataset, the HDFS log set, or a
   CIC-IDS capture summarized to one line per event — would show how much of the 97%
   survives contact with vocabulary I didn't write. I'd expect a substantial drop, and the
   size of the drop is the interesting result.
3. Beyond that: a variance estimate (5 runs at the same settings), a no-retrieval ablation
   to confirm the runbooks are actually earning the latency they cost, and a retrieval-only
   metric (is the correct runbook in the top-k?) scored separately from end-to-end
   accuracy, so the next failure can be localized without reading per-row JSON.

## Repo layout

| file | what it does |
| --- | --- |
| `generate_logs.py` | Builds `data/logs.csv`: 100 seeded synthetic log lines, 60 low / 25 medium / 15 high. |
| `data/runbooks.md` | 8 SOC runbooks (`## RB-NNN`), each with meaning, severity guidance, and response. |
| `embed_runbooks.py` | Embeds each runbook into Chroma via `nomic-embed-text`; `--show` lists what's stored. |
| `triage_one.py` | Session-1 single-call baseline, plus the shared Ollama `chat()` and JSON-recovery helpers. |
| `triage.py` | The 3-step chain: extract → retrieve → classify. |
| `evaluate.py` | Scores the chain over all 100 rows with retry/backoff; writes `results/eval_<tag>.{json,md}`. |
| `compare_evals.py` | Diffs two runs into a side-by-side table and a per-row changed-verdict list. |

`.venv/` and `chroma_db/` are generated and git-ignored; rebuild both with the commands above.
