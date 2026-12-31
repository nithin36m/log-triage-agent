"""Evaluate the 3-step RAG triage chain over every row of data/logs.csv.

Runs triage.triage() on all 100 labelled log lines, one request at a time (never
more than one concurrent request to Ollama), and reports:

  - overall accuracy
  - accuracy per true severity level
  - a confusion summary (true level x predicted level)
  - false-positive rate for high severity
  - average seconds per log line

Failed or timed-out requests are retried up to RETRIES times with exponential
backoff (2s, 4s, 8s); a row that still fails is recorded as an error, excluded
from the accuracy figures, and the run continues.

Outputs:
  results/eval_v1.json   full per-row records + metrics
  results/eval_v1.md     readable summary

Usage:
  .venv/bin/python evaluate.py                     # all rows, auto-picked model
  .venv/bin/python evaluate.py --limit 5           # smoke test on the first 5 rows
  .venv/bin/python evaluate.py --model llama3.2:3b
  .venv/bin/python evaluate.py --out-tag v2        # writes results/eval_v2.{json,md}
"""

import argparse
import csv
import json
import platform
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from embed_runbooks import COLLECTION_NAME, EMBED_MODEL, get_collection
from triage import N_RUNBOOKS, triage
from triage_one import SEVERITIES, available_models, pick_model, row_to_line

ROOT = Path(__file__).parent
CSV_PATH = ROOT / "data" / "logs.csv"
RESULTS_DIR = ROOT / "results"

RETRIES = 3                       # retries after the first attempt
BACKOFF = (2, 4, 8)               # seconds to wait before retry 1, 2, 3
PROGRESS_EVERY = 10               # print a progress line every N rows
LEVELS = list(SEVERITIES)         # low, medium, high
PRED_LEVELS = LEVELS + ["unknown"]  # a parsed-but-unusable verdict lands in "unknown"


# --- running the chain ------------------------------------------------------

def triage_with_retry(log_line, model, n_runbooks, retries=RETRIES, backoff=BACKOFF,
                      sleep=time.sleep, log=print):
    """Run the chain on one line, retrying transient failures with exponential backoff.

    Returns (result, attempts, error). On success error is None; on final failure
    result is None and error is a short description of the last exception.
    """
    last_error = None
    for attempt in range(1, retries + 2):
        try:
            return triage(log_line, model, n_runbooks), attempt, None
        except KeyboardInterrupt:
            raise
        except (Exception, SystemExit) as exc:   # SystemExit: helpers sys.exit on Ollama errors
            last_error = f"{type(exc).__name__}: {exc}".strip() or type(exc).__name__
            if attempt <= retries:
                wait = backoff[min(attempt, len(backoff)) - 1]
                log(f"    attempt {attempt} failed ({last_error}); retrying in {wait}s")
                sleep(wait)
    return None, retries + 1, last_error


def run_rows(rows, model, n_runbooks, progress_every=PROGRESS_EVERY):
    """Triage every row sequentially. Returns the per-row records."""
    records = []
    total = len(rows)
    started = time.time()

    for i, row in enumerate(rows):
        log_line = row_to_line(row)          # true_severity is never shown to the model
        truth = row["true_severity"].strip().lower()

        t0 = time.perf_counter()
        result, attempts, error = triage_with_retry(log_line, model, n_runbooks)
        elapsed = time.perf_counter() - t0

        record = {
            "row": i,
            "log_line": log_line,
            "event_type": row.get("event_type", ""),
            "true_severity": truth,
            "predicted_severity": None,
            "correct": None,
            "seconds": round(elapsed, 2),
            "attempts": attempts,
            "error": error,
        }
        if result is not None:
            verdict = result["verdict"]
            record.update(
                predicted_severity=verdict["severity"],
                correct=verdict["severity"] == truth,
                facts=result["facts"],
                retrieved=[{"id": rb["id"], "distance": rb["distance"]}
                           for rb in result["retrieved"]],
                reason=verdict["reason"],
                recommended_action=verdict["recommended_action"],
                runbook_refs=verdict["runbook_refs"],
            )
        records.append(record)

        if (i + 1) % progress_every == 0 or (i + 1) == total:
            done = i + 1
            scored = [r for r in records if r["error"] is None]
            hits = sum(1 for r in scored if r["correct"])
            avg = (time.time() - started) / done
            eta = avg * (total - done)
            print(f"  [{done:3d}/{total}] acc {hits}/{len(scored)}"
                  f"{'' if len(scored) == done else f' ({done - len(scored)} err)'}"
                  f"  avg {avg:.1f}s/row  eta {eta / 60:.1f} min", flush=True)

    return records


# --- metrics ----------------------------------------------------------------

def summarize(records):
    """Accuracy, per-level accuracy, confusion counts, high-severity FP rate, timing."""
    scored = [r for r in records if r["error"] is None]
    errors = [r for r in records if r["error"] is not None]
    hits = sum(1 for r in scored if r["correct"])

    per_level = {}
    for level in LEVELS:
        group = [r for r in scored if r["true_severity"] == level]
        correct = sum(1 for r in group if r["correct"])
        per_level[level] = {
            "n": len(group),
            "correct": correct,
            "accuracy": round(correct / len(group), 4) if group else None,
        }

    confusion = {t: {p: 0 for p in PRED_LEVELS} for t in LEVELS}
    for r in scored:
        pred = r["predicted_severity"] if r["predicted_severity"] in PRED_LEVELS else "unknown"
        confusion[r["true_severity"]][pred] += 1

    # high severity treated as the positive class
    tp = sum(1 for r in scored if r["true_severity"] == "high" and r["predicted_severity"] == "high")
    fp = sum(1 for r in scored if r["true_severity"] != "high" and r["predicted_severity"] == "high")
    fn = sum(1 for r in scored if r["true_severity"] == "high" and r["predicted_severity"] != "high")
    negatives = sum(1 for r in scored if r["true_severity"] != "high")

    high = {
        "true_positives": tp,
        "false_positives": fp,
        "false_negatives": fn,
        "actual_negatives": negatives,
        # share of non-high events wrongly escalated to high
        "false_positive_rate": round(fp / negatives, 4) if negatives else None,
        "precision": round(tp / (tp + fp), 4) if (tp + fp) else None,
        "recall": round(tp / (tp + fn), 4) if (tp + fn) else None,
    }

    times = [r["seconds"] for r in scored]
    timing = {
        "rows_timed": len(times),
        "avg_seconds_per_log_line": round(sum(times) / len(times), 2) if times else None,
        "median_seconds": round(sorted(times)[len(times) // 2], 2) if times else None,
        "min_seconds": round(min(times), 2) if times else None,
        "max_seconds": round(max(times), 2) if times else None,
        "total_seconds_scored_rows": round(sum(times), 1),
    }

    return {
        "n_rows": len(records),
        "n_scored": len(scored),
        "n_errors": len(errors),
        "n_retried": sum(1 for r in records if r["attempts"] > 1),
        "overall_accuracy": round(hits / len(scored), 4) if scored else None,
        "overall_correct": hits,
        "per_level_accuracy": per_level,
        "confusion": confusion,
        "high_severity": high,
        "timing": timing,
        "error_rows": [{"row": r["row"], "error": r["error"]} for r in errors],
    }


# --- reporting --------------------------------------------------------------

def pct(x):
    return "n/a" if x is None else f"{x * 100:.1f}%"


def format_console(s, meta):
    L = []
    A = L.append
    A("")
    A("=" * 62)
    A(f"EVALUATION  {meta['model']}  ({s['n_rows']} rows)")
    A("=" * 62)
    A("")
    A(f"Overall accuracy      {s['overall_correct']}/{s['n_scored']}  {pct(s['overall_accuracy'])}")
    if s["n_errors"]:
        A(f"Errored rows          {s['n_errors']} (excluded from accuracy)")
    A("")
    A("Accuracy per true severity")
    for level in LEVELS:
        d = s["per_level_accuracy"][level]
        A(f"  {level:<7} {d['correct']:>3}/{d['n']:<3}  {pct(d['accuracy'])}")
    A("")
    A("Confusion summary (rows = true, columns = predicted)")
    A(f"  {'true \\ pred':<13}" + "".join(f"{p:>9}" for p in PRED_LEVELS) + f"{'total':>9}")
    for level in LEVELS:
        row = s["confusion"][level]
        A(f"  {level:<13}" + "".join(f"{row[p]:>9}" for p in PRED_LEVELS)
          + f"{sum(row.values()):>9}")
    A("")
    h = s["high_severity"]
    A("High severity (positive class)")
    A(f"  false-positive rate  {pct(h['false_positive_rate'])}"
      f"  ({h['false_positives']} of {h['actual_negatives']} non-high rows escalated to high)")
    A(f"  precision            {pct(h['precision'])}   recall  {pct(h['recall'])}")
    A(f"  missed highs         {h['false_negatives']}")
    A("")
    t = s["timing"]
    A("Timing")
    A(f"  avg per log line     {t['avg_seconds_per_log_line']}s")
    A(f"  median / min / max   {t['median_seconds']}s / {t['min_seconds']}s / {t['max_seconds']}s")
    A(f"  wall clock           {meta['wall_seconds'] / 60:.1f} min")
    A("")
    return "\n".join(L)


def format_markdown(s, meta, records):
    L = []
    A = L.append
    A(f"# Triage chain evaluation - {meta['out_tag']}")
    A("")
    A(f"- **Run**: {meta['finished_at']}")
    A(f"- **Chat model**: `{meta['model']}` (local Ollama, temperature 0)")
    A(f"- **Embeddings**: `{meta['embed_model']}` -> Chroma collection "
      f"`{meta['collection']}` ({meta['runbook_docs']} runbook entries)")
    A(f"- **Chain**: extract facts -> retrieve {meta['n_runbooks']} runbooks -> classify")
    A(f"- **Dataset**: `data/logs.csv`, {s['n_rows']} labelled rows")
    A(f"- **Concurrency**: 1 request at a time; up to {RETRIES} retries "
      f"with {', '.join(f'{b}s' for b in BACKOFF)} backoff")
    A("")
    A("## Headline")
    A("")
    A("| metric | value |")
    A("| --- | --- |")
    A(f"| Overall accuracy | **{pct(s['overall_accuracy'])}** "
      f"({s['overall_correct']}/{s['n_scored']}) |")
    A(f"| High-severity false-positive rate | **{pct(s['high_severity']['false_positive_rate'])}** "
      f"({s['high_severity']['false_positives']}/{s['high_severity']['actual_negatives']}) |")
    A(f"| Avg seconds per log line | **{s['timing']['avg_seconds_per_log_line']}s** |")
    A(f"| Errored rows | {s['n_errors']} |")
    A(f"| Rows needing a retry | {s['n_retried']} |")
    A("")
    A("## Accuracy per severity level")
    A("")
    A("| true severity | n | correct | accuracy |")
    A("| --- | ---: | ---: | ---: |")
    for level in LEVELS:
        d = s["per_level_accuracy"][level]
        A(f"| {level} | {d['n']} | {d['correct']} | {pct(d['accuracy'])} |")
    A("")
    A("## Confusion summary")
    A("")
    A("Rows are the ground truth, columns are what the chain predicted.")
    A("")
    A("| true \\ predicted | " + " | ".join(PRED_LEVELS) + " | total |")
    A("| --- | " + " | ".join("---:" for _ in PRED_LEVELS) + " | ---: |")
    for level in LEVELS:
        row = s["confusion"][level]
        A(f"| **{level}** | " + " | ".join(str(row[p]) for p in PRED_LEVELS)
          + f" | {sum(row.values())} |")
    A("")
    h = s["high_severity"]
    A("## High severity as the positive class")
    A("")
    A(f"- False-positive rate: **{pct(h['false_positive_rate'])}** - "
      f"{h['false_positives']} of {h['actual_negatives']} non-high rows were escalated to high.")
    A(f"- Precision: {pct(h['precision'])} ({h['true_positives']} true highs out of "
      f"{h['true_positives'] + h['false_positives']} predicted high).")
    A(f"- Recall: {pct(h['recall'])} - {h['false_negatives']} genuine high-severity "
      f"event(s) were missed.")
    A("")
    t = s["timing"]
    A("## Timing")
    A("")
    A(f"- Average: **{t['avg_seconds_per_log_line']}s** per log line "
      f"(3 model calls: extract, embed, classify).")
    A(f"- Median {t['median_seconds']}s, fastest {t['min_seconds']}s, "
      f"slowest {t['max_seconds']}s.")
    A(f"- Total wall clock: {meta['wall_seconds'] / 60:.1f} min for {s['n_rows']} rows.")
    A("")

    misses = [r for r in records if r["error"] is None and not r["correct"]]
    A(f"## Misclassified rows ({len(misses)})")
    A("")
    if misses:
        A("| row | true | predicted | runbooks cited | log line |")
        A("| ---: | --- | --- | --- | --- |")
        for r in misses:
            line = r["log_line"].replace("|", "\\|")
            line = line if len(line) <= 95 else line[:92] + "..."
            A(f"| {r['row']} | {r['true_severity']} | {r['predicted_severity']} | "
              f"{', '.join(r.get('runbook_refs') or []) or '-'} | {line} |")
    else:
        A("None.")
    A("")

    if s["error_rows"]:
        A(f"## Errored rows ({len(s['error_rows'])})")
        A("")
        A("| row | error |")
        A("| ---: | --- |")
        for e in s["error_rows"]:
            A(f"| {e['row']} | {str(e['error']).replace('|', chr(92) + '|')} |")
        A("")
    return "\n".join(L)


def write_outputs(summary, meta, records, out_tag):
    RESULTS_DIR.mkdir(exist_ok=True)
    json_path = RESULTS_DIR / f"eval_{out_tag}.json"
    md_path = RESULTS_DIR / f"eval_{out_tag}.md"
    json_path.write_text(json.dumps(
        {"meta": meta, "summary": summary, "rows": records}, indent=2) + "\n")
    md_path.write_text(format_markdown(summary, meta, records) + "\n")
    return json_path, md_path


# --- main -------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--model", help="Ollama chat model (default: auto-pick)")
    ap.add_argument("--limit", type=int, help="only the first N rows (smoke test)")
    ap.add_argument("--n-runbooks", type=int, default=N_RUNBOOKS,
                    help=f"runbook entries to retrieve (default {N_RUNBOOKS})")
    ap.add_argument("--out-tag", default="v1", help="results/eval_<tag>.{json,md} (default v1)")
    args = ap.parse_args()

    with CSV_PATH.open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    if args.limit:
        rows = rows[: args.limit]

    model = args.model or pick_model(available_models())
    collection = get_collection()
    if collection.count() == 0:
        raise SystemExit("Runbook collection is empty - run: .venv/bin/python embed_runbooks.py")

    print(f"Evaluating {len(rows)} log lines with {model} "
          f"(1 request at a time, {args.n_runbooks} runbooks per line)")
    print("Progress every 10 rows:", flush=True)

    started = datetime.now(timezone.utc)
    t0 = time.time()
    try:
        records = run_rows(rows, model, args.n_runbooks)
    except KeyboardInterrupt:
        print("\nInterrupted - no partial results written.")
        raise SystemExit(130)
    wall = time.time() - t0

    meta = {
        "out_tag": args.out_tag,
        "started_at": started.isoformat(timespec="seconds"),
        "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "wall_seconds": round(wall, 1),
        "model": model,
        "embed_model": EMBED_MODEL,
        "collection": COLLECTION_NAME,
        "runbook_docs": collection.count(),
        "n_runbooks": args.n_runbooks,
        "dataset": "data/logs.csv",
        "max_concurrent_requests": 1,
        "retries": RETRIES,
        "backoff_seconds": list(BACKOFF),
        "python": platform.python_version(),
    }

    summary = summarize(records)
    print(format_console(summary, meta))
    json_path, md_path = write_outputs(summary, meta, records, args.out_tag)
    print(f"Wrote {json_path.relative_to(ROOT)} and {md_path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
