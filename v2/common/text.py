"""Small text tools for grouping headlines and comparing claims (no model needed)."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter, defaultdict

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


NUMBER_WORDS = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8",
                "nine": "9", "ten": "10", "eleven": "11", "twelve": "12", "thirteen": "13", "fourteen": "14",
                "fifteen": "15", "sixteen": "16", "seventeen": "17", "eighteen": "18", "nineteen": "19", "twenty": "20",
                "thirty": "30", "forty": "40", "fifty": "50", "sixty": "60", "seventy": "70", "eighty": "80",
                "ninety": "90", "hundred": "100", "dozen": "12", "first": "1", "second": "2", "third": "3",
                "fourth": "4", "fifth": "5", "sixth": "6", "seventh": "7", "eighth": "8", "ninth": "9", "tenth": "10"}


def numbers(text: str, words_too: bool = False) -> set[str]:
    """Figures in a text, written the same way (1,200 and 1200 both become 1200). With words_too, a figure written
    as a word also counts ("three" is 3), so a claim that writes 3 for an article's "three" is not marked."""
    out = set()
    for m in re.findall(r"\d[\d,]*(?:\.\d+)?", text or ""):
        out.add(m.replace(",", ""))
    if words_too:
        for w in re.findall(r"[a-z]+", norm(text)):
            if w in NUMBER_WORDS:
                out.add(NUMBER_WORDS[w])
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


def similar_pairs(vecs: list[dict[str, float]], times: list, threshold: float, near) -> list[tuple[int, int]]:
    """Every pair whose cosine is at least `threshold` (above 0) and whose times are at most `near` apart; one without a
    time is near to all. Exactly what comparing every pair gives, for unit vectors, without comparing them all: two texts
    that share none of the weightiest words of one of them cannot be alike enough, so only those that share one are compared."""
    order = sorted(range(len(vecs)), key=lambda i: (times[i] is not None, times[i] if times[i] is not None else 0))
    rare = defaultdict(int)
    for v in vecs:
        for w in v:
            rare[w] += 1
    undated, dated = defaultdict(list), defaultdict(list)      # word -> the texts met so far that have it, oldest first
    pairs = []
    for i in order:
        v, t = vecs[i], times[i]
        left, met = sum(x * x for x in v.values()), set()
        for w in sorted(v, key=lambda w: rare[w]):
            if math.sqrt(max(left, 0.0)) < threshold - 1e-9:
                break                                           # the words left cannot reach the threshold by themselves
            left -= v[w] * v[w]
            met.update(undated.get(w, ()))
            if t is not None:
                for j in reversed(dated.get(w, ())):
                    if t - times[j] > near:
                        break
                    met.add(j)
        pairs += [(min(i, j), max(i, j)) for j in met if cosine(v, vecs[j]) >= threshold]
        for w in v:
            (undated if t is None else dated)[w].append(i)
    return pairs


def jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0
