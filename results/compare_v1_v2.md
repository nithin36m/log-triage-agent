# Evaluation comparison - v1 vs v2

- **v1**: 2 runbooks per line, `qwen3.5:9b`, 2026-12-31T20:47:49+00:00
- **v2**: 3 runbooks per line, `qwen3.5:9b`, 2026-12-31T21:01:12+00:00
- Dataset: `data/logs.csv`, 100 rows, 1 request at a time

## Headline

| metric | v1 | v2 | change |
| --- | ---: | ---: | ---: |
| Overall accuracy | 95.0% (95/100) | 97.0% (97/100) | +2.0 pp |
| High FP rate | 0.0% (0/85) | 0.0% (0/85) | same |
| High recall | 80.0% | 86.7% | +6.7 pp |
| High precision | 100.0% | 100.0% | same |
| Missed highs | 3 | 2 | -1 |
| Avg sec / log line | 5.03s | 5.42s | +0.39s |
| Wall clock | 8.4 min | 9.0 min | +0.6 min |
| Errored rows | 0 | 0 | same |

## Accuracy per severity level

| true severity | n | v1 | v2 | change |
| --- | ---: | ---: | ---: | ---: |
| low | 60 | 58/60 (96.7%) | 59/60 (98.3%) | +1.7 pp |
| medium | 25 | 25/25 (100.0%) | 25/25 (100.0%) | same |
| high | 15 | 12/15 (80.0%) | 13/15 (86.7%) | +6.7 pp |

## Confusion summary

**v1** (rows = true, columns = predicted)

| true \ pred | low | medium | high | unknown | total |
| --- | ---: | ---: | ---: | ---: | ---: |
| **low** | 58 | 2 | 0 | 0 | 60 |
| **medium** | 0 | 25 | 0 | 0 | 25 |
| **high** | 0 | 3 | 12 | 0 | 15 |

**v2** (rows = true, columns = predicted)

| true \ pred | low | medium | high | unknown | total |
| --- | ---: | ---: | ---: | ---: | ---: |
| **low** | 59 | 1 | 0 | 0 | 60 |
| **medium** | 0 | 25 | 0 | 0 | 25 |
| **high** | 0 | 2 | 13 | 0 | 15 |

## What moved

- Rows whose predicted severity changed: **2** of 100
- Fixed by v2 (wrong -> right): **2** - rows 90, 93
- Broken by v2 (right -> wrong): **0**
- Still wrong in both: **3** - rows 18, 26, 54

### Rows wrong in at least one run (5)

| row | true | v1 pred | v1 runbooks | v2 pred | v2 runbooks | outcome |
| ---: | --- | --- | --- | --- | --- | --- |
| 18 | high | medium | RB-003, RB-001 | medium | RB-003, RB-001, RB-004 | still wrong |
| 26 | high | medium | RB-003, RB-004 | medium | RB-003, RB-004, RB-001 | still wrong |
| 54 | low | medium | RB-005, RB-004 | medium | RB-005, RB-004, RB-002 | still wrong |
| 90 | high | medium | RB-004, RB-001 | high | RB-004, RB-003, RB-008 | fixed |
| 93 | low | medium | RB-007, RB-005 | low | RB-007, RB-005, RB-001 | fixed |

