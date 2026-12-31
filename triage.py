"""Three-step RAG triage chain for a single security log line, fully local.

  step 1  extract  - pull structured facts (who / what / where) out of the raw line
  step 2  retrieve - fetch the 2 nearest runbook entries from the local Chroma collection
  step 3  classify - decide severity + action from the facts and the retrieved runbooks

Chat model and embeddings both come from Ollama on 127.0.0.1; Chroma is on disk in
./chroma_db. Nothing leaves the machine.

Usage:
  .venv/bin/python triage.py "2026-12-03T02:14:09 src=185.3.9.1 type=auth Failed password ..."
  .venv/bin/python triage.py --row 7            # row 7 (0-based) of data/logs.csv
  .venv/bin/python triage.py --row 7 --json     # final verdict only
  .venv/bin/python triage.py --model llama3.2:3b "..."

Run `.venv/bin/python embed_runbooks.py` first to build the runbook collection.
"""

import argparse
import csv
import json
import sys
import urllib.error
from pathlib import Path

from embed_runbooks import embed_query, get_collection
from triage_one import SEVERITIES, chat, extract_json, pick_model, available_models, row_to_line

CSV_PATH = Path(__file__).parent / "data" / "logs.csv"
N_RUNBOOKS = 2

EXTRACT_PROMPT = """You are a security log parser. Extract the facts from the log line below.

Return ONLY a JSON object, no other text, in exactly this shape:
{{"who": "<the user, account or process involved, or 'unknown'>",
 "what": "<the action or event that occurred, one short phrase>",
 "where": "<the host, IP, path or location involved, or 'unknown'>"}}

Describe only what the line states. Do not judge severity and do not add facts.

Log line:
{log_line}
"""

CLASSIFY_PROMPT = """You are a security operations analyst. Decide the severity of one event
and the action to take, using the extracted facts and the runbook excerpts below.

Extracted facts:
{facts}

Raw log line:
{log_line}

Runbook excerpts (the only guidance you may rely on):
{runbooks}

Follow the runbooks' severity guidance. Severity must be exactly one of: low, medium, high.
Cite the runbook IDs you actually used, e.g. ["RB-002"].

Return ONLY a JSON object, no other text, in exactly this shape:
{{"severity": "low|medium|high",
 "reason": "<one sentence, grounded in the facts and the runbook guidance>",
 "recommended_action": "<one sentence, the concrete next step>",
 "runbook_refs": ["RB-00N"]}}
"""


# --- step 1 -----------------------------------------------------------------

def extract_facts(model, log_line):
    """Step 1: raw log line -> {"who", "what", "where"}."""
    obj = extract_json(chat(model, EXTRACT_PROMPT.format(log_line=log_line)))
    return {k: str(obj.get(k, "unknown")).strip() or "unknown" for k in ("who", "what", "where")}


# --- step 2 -----------------------------------------------------------------

def retrieve_runbooks(facts, log_line, n=N_RUNBOOKS):
    """Step 2: embed the facts and return the n nearest runbook entries from Chroma."""
    collection = get_collection()
    if collection.count() == 0:
        sys.exit("Runbook collection is empty - run: .venv/bin/python embed_runbooks.py")
    query = f"{facts['what']} involving {facts['who']} on {facts['where']}. {log_line}"
    res = collection.query(
        query_embeddings=[embed_query(query)],
        n_results=min(n, collection.count()),
        include=["documents", "metadatas", "distances"],
    )
    return [
        {"id": doc_id, "title": meta.get("title", ""), "text": doc,
         "distance": round(float(dist), 4)}
        for doc_id, meta, doc, dist in zip(res["ids"][0], res["metadatas"][0],
                                           res["documents"][0], res["distances"][0])
    ]


# --- step 3 -----------------------------------------------------------------

def classify(model, facts, log_line, runbooks):
    """Step 3: facts + runbooks -> severity verdict with citations."""
    excerpts = "\n\n".join(f"[{rb['id']}] {rb['text']}" for rb in runbooks)
    raw = chat(model, CLASSIFY_PROMPT.format(facts=json.dumps(facts, indent=2),
                                             log_line=log_line, runbooks=excerpts))
    obj = extract_json(raw)

    severity = str(obj.get("severity", "")).strip().lower()
    if severity not in SEVERITIES:
        severity = next((s for s in SEVERITIES if s in severity), "unknown")

    refs = obj.get("runbook_refs") or []
    if isinstance(refs, str):
        refs = [refs]
    retrieved_ids = [rb["id"] for rb in runbooks]
    # keep only citations that were actually retrieved, so the model cannot invent an ID
    refs = [r for r in (str(x).strip().upper() for x in refs) if r in retrieved_ids]
    if not refs:
        refs = retrieved_ids[:1]

    return {
        "severity": severity,
        "reason": str(obj.get("reason", "")).strip(),
        "recommended_action": str(obj.get("recommended_action", "")).strip(),
        "runbook_refs": refs,
    }


# --- chain ------------------------------------------------------------------

def triage(log_line, model=None, n=N_RUNBOOKS):
    model = model or pick_model(available_models())
    facts = extract_facts(model, log_line)
    runbooks = retrieve_runbooks(facts, log_line, n)
    verdict = classify(model, facts, log_line, runbooks)
    return {"model": model, "log_line": log_line, "facts": facts,
            "retrieved": runbooks, "verdict": verdict}


def report(result, truth=None):
    """Human-readable view of all three steps."""
    out = [f"log      {result['log_line']}", f"model    {result['model']}", ""]
    f = result["facts"]
    out += ["step 1  extract facts",
            f"         who   : {f['who']}",
            f"         what  : {f['what']}",
            f"         where : {f['where']}", ""]
    out += [f"step 2  retrieve {len(result['retrieved'])} runbook entries"]
    out += [f"         {rb['id']}  {rb['title']}  (cosine distance {rb['distance']})"
            for rb in result["retrieved"]]
    out += ["", "step 3  classify"]
    out += [json.dumps(result["verdict"], indent=2)]
    if truth:
        v = result["verdict"]["severity"]
        out += ["", f"ground truth: {truth}   ({'match' if v == truth else 'MISMATCH'})"]
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("log_line", nargs="?", help="raw log line to triage")
    ap.add_argument("--row", type=int, help="0-based row index from data/logs.csv instead")
    ap.add_argument("--model", help="Ollama chat model (default: auto-pick)")
    ap.add_argument("--n-runbooks", type=int, default=N_RUNBOOKS,
                    help=f"runbook entries to retrieve (default {N_RUNBOOKS})")
    ap.add_argument("--json", action="store_true", help="print the final verdict JSON only")
    args = ap.parse_args()

    truth = None
    if args.row is not None:
        with CSV_PATH.open(newline="") as fh:
            row = list(csv.DictReader(fh))[args.row]
        log_line = row_to_line(row)      # true_severity is never shown to the model
        truth = row["true_severity"]
    elif args.log_line:
        log_line = args.log_line
    else:
        ap.error("give a log line or --row N")

    try:
        result = triage(log_line, args.model, args.n_runbooks)
    except urllib.error.URLError as e:
        sys.exit(f"Could not reach Ollama: {e}")
    except ValueError as e:
        sys.exit(f"Model did not return usable JSON: {e}")

    print(json.dumps(result["verdict"], indent=2) if args.json else report(result, truth))


if __name__ == "__main__":
    main()
