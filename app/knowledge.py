"""Product knowledge retrieval.

The knowledge base is ~5 markdown files. We chunk by heading and rank with BM25: deterministic,
zero-cost, no extra vendor, and exact on product codes / numbers (where embeddings are weakest).
docs/03-model-selection.md covers when to swap in an embedding model.
"""
import json
import math
import re
from collections import Counter
from functools import lru_cache

from . import config

_TOKEN = re.compile(r"[a-z0-9₹%.]+")
STOP = set("the a an and or of to for in on is are be with by it this that as at from your you we our".split())


def _tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in STOP]


@lru_cache(maxsize=1)
def chunks() -> list[dict]:
    out = []
    for path in sorted(config.KNOWLEDGE_DIR.glob("*.md")):
        doc = path.read_text(encoding="utf-8")
        title = path.stem
        current, buf = title, []
        for line in doc.splitlines():
            if line.startswith("## "):
                if buf:
                    out.append({"source": path.name, "section": current, "text": "\n".join(buf).strip()})
                current, buf = line[3:].strip(), [line]
            else:
                buf.append(line)
        if buf:
            out.append({"source": path.name, "section": current, "text": "\n".join(buf).strip()})
    for c in out:
        c["tokens"] = _tokens(c["section"] + " " + c["text"])
    return [c for c in out if c["text"]]


def reload() -> None:
    chunks.cache_clear()
    allowed_numbers.cache_clear()
    universities.cache_clear()


def search(query: str, k: int = 3) -> list[dict]:
    docs = chunks()
    n = len(docs)
    avgdl = sum(len(d["tokens"]) for d in docs) / max(n, 1)
    df = Counter(t for d in docs for t in set(d["tokens"]))
    qt = _tokens(query)
    k1, b = 1.5, 0.75
    scored = []
    for d in docs:
        tf = Counter(d["tokens"])
        s = 0.0
        for t in qt:
            if t not in tf:
                continue
            idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
            s += idf * tf[t] * (k1 + 1) / (tf[t] + k1 * (1 - b + b * len(d["tokens"]) / avgdl))
        if s > 0:
            scored.append((s, d))
    scored.sort(key=lambda p: -p[0])
    return [{"source": d["source"], "section": d["section"], "text": d["text"], "score": round(s, 2)} for s, d in scored[:k]]


@lru_cache(maxsize=1)
def universities() -> dict:
    return json.loads((config.ROOT / "data" / "universities.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def allowed_numbers() -> set[str]:
    """Every number that appears in the knowledge base. Used by the hallucination guardrail."""
    text = " ".join(c["text"] for c in chunks()) + json.dumps(universities())
    return {normalise_number(n) for n in re.findall(r"\d+(?:\.\d+)?", text)}


def normalise_number(n: str) -> str:
    n = n.replace(",", "")
    try:
        f = float(n)
    except ValueError:
        return n
    return str(int(f)) if f == int(f) else str(f)


def full_text() -> str:
    return "\n\n".join(p.read_text(encoding="utf-8") for p in sorted(config.KNOWLEDGE_DIR.glob("*.md")))
