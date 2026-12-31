"""Compare two evaluation runs produced by evaluate.py.

Reads results/eval_<a>.json and results/eval_<b>.json, prints a side-by-side
table of every headline metric with deltas, and lists the rows whose verdict
changed between the two runs.

Usage:
  .venv/bin/python compare_evals.py v1 v2
  .venv/bin/python compare_evals.py v1 v2 --out results/compare_v1_v2.md
"""

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).parent
RESULTS_DIR = ROOT / "results"
LEVELS = ("low", "medium", "high")


def load(tag):
    path = RESULTS_DIR / f"eval_{tag}.json"
    if not path.exists():
        raise SystemExit(f"No such run: {path} (run evaluate.py --out-tag {tag})")
    return json.loads(path.read_text())


def pct(x):
    return "n/a" if x is None else f"{x * 100:.1f}%"


def delta_pct(a, b):
    """b - a as percentage points, signed."""
    if a is None or b is None:
        return "n/a"
    d = (b - a) * 100
    if abs(d) < 0.05:
        return "same"
    return f"{d:+.1f} pp"


def delta_num(a, b, unit="", invert=False):
    if a is None or b is None:
        return "n/a"
    d = b - a
    if abs(d) < 1e-9:
        return "same"
    return f"{d:+g}{unit}"


def rows_by_index(run):
    return {r["row"]: r for r in run["rows"]}


def build(a_tag, b_tag, A, B):
    sa, sb = A["summary"], B["summary"]
    ma, mb = A["meta"], B["meta"]
    L = []
    add = L.append

    add(f"# Evaluation comparison - {a_tag} vs {b_tag}")
    add("")
    add(f"- **{a_tag}**: {ma['n_runbooks']} runbooks per line, `{ma['model']}`, "
        f"{ma['finished_at']}")
    add(f"- **{b_tag}**: {mb['n_runbooks']} runbooks per line, `{mb['model']}`, "
        f"{mb['finished_at']}")
    add(f"- Dataset: `{ma['dataset']}`, {sa['n_rows']} rows, 1 request at a time")
    if ma["model"] != mb["model"]:
        add(f"- NOTE: the chat model differs between runs, so this is not a clean "
            f"single-variable comparison.")
    add("")

    add("## Headline")
    add("")
    add(f"| metric | {a_tag} | {b_tag} | change |")
    add("| --- | ---: | ---: | ---: |")
    add(f"| Overall accuracy | {pct(sa['overall_accuracy'])} "
        f"({sa['overall_correct']}/{sa['n_scored']}) | {pct(sb['overall_accuracy'])} "
        f"({sb['overall_correct']}/{sb['n_scored']}) | "
        f"{delta_pct(sa['overall_accuracy'], sb['overall_accuracy'])} |")
    ha, hb = sa["high_severity"], sb["high_severity"]
    add(f"| High FP rate | {pct(ha['false_positive_rate'])} "
        f"({ha['false_positives']}/{ha['actual_negatives']}) | "
        f"{pct(hb['false_positive_rate'])} "
        f"({hb['false_positives']}/{hb['actual_negatives']}) | "
        f"{delta_pct(ha['false_positive_rate'], hb['false_positive_rate'])} |")
    add(f"| High recall | {pct(ha['recall'])} | {pct(hb['recall'])} | "
        f"{delta_pct(ha['recall'], hb['recall'])} |")
    add(f"| High precision | {pct(ha['precision'])} | {pct(hb['precision'])} | "
        f"{delta_pct(ha['precision'], hb['precision'])} |")
    add(f"| Missed highs | {ha['false_negatives']} | {hb['false_negatives']} | "
        f"{delta_num(ha['false_negatives'], hb['false_negatives'])} |")
    add(f"| Avg sec / log line | {sa['timing']['avg_seconds_per_log_line']}s | "
        f"{sb['timing']['avg_seconds_per_log_line']}s | "
        f"{delta_num(sa['timing']['avg_seconds_per_log_line'], sb['timing']['avg_seconds_per_log_line'], 's')} |")
    add(f"| Wall clock | {ma['wall_seconds'] / 60:.1f} min | {mb['wall_seconds'] / 60:.1f} min | "
        f"{delta_num(round(ma['wall_seconds'] / 60, 1), round(mb['wall_seconds'] / 60, 1), ' min')} |")
    add(f"| Errored rows | {sa['n_errors']} | {sb['n_errors']} | "
        f"{delta_num(sa['n_errors'], sb['n_errors'])} |")
    add("")

    add("## Accuracy per severity level")
    add("")
    add(f"| true severity | n | {a_tag} | {b_tag} | change |")
    add("| --- | ---: | ---: | ---: | ---: |")
    for lvl in LEVELS:
        da, db = sa["per_level_accuracy"][lvl], sb["per_level_accuracy"][lvl]
        add(f"| {lvl} | {da['n']} | {da['correct']}/{da['n']} ({pct(da['accuracy'])}) | "
            f"{db['correct']}/{db['n']} ({pct(db['accuracy'])}) | "
            f"{delta_pct(da['accuracy'], db['accuracy'])} |")
    add("")

    add("## Confusion summary")
    add("")
    for tag, s in ((a_tag, sa), (b_tag, sb)):
        add(f"**{tag}** (rows = true, columns = predicted)")
        add("")
        cols = list(next(iter(s["confusion"].values())).keys())
        add("| true \\ pred | " + " | ".join(cols) + " | total |")
        add("| --- | " + " | ".join("---:" for _ in cols) + " | ---: |")
        for lvl in LEVELS:
            row = s["confusion"][lvl]
            add(f"| **{lvl}** | " + " | ".join(str(row[c]) for c in cols)
                + f" | {sum(row.values())} |")
        add("")

    # --- per-row movement --------------------------------------------------
    ra, rb = rows_by_index(A), rows_by_index(B)
    shared = sorted(set(ra) & set(rb))
    fixed, broke, still_wrong, changed_pred = [], [], [], []
    for i in shared:
        x, y = ra[i], rb[i]
        if x["error"] or y["error"]:
            continue
        if x["predicted_severity"] != y["predicted_severity"]:
            changed_pred.append(i)
        if not x["correct"] and y["correct"]:
            fixed.append(i)
        elif x["correct"] and not y["correct"]:
            broke.append(i)
        elif not x["correct"] and not y["correct"]:
            still_wrong.append(i)

    add("## What moved")
    add("")
    add(f"- Rows whose predicted severity changed: **{len(changed_pred)}** of {len(shared)}")
    add(f"- Fixed by {b_tag} (wrong -> right): **{len(fixed)}**"
        + (f" - rows {', '.join(map(str, fixed))}" if fixed else ""))
    add(f"- Broken by {b_tag} (right -> wrong): **{len(broke)}**"
        + (f" - rows {', '.join(map(str, broke))}" if broke else ""))
    add(f"- Still wrong in both: **{len(still_wrong)}**"
        + (f" - rows {', '.join(map(str, still_wrong))}" if still_wrong else ""))
    add("")

    interesting = sorted(set(fixed) | set(broke) | set(still_wrong))
    if interesting:
        add(f"### Rows wrong in at least one run ({len(interesting)})")
        add("")
        add(f"| row | true | {a_tag} pred | {a_tag} runbooks | {b_tag} pred | "
            f"{b_tag} runbooks | outcome |")
        add("| ---: | --- | --- | --- | --- | --- | --- |")
        for i in interesting:
            x, y = ra[i], rb[i]
            outcome = ("fixed" if i in fixed else "broken" if i in broke else "still wrong")
            add(f"| {i} | {x['true_severity']} | {x['predicted_severity']} | "
                f"{', '.join(r['id'] for r in x.get('retrieved', []))} | "
                f"{y['predicted_severity']} | "
                f"{', '.join(r['id'] for r in y.get('retrieved', []))} | {outcome} |")
        add("")

    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("a", help="baseline run tag, e.g. v1")
    ap.add_argument("b", help="comparison run tag, e.g. v2")
    ap.add_argument("--out", help="write markdown here (default results/compare_<a>_<b>.md)")
    args = ap.parse_args()

    A, B = load(args.a), load(args.b)
    md = build(args.a, args.b, A, B)
    print(md)
    out = Path(args.out) if args.out else RESULTS_DIR / f"compare_{args.a}_{args.b}.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text(md + "\n")
    print(f"\nWrote {out}")


if __name__ == "__main__":
    main()
