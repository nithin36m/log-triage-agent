"""Triage a single security log line with a local Ollama model.

Usage:
  python3 triage_one.py "2026-12-03T02:14:09,185.3.9.1,auth,Failed password ..."
  python3 triage_one.py --row 7          # use row 7 (0-based) of data/logs.csv
  python3 triage_one.py --model llama3.2:3b "..."

Prints JSON: {"severity": "low|medium|high", "reason": "...", "recommended_action": "..."}
"""

import argparse
import csv
import json
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

OLLAMA_URL = "http://127.0.0.1:11434"
PREFERRED_MODEL = "qwen3.5:9b"
CSV_PATH = Path(__file__).parent / "data" / "logs.csv"
SEVERITIES = ("low", "medium", "high")

PROMPT = """You are a security operations analyst triaging log events.
Classify the log line below.

Severity guide:
- low: routine activity (normal logins, page views, logouts, single typo'd password).
- medium: suspicious but not clearly malicious (repeated failed logins, account lockouts,
  logins at unusual hours or from unusual locations).
- high: likely attack or compromise (port scans, privilege escalation attempts,
  malware detections).

Respond with ONLY a JSON object, no other text, in exactly this shape:
{{"severity": "low|medium|high", "reason": "<one sentence>", "recommended_action": "<one sentence>"}}

Log line:
{log_line}
"""


def available_models():
    """Model names from `ollama list`, falling back to the HTTP API."""
    try:
        out = subprocess.run(["ollama", "list"], capture_output=True, text=True,
                             timeout=10, check=True).stdout
        names = [line.split()[0] for line in out.splitlines()[1:] if line.strip()]
        if names:
            return names
    except (OSError, subprocess.SubprocessError):
        pass
    with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=10) as resp:
        return [m["name"] for m in json.load(resp).get("models", [])]


def pick_model(models):
    if PREFERRED_MODEL in models:
        return PREFERRED_MODEL
    chat_models = [m for m in models if "embed" not in m]
    if not chat_models:
        sys.exit("No chat-capable Ollama model found (ollama list).")
    return chat_models[0]


def chat(model, prompt):
    """Send one user prompt to a local Ollama chat model and return the raw text reply."""
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "think": False,  # skip reasoning traces on models that support it
        "options": {"temperature": 0},
    }
    req = urllib.request.Request(f"{OLLAMA_URL}/api/chat",
                                 data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        return json.load(resp)["message"]["content"]


def call_ollama(model, log_line):
    return chat(model, PROMPT.format(log_line=log_line))


def extract_json(text):
    """Return the first JSON object in text, tolerating prose, code fences, <think> blocks."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    try:
        obj = json.loads(text.strip())
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            obj, _ = decoder.raw_decode(text, match.start())
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return obj
    raise ValueError(f"No JSON object found in model output: {text[:300]!r}")


def normalize(obj):
    severity = str(obj.get("severity", "")).strip().lower()
    if severity not in SEVERITIES:
        severity = next((s for s in SEVERITIES if s in severity), "unknown")
    return {
        "severity": severity,
        "reason": str(obj.get("reason", "")).strip(),
        "recommended_action": str(obj.get("recommended_action", "")).strip(),
    }


def row_to_line(row):
    return f"{row['timestamp']} src={row['source_ip']} type={row['event_type']} {row['message']}"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("log_line", nargs="?", help="raw log line to triage")
    ap.add_argument("--row", type=int, help="0-based row index from data/logs.csv instead")
    ap.add_argument("--model", help="Ollama model name (default: auto-pick)")
    args = ap.parse_args()

    if args.row is not None:
        with CSV_PATH.open(newline="") as f:
            log_line = row_to_line(list(csv.DictReader(f))[args.row])  # true_severity withheld
    elif args.log_line:
        log_line = args.log_line
    else:
        ap.error("give a log line or --row N")

    try:
        model = args.model or pick_model(available_models())
        raw = call_ollama(model, log_line)
    except urllib.error.URLError as e:
        sys.exit(f"Could not reach Ollama at {OLLAMA_URL}: {e}")

    try:
        result = normalize(extract_json(raw))
    except ValueError as e:
        result = {"severity": "unknown", "reason": str(e), "recommended_action": "review manually"}

    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
