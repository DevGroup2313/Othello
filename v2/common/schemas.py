"""The shape of each task's answer, as JSON schemas. For models on this computer the host asks the model server to keep
to the shape (llama.cpp turns a schema into a grammar), so even a small model's answer is always valid JSON."""

from __future__ import annotations


def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or list(props), "additionalProperties": False}


STR = {"type": "string"}
STR_OR_NULL = {"type": ["string", "null"]}
STRS = {"type": "array", "items": STR}
NUMS = {"type": "array", "items": {"type": "integer"}}

SCHEMAS = {
    "extract": _obj({
        "summary": STR,
        "claims": {"type": "array", "maxItems": 12, "items": _obj({
            "type": {"type": "string", "enum": ["event", "number", "quote", "attribution", "allegation"]},
            "text": STR, "number": STR_OR_NULL, "who": STR, "quote": STR_OR_NULL})},
        "sources_cited": STRS, "wire_credit": STR_OR_NULL}),
    "compare": _obj({
        # caps keep a long answer from being cut off by the token limit (seen with 4B models on 36 live claims)
        "agreed": {"type": "array", "maxItems": 10, "items": _obj({"claim": STR, "outlets": STRS})},
        "conflicts": {"type": "array", "maxItems": 6, "items": _obj({
            "topic": STR, "versions": {"type": "array", "maxItems": 8, "items": _obj({"outlet": STR, "says": STR})},
            "outliers": STRS})},
        "only_one": {"type": "array", "maxItems": 12, "items": _obj({"outlet": STR, "claim": STR})}}),
    "queries": _obj({"queries": {"type": "array", "items": STR, "maxItems": 5}}),
    "social_read": _obj({
        "stance": {"type": "string", "enum": ["supports", "questions", "opposes", "neutral", "unclear"]},
        "perspective": STR,
        "sentiment": {"type": "string", "enum": ["positive", "negative", "mixed", "neutral"]},
        "firsthand": {"type": "boolean"}, "claims": STRS,
        "links_to_news": {"type": "array", "items": _obj({
            "claim": {"type": "integer"}, "relation": {"type": "string", "enum": ["supports", "contradicts", "adds"]}})},
        "new_information": STR_OR_NULL, "language": STR}),
    "social_brief": _obj({
        "main_takeaway": STR,
        "sentiment_by_community": {"type": "array", "items": _obj({"community": STR, "sentiment": STR, "posts": NUMS})},
        "confidence": STR,
        "themes": {"type": "array", "items": _obj({"theme": STR, "what_people_say": STR, "posts": NUMS})},
        "perspectives": {"type": "array", "items": _obj({"viewpoint": STR, "summary": STR, "posts": NUMS})},
        "agrees_with_news": {"type": "array", "items": _obj({"news_claim": {"type": "integer"}, "posts": NUMS})},
        "disputes_news": {"type": "array", "items": _obj({"news_claim": {"type": "integer"}, "what_people_say": STR,
                                                          "posts": NUMS})},
        "new_leads": {"type": "array", "items": _obj({"lead": STR, "posts": NUMS})},
        "notable_posts": {"type": "array", "items": _obj({"post": {"type": "integer"}, "why": STR})},
        "to_check_next": STRS}),
    "fact_sheet": _obj({
        "headline": STR,
        "summary": _obj({"text": STR, "sources": NUMS}),
        "facts": {"type": "array", "maxItems": 15, "items": _obj({"text": STR, "sources": NUMS})},
        "differences": {"type": "array", "maxItems": 6, "items": _obj({
            "topic": STR, "accounts": {"type": "array", "maxItems": 8, "items": _obj({"says": STR, "sources": NUMS})}})},
        "on_social_media": {"type": "array", "maxItems": 8, "items": _obj({"text": STR, "sources": NUMS})},
        "open_questions": {"type": "array", "maxItems": 8, "items": STR}}),
    "writing_check": _obj({
        "suggestions": {"type": "array", "maxItems": 12, "items": _obj({
            "original": STR, "replacement": STR,
            "kind": {"type": "string", "enum": ["spelling", "grammar", "punctuation", "clarity"]}, "why": STR})}}),
}
