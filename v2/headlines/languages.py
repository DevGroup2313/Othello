"""Names of languages, and what a headline's own letters say about it."""

from __future__ import annotations

import re
import unicodedata

NAMES = {
    "af": "Afrikaans", "am": "Amharic", "an": "Aragonese", "ar": "Arabic", "as": "Assamese", "az": "Azerbaijani", "be": "Belarusian",
    "bg": "Bulgarian", "bn": "Bengali", "br": "Breton", "bs": "Bosnian", "ca": "Catalan", "cs": "Czech", "cy": "Welsh", "da": "Danish",
    "de": "German", "dz": "Dzongkha", "el": "Greek", "en": "English", "eo": "Esperanto", "es": "Spanish", "et": "Estonian", "eu": "Basque",
    "fa": "Persian", "fi": "Finnish", "fo": "Faroese", "fr": "French", "ga": "Irish", "gl": "Galician", "gu": "Gujarati", "ha": "Hausa",
    "he": "Hebrew", "hi": "Hindi", "hr": "Croatian", "ht": "Haitian Creole", "hu": "Hungarian", "hy": "Armenian", "id": "Indonesian",
    "ig": "Igbo", "is": "Icelandic", "it": "Italian", "ja": "Japanese", "jv": "Javanese", "ka": "Georgian", "kk": "Kazakh", "km": "Khmer",
    "kn": "Kannada", "ko": "Korean", "ku": "Kurdish", "ky": "Kyrgyz", "la": "Latin", "lb": "Luxembourgish", "lo": "Lao", "lt": "Lithuanian",
    "lv": "Latvian", "mg": "Malagasy", "mk": "Macedonian", "ml": "Malayalam", "mn": "Mongolian", "mr": "Marathi", "ms": "Malay",
    "mt": "Maltese", "my": "Burmese", "nb": "Norwegian", "ne": "Nepali", "nl": "Dutch", "nn": "Norwegian", "no": "Norwegian", "oc": "Occitan",
    "om": "Oromo", "or": "Odia", "pa": "Punjabi", "pl": "Polish", "ps": "Pashto", "pt": "Portuguese", "qu": "Quechua", "ro": "Romanian",
    "ru": "Russian", "rw": "Kinyarwanda", "se": "Northern Sami", "si": "Sinhala", "sk": "Slovak", "sl": "Slovenian", "so": "Somali",
    "sq": "Albanian", "sr": "Serbian", "sv": "Swedish", "sw": "Swahili", "ta": "Tamil", "te": "Telugu", "tg": "Tajik", "th": "Thai",
    "ti": "Tigrinya", "tk": "Turkmen", "tl": "Filipino", "tr": "Turkish", "ug": "Uyghur", "uk": "Ukrainian", "ur": "Urdu", "uz": "Uzbek",
    "vi": "Vietnamese", "vo": "Volapük", "wa": "Walloon", "xh": "Xhosa", "yo": "Yoruba", "zh": "Chinese", "zu": "Zulu"}
CODES = {n.lower(): c for c, n in reversed(list(NAMES.items()))}
CODES.update({"farsi": "fa", "tagalog": "tl", "norwegian": "no", "norwegian bokmål": "no", "mandarin": "zh", "cantonese": "zh", "bangla": "bn",
              "chinese (simplified)": "zh", "chinese (traditional)": "zh", "haitian": "ht", "oriya": "or", "sinhalese": "si"})
# The detector tells written Chinese apart as Cantonese or Wu at times; a headline is written Chinese in either case.
SAME = {"yue": "zh", "wuu": "zh", "cmn": "zh", "iw": "he", "in": "id", "fil": "tl", "ji": "yi", "nb": "no", "nn": "no"}

SCRIPTS = (("Arab", "ARABIC"), ("Cyrl", "CYRILLIC"), ("Grek", "GREEK"), ("Hebr", "HEBREW"), ("Deva", "DEVANAGARI"), ("Beng", "BENGALI"),
           ("Kana", "HIRAGANA"), ("Kana", "KATAKANA"), ("Hang", "HANGUL"), ("Hani", "CJK"), ("Thai", "THAI"), ("Ethi", "ETHIOPIC"),
           ("Geor", "GEORGIAN"), ("Armn", "ARMENIAN"), ("Taml", "TAMIL"), ("Telu", "TELUGU"), ("Gujr", "GUJARATI"), ("Guru", "GURMUKHI"),
           ("Knda", "KANNADA"), ("Mlym", "MALAYALAM"), ("Sinh", "SINHALA"), ("Mymr", "MYANMAR"), ("Khmr", "KHMER"), ("Laoo", "LAO"),
           ("Orya", "ORIYA"), ("Latn", "LATIN"))
# languages by the letters they are written in; those not listed are written in Latin letters
WRITTEN = {"Arab": {"ar", "fa", "ur", "ps", "ug", "ku"}, "Cyrl": {"ru", "uk", "be", "bg", "sr", "mk", "kk", "ky", "mn", "tg", "uz", "bs"},
           "Grek": {"el"}, "Hebr": {"he"}, "Deva": {"hi", "mr", "ne"}, "Beng": {"bn", "as"}, "Kana": {"ja"}, "Hang": {"ko"},
           "Hani": {"zh", "ja"}, "Thai": {"th"}, "Ethi": {"am", "ti"}, "Geor": {"ka"}, "Armn": {"hy"}, "Taml": {"ta"}, "Telu": {"te"},
           "Gujr": {"gu"}, "Guru": {"pa"}, "Knda": {"kn"}, "Mlym": {"ml"}, "Sinh": {"si"}, "Mymr": {"my"}, "Khmr": {"km"}, "Laoo": {"lo"},
           "Orya": {"or"}}
BOTH = {"sr", "bs", "uz", "ku", "tk", "az"}         # written in Latin letters as well

# characters written one way in simplified Chinese and another in traditional: very common ones only
SIMPLE = set("国发会这来时为对个说们学经体东车门问间关现实开长见书话买卖马鸟鱼龙龟达过还进远连运选让认识议论设访证词语读谁调谈请课军农写决况净凉减击划则刚创办务动劳势协单卫压参双变叶号听启员响园围图圆场坏块坚")
TRADITIONAL = set("國發會這來時為對個說們學經體東車門問間關現實開長見書話買賣馬鳥魚龍龜達過還進遠連運選讓認識議論設訪證詞語讀誰調談請課軍農寫決況淨涼減擊劃則剛創辦務動勞勢協單衛壓參雙變葉號聽啟員響園圍圖圓場壞塊堅")


def code_of(value) -> str | None:
    """"es", "es-MX", "spa"-like names or "Spanish": the two-letter code, or None when it is not known here."""
    v = str(value or "").strip().lower().replace("_", "-")
    if not v:
        return None
    if v in CODES:
        return CODES[v]
    c = v.split("-")[0]
    c = SAME.get(c, c)
    return c if c in NAMES else None


def script_of(text: str) -> str | None:
    """The letters most of the headline is written in. Any kana makes it Japanese, whatever else is there."""
    seen: dict[str, int] = {}
    for ch in text:
        if ch.isalpha():
            name = unicodedata.name(ch, "")
            for code, start in SCRIPTS:
                if name.startswith(start):
                    seen[code] = seen.get(code, 0) + 1
                    break
    if not seen:
        return None
    if seen.get("Kana"):
        return "Kana"
    return max(seen, key=seen.get)


def fits(code: str, script: str | None) -> bool:
    """Whether a language is written in these letters: a feed that says "English" does not make 你好 English."""
    if script is None:
        return True
    if script == "Latn":
        return code in BOTH or not any(code in langs for langs in WRITTEN.values())
    return code in WRITTEN.get(script, set())


def name_of(code: str | None, text: str = "") -> str:
    """The language's name for a person. A headline cannot show which Chinese is spoken, only how it is written."""
    if not code:
        return "unknown language"
    if code == "zh":
        s, t = sum(c in SIMPLE for c in text), sum(c in TRADITIONAL for c in text)
        return "Chinese (simplified)" if s > t else "Chinese (traditional)" if t > s else "Chinese"
    return NAMES.get(code, code)


def numbers(text: str) -> list[str]:
    """The figures in a headline, whatever digits they are written in, without the marks that group them."""
    plain = "".join(str(unicodedata.digit(ch)) if ch.isdigit() and unicodedata.digit(ch, None) is not None else ch for ch in text)
    return [re.sub(r"[.,٬٫\s]", "", n) for n in re.findall(r"\d+(?:[.,٬٫]\d+)*", plain)]
