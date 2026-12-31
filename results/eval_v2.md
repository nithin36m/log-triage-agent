# Triage chain evaluation - v2

- **Run**: 2026-12-31T21:01:12+00:00
- **Chat model**: `qwen3.5:9b` (local Ollama, temperature 0)
- **Embeddings**: `nomic-embed-text` -> Chroma collection `runbooks` (8 runbook entries)
- **Chain**: extract facts -> retrieve 3 runbooks -> classify
- **Dataset**: `data/logs.csv`, 100 labelled rows
- **Concurrency**: 1 request at a time; up to 3 retries with 2s, 4s, 8s backoff

## Headline

| metric | value |
| --- | --- |
| Overall accuracy | **97.0%** (97/100) |
| High-severity false-positive rate | **0.0%** (0/85) |
| Avg seconds per log line | **5.42s** |
| Errored rows | 0 |
| Rows needing a retry | 0 |

## Accuracy per severity level

| true severity | n | correct | accuracy |
| --- | ---: | ---: | ---: |
| low | 60 | 59 | 98.3% |
| medium | 25 | 25 | 100.0% |
| high | 15 | 13 | 86.7% |

## Confusion summary

Rows are the ground truth, columns are what the chain predicted.

| true \ predicted | low | medium | high | unknown | total |
| --- | ---: | ---: | ---: | ---: | ---: |
| **low** | 59 | 1 | 0 | 0 | 60 |
| **medium** | 0 | 25 | 0 | 0 | 25 |
| **high** | 0 | 2 | 13 | 0 | 15 |

## High severity as the positive class

- False-positive rate: **0.0%** - 0 of 85 non-high rows were escalated to high.
- Precision: 100.0% (13 true highs out of 13 predicted high).
- Recall: 86.7% - 2 genuine high-severity event(s) were missed.

## Timing

- Average: **5.42s** per log line (3 model calls: extract, embed, classify).
- Median 5.39s, fastest 4.27s, slowest 7.06s.
- Total wall clock: 9.0 min for 100 rows.

## Misclassified rows (3)

| row | true | predicted | runbooks cited | log line |
| ---: | --- | --- | --- | --- |
| 18 | high | medium | RB-003 | 2026-12-26T20:37:42 src=10.1.108.31 type=endpoint sudo: heidi : user NOT in sudoers ; COMMAN... |
| 26 | high | medium | RB-003 | 2026-12-16T15:28:21 src=10.1.247.15 type=endpoint sudo: ivan : user NOT in sudoers ; COMMAND... |
| 54 | low | medium | RB-005 | 2026-12-09T15:40:53 src=10.2.41.96 type=network VPN session established for oscar from Toron... |

