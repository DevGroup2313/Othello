"""Stage 1's prompts, kept short and strict so that small models can follow them. The model tests use these
same words (v2/eval), so what is measured is what the app asks."""

from __future__ import annotations

import re

from ..common.text import numbers, norm

EXTRACT_SYSTEM = """You list the factual claims a news article makes, for a researcher comparing outlets.
Rules:
- Use only what this article says. Add nothing from your own knowledge.
- Copy every number, name and date exactly as the article writes it.
- A quote must be copied word for word from the article and be at most 25 words.
- Say who the article credits for each claim (e.g. "police", "the ministry"), or "the outlet" if no one.
- At most 12 claims, the most important first.
Return JSON: {"summary": "one sentence", "claims": [{"type": "event|number|quote|attribution|allegation",
"text": "the claim in your own short words", "number": "a figure if the claim has one, else null",
"who": "who the article credits", "quote": "exact words or null"}], "sources_cited": ["people, documents or
organisations the article names as its sources"], "wire_credit": "a news agency credited (AP, Reuters, AFP...) or null"}"""


def extract_user(outlet: str, headline: str, text: str, limit: int = 12000) -> str:
    return f"Outlet: {outlet}\nHeadline: {headline}\n\nArticle text:\n{text[:limit]}"


COMPARE_SYSTEM = """You compare what different news outlets report about one event. Be strictly neutral.
You get each outlet's claims. Find:
- "agreed": facts that two or more outlets report the same way (same figures, same account).
- "conflicts": points where outlets give different figures or accounts. For each, give every outlet's version
  and list as "outliers" the outlets whose version disagrees with most others (leave it empty when it is
  one against one).
- "only_one": claims that only one outlet reports (not a conflict, just not confirmed).
A conflict is two or more versions of the SAME point; claims about different incidents or topics are not a
conflict. Keep each item to one short sentence.
Use the outlets' domain names exactly as given. Do not judge which outlet is right; only describe.
Return JSON: {"agreed": [{"claim": "...", "outlets": ["..."]}], "conflicts": [{"topic": "...", "versions":
[{"outlet": "...", "says": "..."}], "outliers": ["..."]}], "only_one": [{"outlet": "...", "claim": "..."}]}"""


def compare_user(title: str, per_outlet: dict[str, list[dict]]) -> str:
    lines = [f"Event: {title}", ""]
    for outlet, claims in per_outlet.items():
        lines.append(f"## {outlet}")
        for c in claims[:12]:
            num = f" [figure: {c['number']}]" if c.get("number") else ""
            who = f" (credited to {c['who']})" if c.get("who") and c["who"] != "the outlet" else ""
            lines.append(f"- {c['text']}{num}{who}")
        lines.append("")
    return "\n".join(lines)


QUERIES_SYSTEM = """You plan web searches to find more independent sources about one news event: official
statements, other outlets, documents. Return JSON: {"queries": ["3 to 5 short search queries"]}"""


def grounded(claim: dict, text: str) -> bool:
    """A claim is grounded when its figures appear in the article, and its quote (if any) appears word for word."""
    body = norm(text)
    figs = numbers(str(claim.get("number") or ""))
    if figs and not figs & numbers(text, words_too=True):
        return False
    quote = norm(str(claim.get("quote") or "")).strip(" \"'“”.,;:…")   # end punctuation may differ from the article
    if quote and len(quote) > 8:   # quotation marks inside the quote may differ; the words may not
        flat = re.sub(r"\s+", " ", re.sub(r"[\"']", "", body))
        if re.sub(r"\s+", " ", re.sub(r"[\"']", "", quote)) not in flat:
            return False
    return True


def outlet_matcher(outlets: dict | None):
    """Maps the outlet a model wrote to the web address it was given: the address itself, "www." added, the outlet's
    name instead of its address, or a small slip of spelling ("cpphpost.dk" for "cphpost.dk"). Anything else is kept
    as the model wrote it, so nothing is hidden."""
    import difflib
    outlets = outlets or {}
    norm = lambda s: str(s or "").strip().lower().removeprefix("www.")
    by_key = {norm(d): d for d in outlets}
    by_key.update({norm(n): d for d, n in outlets.items() if n and norm(n) not in by_key})

    def match(o):
        if not outlets or not isinstance(o, str):
            return o
        k = norm(o)
        if k in by_key:
            return by_key[k]
        close = difflib.get_close_matches(k, [norm(d) for d in outlets], n=1, cutoff=0.9)   # "cnn.com" vs "cbn.com" is 0.857: different outlets
        return by_key[close[0]] if close else o
    return match


def check_comparison(result: dict, outlets: dict | None = None) -> dict:
    """Rules that do not depend on the model. An outlet is flagged only on a point where it gave its own version, so
    leaving something out is never counted as disagreeing. A "conflict" with fewer than two versions is not one.
    With `outlets` ({web address: name}), every outlet the model wrote is first matched to the address it was given."""
    if not isinstance(result, dict):
        return result
    match = outlet_matcher(outlets)
    result = {**result,
              "agreed": [{**a, "outlets": [match(o) for o in a.get("outlets") or []]} if isinstance(a, dict) else a
                         for a in result.get("agreed") or []],
              "conflicts": [{**c, "outliers": [match(o) for o in c.get("outliers") or []],
                             "versions": [{**v, "outlet": match(v.get("outlet"))} if isinstance(v, dict) else v
                                          for v in c.get("versions") or []]} if isinstance(c, dict) else c
                            for c in result.get("conflicts") or []],
              "only_one": [{**x, "outlet": match(x.get("outlet"))} if isinstance(x, dict) else x
                           for x in result.get("only_one") or []]}
    kept, singles = [], list(result.get("only_one") or [])
    for c in result.get("conflicts") or []:
        if not isinstance(c, dict):
            continue
        versions = [v for v in c.get("versions") or [] if isinstance(v, dict) and v.get("outlet")]
        said = {str(v["outlet"]).lower().removeprefix("www.") for v in versions}
        if len(said) < 2:
            for v in versions:
                singles.append({"outlet": v["outlet"], "claim": v.get("says") or c.get("topic")})
            continue
        outliers = [o for o in c.get("outliers") or [] if str(o).lower().removeprefix("www.") in said]
        if len(outliers) * 2 >= len(said):   # an outlier differs from MOST outlets: never half or more of them
            outliers = []
        kept.append({**c, "versions": versions, "outliers": outliers})
    return {**result, "conflicts": kept, "only_one": singles}
