"""Small text tools for grouping headlines and comparing claims (no model needed)."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter

STOP = set("""a an the and or but if then of to in on at by for from with without about as is are was were be been being has
have had do does did not no this that these those it its they them their there here what which who whom whose when where why
how after before over under into out up down off than too very can could will would should may might must also just more most
new says say said amid via vs against during per while some any all each other such only own same so than s t
le la les un une des de du et en au aux pour par sur dans est el los las y del que se por con para""".split())


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").lower()
    text = re.sub(r"[‘’‛′]", "'", text)
    return re.sub(r"[“”„″]", '"', text)


def words(text: str) -> list[str]:
    return [w for w in re.findall(r"[^\W\d_]{3,}|\d+(?:[.,]\d+)?", norm(text)) if w not in STOP]


def numbers(text: str) -> set[str]:
    """Figures in a text, written the same way (1,200 and 1200 both become 1200)."""
    out = set()
    for m in re.findall(r"\d[\d,]*(?:\.\d+)?", text or ""):
        out.add(m.replace(",", ""))
    return out


def tfidf_vectors(texts: list[str]) -> list[dict[str, float]]:
    docs = [Counter(words(t)) for t in texts]
    df = Counter(w for d in docs for w in d)
    n = len(docs)
    vecs = []
    for d in docs:
        v = {w: (1 + math.log(c)) * math.log((1 + n) / (1 + df[w])) for w, c in d.items()}
        length = math.sqrt(sum(x * x for x in v.values())) or 1.0
        vecs.append({w: x / length for w, x in v.items()})
    return vecs


def cosine(a: dict[str, float], b: dict[str, float]) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(x * b.get(w, 0.0) for w, x in a.items())


def jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0
