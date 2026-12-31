"""Embed data/runbooks.md into a local Chroma collection using Ollama's nomic-embed-text.

Each `## RB-NNN <title>` section of the runbook becomes one document.
Everything stays on 127.0.0.1: Ollama for embeddings, Chroma on disk in ./chroma_db.

Usage:
  .venv/bin/python embed_runbooks.py          # build (or rebuild) the collection
  .venv/bin/python embed_runbooks.py --show   # list what is stored
"""

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

import chromadb

OLLAMA_URL = "http://127.0.0.1:11434"
EMBED_MODEL = "nomic-embed-text"
ROOT = Path(__file__).parent
RUNBOOKS_PATH = ROOT / "data" / "runbooks.md"
CHROMA_DIR = ROOT / "chroma_db"
COLLECTION_NAME = "runbooks"

# nomic-embed-text is trained with task prefixes; using them improves retrieval.
DOC_PREFIX = "search_document: "
QUERY_PREFIX = "search_query: "


def embed(texts, prefix):
    """Embed a list of strings with nomic-embed-text via local Ollama."""
    payload = {"model": EMBED_MODEL, "input": [prefix + t for t in texts]}
    req = urllib.request.Request(f"{OLLAMA_URL}/api/embed",
                                 data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            vectors = json.load(resp)["embeddings"]
    except urllib.error.URLError as e:
        sys.exit(f"Could not reach Ollama at {OLLAMA_URL}: {e}")
    if len(vectors) != len(texts):
        sys.exit(f"Expected {len(texts)} embeddings, got {len(vectors)}")
    return vectors


def embed_documents(texts):
    return embed(texts, DOC_PREFIX)


def embed_query(text):
    return embed([text], QUERY_PREFIX)[0]


def parse_runbooks(path=RUNBOOKS_PATH):
    """Split runbooks.md into {id, title, text} chunks, one per `## RB-NNN` heading."""
    text = path.read_text()
    matches = list(re.finditer(r"^## (RB-\d+) (.+)$", text, flags=re.MULTILINE))
    if not matches:
        sys.exit(f"No `## RB-NNN` sections found in {path}")
    chunks = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[m.end():end].strip()
        chunks.append({
            "id": m.group(1),
            "title": m.group(2).strip(),
            "text": f"{m.group(1)} {m.group(2).strip()}\n{body}",
        })
    return chunks


def get_collection():
    """Open the persistent Chroma collection (cosine distance, no auto-embedding)."""
    client = chromadb.PersistentClient(path=str(CHROMA_DIR))
    return client.get_or_create_collection(
        name=COLLECTION_NAME,
        embedding_function=None,  # we supply vectors from Ollama ourselves
        metadata={"hnsw:space": "cosine"},
    )


def build():
    chunks = parse_runbooks()
    client = chromadb.PersistentClient(path=str(CHROMA_DIR))
    try:  # rebuild from scratch so edits to runbooks.md never leave stale docs behind
        client.delete_collection(COLLECTION_NAME)
    except Exception:
        pass
    collection = get_collection()
    collection.add(
        ids=[c["id"] for c in chunks],
        documents=[c["text"] for c in chunks],
        embeddings=embed_documents([c["text"] for c in chunks]),
        metadatas=[{"title": c["title"], "source": "data/runbooks.md"} for c in chunks],
    )
    print(f"Embedded {collection.count()} runbook entries with {EMBED_MODEL} "
          f"into {CHROMA_DIR}/ (collection '{COLLECTION_NAME}')")
    for c in chunks:
        print(f"  {c['id']}  {c['title']}")


def show():
    collection = get_collection()
    got = collection.get(include=["metadatas", "documents"])
    print(f"{collection.count()} documents in '{COLLECTION_NAME}':")
    for doc_id, meta, doc in zip(got["ids"], got["metadatas"], got["documents"]):
        print(f"  {doc_id}  {meta.get('title', '')}  ({len(doc)} chars)")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--show", action="store_true", help="list stored entries instead of rebuilding")
    args = ap.parse_args()
    show() if args.show else build()


if __name__ == "__main__":
    main()
