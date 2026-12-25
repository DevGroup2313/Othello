"""The headline translator: a program of its own, started when there are new headlines and closed again after them.

It reads one request a line from its input and writes its answers as lines, so the host needs no port for it:

    {"detect": [{"id": 1, "text": "...", "hint": "es" or "Spanish" or null, "hint_from": "its feed"}]}
        -> {"id": 1, "code": "es", "language": "Spanish", "language_from": "its feed"}
    {"translate": [{"id": 1, "text": "..."}]}
        -> {"id": 1, "en": "...", "note": null}
    each request ends with {"done": true}

Language: the feed's or GDELT's own word for it when the headline's letters agree with it, otherwise py3langid (BSD,
https://github.com/adbar/py3langid). Translation: MADLAD-400 3B (Google, Apache 2.0, https://arxiv.org/abs/2309.04662), in
CTranslate2's int8 form. It uses the processor only. Nothing here can reach the internet, and nothing is saved.
"""

from __future__ import annotations

import json
import os
import re
import sys

from .languages import NAMES, SAME, code_of, fits, name_of, numbers, script_of

MADE_BY = "MADLAD-400 3B"
SURE = 0.75          # below this, a language written in Latin letters is called unsure
WEAK = 0.2           # below this, it is not named at all
CLOSE = 0.3          # English at least this near the best guess is taken for English


_ID = None


def identifier():
    global _ID
    if _ID is None:
        from py3langid.langid import MODEL_DIR, MODEL_FILE, LanguageIdentifier
        _ID = LanguageIdentifier.from_model_file(MODEL_DIR / MODEL_FILE, norm_probs=True)
    return _ID


def detect(text: str, hint=None, hint_from: str | None = None) -> dict:
    script = script_of(text)
    given = code_of(hint)
    if given == "en" and script == "Latn" and len(text.split()) >= 5:
        best, sure = identifier().rank(text)[0]      # many sites leave their feed marked English whatever they write in
        if sure >= 0.99 and SAME.get(best, best) in NAMES:
            given = None
    if given and fits(given, script) and not (given == "zh" and script == "Kana"):
        return {"code": given, "language": name_of(given, text), "language_from": hint_from or "its feed"}
    if script is None:
        return {"code": None, "language": "unknown language", "language_from": "no letters to tell from"}
    ranked = [(SAME.get(c, c), float(p)) for c, p in identifier().rank(text)[:12]]
    fitting = [(c, p) for c, p in ranked if c in NAMES and fits(c, script)] or [(None, 0.0)]
    code, sure = fitting[0]
    if script == "Latn" and code != "en":
        english = max([p for c, p in ranked if c in ("en", "pcm")] or [0.0])     # Nigerian Pidgin: short English titles land there
        if english >= sure * CLOSE:
            code, sure = "en", english
        elif sure < WEAK:                # better no answer than a wrong one: nothing is translated from it
            return {"code": None, "language": "unknown language", "language_from": "too short to tell"}
    if script == "Hani" and code == "ja":
        code = "zh"                      # Japanese without any kana is rare in a headline
    if code in ("sr", "hr", "bs") and script == "Latn":     # one headline in Latin letters cannot tell these three apart
        return {"code": code, "language": "Serbian, Croatian or Bosnian", "language_from": "detected"}
    return {"code": code, "language": name_of(code, text), "language_from": "detected" if script != "Latn" or sure >= SURE else "detected, not certain"}


class Translator:
    def __init__(self, folder: str):
        import ctranslate2
        import sentencepiece
        self.sp = sentencepiece.SentencePieceProcessor(os.path.join(folder, "spiece.model"))
        self.m = ctranslate2.Translator(folder, compute_type="int8", intra_threads=max(1, min(4, (os.cpu_count() or 2) - 1)))

    def many(self, texts: list[str]) -> list[str]:
        tokens = [self.sp.encode("<2en> " + " ".join(t.split())[:400], out_type=str) + ["</s>"] for t in texts]
        out = self.m.translate_batch(tokens, beam_size=2, max_batch_size=3, max_decoding_length=120, repetition_penalty=1.1)
        return [self.sp.decode(r.hypotheses[0]).strip() for r in out]


def check(text: str, english: str) -> tuple[str | None, str | None]:
    """What can be checked without a model: an empty or unchanged answer, and a figure that went missing or was added."""
    if "global voices" not in text.lower():          # a site's name the model adds at times, from what it learned on
        english = re.sub(r"\s*[·•|–—-]\s*Global Voices\s*$", "", english or "")
    if not english or re.sub(r"\W+", "", english.lower()) == re.sub(r"\W+", "", text.lower()):
        return None, "The translator gave no translation."
    a, b = set(numbers(text)), set(numbers(english))
    small = {str(n) for n in range(13)}              # small numbers are often written as words
    lost, added = sorted(a - b - small), sorted(b - a - small)
    if lost or added:
        return english, "Check the figures: " + "; ".join(x for x in (
            f"{', '.join(lost)} in the original only" if lost else "", f"{', '.join(added)} in the translation only" if added else "") if x) + "."
    return english, None


def main(argv=None) -> int:
    for s in (sys.stdin, sys.stdout):
        s.reconfigure(encoding="utf-8")
    folder = (argv if argv is not None else sys.argv[1:])[0:1]
    say = lambda d: (sys.stdout.write(json.dumps(d, ensure_ascii=False) + "\n"), sys.stdout.flush())  # noqa: E731
    model = None
    for line in sys.stdin:
        try:
            ask = json.loads(line)
            if ask.get("about"):             # the self-test of the packaged app: are this program's parts all there?
                import ctranslate2
                import sentencepiece
                say({"ctranslate2": ctranslate2.__version__, "sentencepiece": sentencepiece.__version__})
            for r in ask.get("detect") or []:
                say({"id": r["id"], **detect(str(r["text"]), r.get("hint"), r.get("hint_from"))})
            rows = ask.get("translate") or []
            if rows:
                if model is None:
                    model = Translator(folder[0])
                for i in range(0, len(rows), 6):
                    part = rows[i:i + 6]
                    for r, en in zip(part, model.many([str(x["text"]) for x in part])):
                        good, note = check(str(r["text"]), en)
                        say({"id": r["id"], "en": good, "note": note})
            say({"done": True})
        except Exception as e:                       # one bad request does not end the program
            say({"done": True, "error": f"{type(e).__name__}: {e}"})
    return 0


if __name__ == "__main__":
    sys.exit(main())
