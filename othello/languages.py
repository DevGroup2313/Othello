"""Language names and codes.

Sources describe languages in different ways: feeds use codes such as "en-US",
GDELT uses English names such as "Spanish", and people type either. Othello
stores ISO 639-1 two-letter codes where it can and keeps anything it cannot
map as given, so no information is lost.
"""

from __future__ import annotations

NAME_TO_CODE = {
    "afrikaans": "af", "albanian": "sq", "amharic": "am", "arabic": "ar", "armenian": "hy",
    "assamese": "as", "azerbaijani": "az", "bashkir": "ba", "basque": "eu", "belarusian": "be",
    "bengali": "bn", "bangla": "bn", "bosnian": "bs", "bulgarian": "bg", "burmese": "my",
    "catalan": "ca", "chinese": "zh", "mandarin": "zh", "corsican": "co", "croatian": "hr",
    "czech": "cs", "danish": "da", "dhivehi": "dv", "dutch": "nl", "english": "en",
    "esperanto": "eo", "estonian": "et", "faroese": "fo", "farsi": "fa", "persian": "fa",
    "filipino": "tl", "tagalog": "tl", "finnish": "fi", "french": "fr", "frisian": "fy",
    "galician": "gl", "georgian": "ka", "german": "de", "greek": "el", "gujarati": "gu",
    "haitian": "ht", "haitian creole": "ht", "hausa": "ha", "hebrew": "he", "hindi": "hi",
    "hungarian": "hu", "icelandic": "is", "igbo": "ig", "indonesian": "id", "irish": "ga",
    "italian": "it", "japanese": "ja", "javanese": "jv", "kannada": "kn", "kazakh": "kk",
    "khmer": "km", "kinyarwanda": "rw", "korean": "ko", "kurdish": "ku", "kyrgyz": "ky",
    "lao": "lo", "latin": "la", "latvian": "lv", "lithuanian": "lt", "luxembourgish": "lb",
    "macedonian": "mk", "malagasy": "mg", "malay": "ms", "malayalam": "ml", "maltese": "mt",
    "maori": "mi", "marathi": "mr", "mongolian": "mn", "nepali": "ne", "norwegian": "no",
    "odia": "or", "oriya": "or", "oromo": "om", "pashto": "ps", "polish": "pl",
    "portuguese": "pt", "punjabi": "pa", "romanian": "ro", "russian": "ru", "samoan": "sm",
    "scottish gaelic": "gd", "serbian": "sr", "shona": "sn", "sindhi": "sd", "sinhala": "si",
    "sinhalese": "si", "slovak": "sk", "slovenian": "sl", "somali": "so", "spanish": "es",
    "sundanese": "su", "swahili": "sw", "swedish": "sv", "tajik": "tg", "tamil": "ta",
    "tatar": "tt", "telugu": "te", "thai": "th", "tigrinya": "ti", "turkish": "tr",
    "turkmen": "tk", "ukrainian": "uk", "urdu": "ur", "uyghur": "ug", "uzbek": "uz",
    "vietnamese": "vi", "welsh": "cy", "xhosa": "xh", "yiddish": "yi", "yoruba": "yo",
    "zulu": "zu",
}

THREE_TO_TWO = {
    "afr": "af", "alb": "sq", "sqi": "sq", "amh": "am", "ara": "ar", "arm": "hy", "hye": "hy",
    "aze": "az", "baq": "eu", "eus": "eu", "ben": "bn", "bul": "bg", "bur": "my", "mya": "my",
    "cat": "ca", "chi": "zh", "zho": "zh", "cmn": "zh", "hrv": "hr", "cze": "cs", "ces": "cs",
    "dan": "da", "dut": "nl", "nld": "nl", "eng": "en", "est": "et", "fil": "tl", "tgl": "tl",
    "fin": "fi", "fre": "fr", "fra": "fr", "glg": "gl", "geo": "ka", "kat": "ka", "ger": "de",
    "deu": "de", "gre": "el", "ell": "el", "guj": "gu", "hau": "ha", "heb": "he", "hin": "hi",
    "hun": "hu", "ice": "is", "isl": "is", "ind": "id", "gle": "ga", "ita": "it", "jpn": "ja",
    "kan": "kn", "kaz": "kk", "khm": "km", "kor": "ko", "kur": "ku", "lao": "lo", "lav": "lv",
    "lit": "lt", "mac": "mk", "mkd": "mk", "may": "ms", "msa": "ms", "mal": "ml", "mar": "mr",
    "mon": "mn", "nep": "ne", "nor": "no", "nob": "no", "per": "fa", "fas": "fa", "pol": "pl",
    "por": "pt", "pan": "pa", "pus": "ps", "rum": "ro", "ron": "ro", "rus": "ru", "srp": "sr",
    "sin": "si", "slo": "sk", "slk": "sk", "slv": "sl", "som": "so", "spa": "es", "swa": "sw",
    "swe": "sv", "tam": "ta", "tel": "te", "tha": "th", "tur": "tr", "ukr": "uk", "urd": "ur",
    "uzb": "uz", "vie": "vi", "wel": "cy", "cym": "cy", "yor": "yo", "zul": "zu",
}

CODE_TO_NAME: dict[str, str] = {}
for _name, _code in NAME_TO_CODE.items():
    CODE_TO_NAME.setdefault(_code, _name.title())
CODE_TO_NAME.update({"zh": "Chinese", "fa": "Persian", "tl": "Filipino", "no": "Norwegian",
                     "el": "Greek", "he": "Hebrew", "bn": "Bengali", "si": "Sinhala"})


def normalize_language(value: str | None) -> str | None:
    """Map "en-US", "eng", "English" or "english" to "en". Unknown values are kept, lower case."""
    if value is None:
        return None
    text = str(value).strip().lower().replace("_", "-")
    if not text or text in ("und", "unknown", "n/a", "none"):
        return None
    if text in NAME_TO_CODE:
        return NAME_TO_CODE[text]
    primary = text.split("-", 1)[0]
    if len(primary) == 2 and primary.isalpha():
        return primary
    if len(primary) == 3 and primary in THREE_TO_TWO:
        return THREE_TO_TWO[primary]
    if primary in NAME_TO_CODE:
        return NAME_TO_CODE[primary]
    return text


def language_name(code: str | None) -> str:
    if not code:
        return "unknown"
    return CODE_TO_NAME.get(code, code)


def language_choices() -> list[dict]:
    seen = sorted(CODE_TO_NAME.items(), key=lambda kv: kv[1])
    return [{"code": c, "name": n} for c, n in seen]
