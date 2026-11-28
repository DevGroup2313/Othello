"""Deterministic text and link helpers for Stage 2 and the matching stages.

Nothing here uses a model. It covers link cleaning (for exact dedup), headline
normalisation and fingerprints, keyword extraction, MinHash signatures (for
near-duplicate detection) and TF-IDF cosine similarity (the no-model way to
compare headlines when embeddings are switched off).
"""

from __future__ import annotations

import hashlib
import html
import math
import random
import re
import struct
import unicodedata
from collections import Counter
from typing import Iterable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# ------------------------------------------------------------------ links

TRACKING_PARAMS = frozenset({
    "fbclid", "gclid", "gclsrc", "dclid", "msclkid", "yclid", "igshid", "mc_cid", "mc_eid",
    "_ga", "_gl", "ref_src", "ref_url", "cmpid", "ito", "ocid", "ncid", "smid", "smtyp",
    "sr_share", "wt.mc_id", "wt_mc_id", "guccounter", "taid", "icid", "int_cmp", "xtor",
    "__twitter_impression", "mkt_tok", "oly_anon_id", "oly_enc_id", "rb_clickid", "s_cid",
})
TRACKING_PREFIXES = ("utm_", "ns_", "guce_", "at_", "pk_", "hsa_", "vero_", "_hs")
X_HOSTS = frozenset({"x.com", "twitter.com", "mobile.twitter.com", "mobile.x.com"})
_STATUS_RE = re.compile(r"^/(?:i/web|i|[^/]+)/status(?:es)?/(\d+)")


def is_tracking_param(name: str) -> bool:
    key = name.strip().lower()
    return key in TRACKING_PARAMS or key.startswith(TRACKING_PREFIXES)


def clean_url(url: str) -> str:
    """Normalise a link so that copies of the same page produce the same text.

    Lower-cases the host, drops "www.", default ports, fragments, trailing
    slashes and tracking parameters, and sorts the remaining parameters. Links
    to X/Twitter posts reduce to the post number; TikTok links lose their query.
    The original link is always kept separately for display.
    """
    raw = (url or "").strip()
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        return raw
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return raw
    host = parts.hostname.lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if len(path) > 1:
        path = path.rstrip("/") or "/"
    pairs = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not is_tracking_param(k)]
    if host in X_HOSTS:
        host, pairs = "x.com", []
        match = _STATUS_RE.match(path)
        if match:
            path = f"/i/status/{match.group(1)}"
    elif host == "tiktok.com" or host.endswith(".tiktok.com"):
        pairs = []
    netloc = host if port in (None, 80, 443) else f"{host}:{port}"
    return urlunsplit(("https", netloc, path, urlencode(sorted(pairs), doseq=True), ""))


def url_hash(cleaned_url: str) -> str:
    return hashlib.sha256(cleaned_url.encode("utf-8")).hexdigest()


def domain_of(url: str) -> str:
    try:
        host = (urlsplit((url or "").strip()).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""
    if host.startswith("www."):
        host = host[4:]
    return "x.com" if host in X_HOSTS else host


def is_http_url(url: str | None) -> bool:
    try:
        parts = urlsplit((url or "").strip())
    except ValueError:
        return False
    return parts.scheme.lower() in ("http", "https") and bool(parts.hostname)


# ------------------------------------------------------------------ headlines

_TAG_RE = re.compile(r"<[^>]+>")
_SUFFIX_SEPARATORS = (" - ", " | ", " – ", " — ", " :: ")


def clean_headline(text: str | None) -> str:
    """Remove markup and entities and collapse white space."""
    stripped = html.unescape(_TAG_RE.sub(" ", text or ""))
    return " ".join(stripped.split())


def normalize_text(text: str | None) -> str:
    """Case-fold and replace punctuation, symbols and control characters with spaces."""
    folded = unicodedata.normalize("NFKC", text or "").casefold()
    kept = "".join(" " if unicodedata.category(ch)[0] in "PSZC" else ch for ch in folded)
    return " ".join(kept.split())


def strip_outlet_suffix(headline: str, outlet_names: Iterable[str | None], domain: str = "") -> str:
    """Drop a trailing " - Outlet Name" when it names the publishing outlet."""
    keys = {normalize_text(n) for n in outlet_names if n}
    keys.discard("")
    label = domain.split(".")[0] if domain else ""
    for sep in _SUFFIX_SEPARATORS:
        idx = headline.rfind(sep)
        if idx <= 0:
            continue
        suffix = normalize_text(headline[idx + len(sep):])
        rest = headline[:idx].strip()
        if not suffix or len(rest.split()) < 3:
            continue
        matches = (
            suffix in keys
            or any(k.startswith(suffix + " ") or suffix.startswith(k + " ") for k in keys)
            or (label and suffix.replace(" ", "") == label)
        )
        if matches:
            return rest
    return headline


def fingerprint(headline: str) -> str:
    """Content fingerprint: a hash of the normalised headline."""
    return hashlib.sha256(normalize_text(headline).encode("utf-8")).hexdigest()[:32]


# ------------------------------------------------------------------ tokens and keywords

# Scripts written without spaces between words are split into character pairs.
_NO_SPACE_SCRIPT_RE = re.compile(
    "[぀-ヿ㐀-䶿一-鿿豈-﫿"
    "฀-๿຀-໿က-႟ក-៿]"
)

STOPWORDS = {
    "en": set("""a about above after again against all am amid an and any are as at be because been
        before being below between both but by can could did do does doing down during each few for from
        further had has have having he her here hers him his how i if in into is it its just me more most
        my no nor not now of off on once only or other our out over own same she should so some such than
        that the their them then there these they this those through to too under until up very via was we
        were what when where which while who whom why will with would you your says said say new news
        latest live update updates report reports video watch""".split()),
    "es": set("""el la los las un una unos unas de del al y o en que por para con sin sobre se su sus es
        son fue ha han como más pero lo le les ya este esta estos estas ese esa entre tras ante hasta
        desde muy también según dice dijo""".split()),
    "fr": set("""le la les un une des de du au aux et ou en dans sur pour par avec sans sous ce cette ces
        est sont a ont qui que se sa son ses leur leurs plus pas ne il elle ils elles nous vous après
        avant selon entre comme mais dit""".split()),
    "de": set("""der die das den dem des ein eine einer einen einem und oder in im auf für mit von vom zu
        zum zur ist sind war hat haben wird werden nicht sich bei nach aus über unter wie auch als an am
        es er sie wir ihr""".split()),
    "pt": set("""o a os as um uma de do da dos das em no na nos nas e ou que por para com sem sobre se seu
        sua é são foi ao aos mais mas como entre após diz""".split()),
    "it": set("""il lo la i gli le un uno una di del della dei delle a al alla da dal in nel nella su sul
        per con tra fra e o che è sono non si più ma come dopo""".split()),
}
ALL_STOPWORDS = frozenset().union(*STOPWORDS.values())


def tokens(text: str | None) -> list[str]:
    out: list[str] = []
    for word in normalize_text(text).split():
        if len(word) > 2 and _NO_SPACE_SCRIPT_RE.search(word):
            out.extend(word[i:i + 2] for i in range(len(word) - 1))
        else:
            out.append(word)
    return out


def keywords(text: str | None, lang: str | None = None) -> list[str]:
    """Content words: tokens minus stop words, very short words and one-digit numbers."""
    stop = (STOPWORDS["en"] | STOPWORDS[lang]) if lang in STOPWORDS else ALL_STOPWORDS
    result = []
    for tok in tokens(text):
        if tok in stop:
            continue
        if tok.isdigit():
            if len(tok) >= 2:
                result.append(tok)
        elif len(tok) >= 3 or _NO_SPACE_SCRIPT_RE.search(tok):
            result.append(tok)
    return result


# ------------------------------------------------------------------ shingles and MinHash

def shingles(text: str | None, k: int = 4) -> set[str]:
    norm = normalize_text(text)
    if not norm:
        return set()
    if len(norm) <= k:
        return {norm}
    return {norm[i:i + k] for i in range(len(norm) - k + 1)}


def jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


_MERSENNE_PRIME = (1 << 61) - 1
_MAX_32 = (1 << 32) - 1


def _stable_hash(value: str) -> int:
    return int.from_bytes(hashlib.blake2b(value.encode("utf-8"), digest_size=8).digest(), "little")


class MinHasher:
    """MinHash signatures with LSH banding, for finding near-duplicate headlines quickly."""

    def __init__(self, num_perm: int = 64, bands: int = 16, seed: int = 7):
        if num_perm % bands:
            raise ValueError("num_perm must be divisible by bands")
        rng = random.Random(seed)
        self.num_perm = num_perm
        self.bands = bands
        self.rows = num_perm // bands
        self._a = [rng.randrange(1, _MERSENNE_PRIME) for _ in range(num_perm)]
        self._b = [rng.randrange(0, _MERSENNE_PRIME) for _ in range(num_perm)]

    def signature(self, items: set[str]) -> list[int]:
        if not items:
            return [_MAX_32] * self.num_perm
        hashes = [_stable_hash(s) for s in items]
        return [min(((a * h + b) % _MERSENNE_PRIME) & _MAX_32 for h in hashes)
                for a, b in zip(self._a, self._b)]

    def band_keys(self, signature: list[int]) -> list[tuple[int, tuple[int, ...]]]:
        return [(i, tuple(signature[i * self.rows:(i + 1) * self.rows])) for i in range(self.bands)]

    def pack(self, signature: list[int]) -> bytes:
        return struct.pack(f"<{self.num_perm}I", *signature)

    def unpack(self, blob: bytes) -> list[int]:
        return list(struct.unpack(f"<{self.num_perm}I", blob))

    @staticmethod
    def estimate(sig_a: list[int], sig_b: list[int]) -> float:
        same = sum(1 for x, y in zip(sig_a, sig_b) if x == y)
        return same / len(sig_a) if sig_a else 0.0


# ------------------------------------------------------------------ TF-IDF cosine

class TfidfModel:
    """A small TF-IDF model over keyword lists, with cosine similarity."""

    def __init__(self, documents: Iterable[list[str]]):
        df: Counter = Counter()
        n = 0
        for doc in documents:
            n += 1
            df.update(set(doc))
        self.n_docs = n
        self.idf = {term: math.log((1 + n) / (1 + count)) + 1.0 for term, count in df.items()}
        self._default_idf = math.log(1 + n) + 1.0

    def vector(self, doc: list[str]) -> dict[str, float]:
        counts = Counter(doc)
        vec = {t: (1 + math.log(c)) * self.idf.get(t, self._default_idf) for t, c in counts.items()}
        norm = math.sqrt(sum(v * v for v in vec.values()))
        return {t: v / norm for t, v in vec.items()} if norm else {}


def cosine_sparse(a: dict[str, float], b: dict[str, float]) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(v * b.get(t, 0.0) for t, v in a.items())
