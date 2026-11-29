"""Developer tool, run once: build app/phrases.json, the built-in English->Hindi/Punjabi phrase table.

It uses Sarvam's translation API to translate the fixed phrases listed by
app.phrasebook.required_phrases() (so it needs SARVAM_API_KEY), then you REVIEW the output and
commit the JSON. The committed file is plain text: no key, and the app never needs one to use it.

    docker compose exec -T web python - < scripts/generate_phrases.py > /tmp/phrases.json \
        && mv /tmp/phrases.json app/phrases.json   # only replace the real file if it succeeded
    # or, with a key in your shell:  python scripts/generate_phrases.py > app/phrases.json
"""

import json
import sys
import time

from app import sarvam
from app.phrasebook import required_phrases

LANGUAGES = ["hi", "pa"]
CONNECTORS = {" and ": {"hi": " और ", "pa": " ਅਤੇ "}}  # too short to translate on their own

# Human-reviewed corrections to the machine translation of single phrases. Each one fixes a
# real error found when reading the first draft; keep them here so the table is reproducible.
LEADS = {
    "hi": "आपको ये दवाइयाँ लेनी हैं:",
    "pa": "ਤੁਹਾਨੂੰ ਇਹ ਦਵਾਈਆਂ ਲੈਣ ਦੀ ਲੋੜ ਹੈ:",
}
WHEN = {  # "In the morning you need to take these medicines:"
    "In the morning": {"hi": "सुबह", "pa": "ਸਵੇਰੇ"},
    "In the afternoon": {"hi": "दोपहर में", "pa": "ਦੁਪਹਿਰ ਵੇਲੇ"},
    "In the evening": {"hi": "शाम को", "pa": "ਸ਼ਾਮ ਨੂੰ"},
    "At night": {"hi": "रात को", "pa": "ਰਾਤ ਨੂੰ"},
}
OVERRIDES = {
    # Suspension is a liquid medicine here, not "being suspended".
    "Suspension": {"hi": "सस्पेंशन", "pa": "ਸਸਪੈਂਸ਼ਨ"},
    # Teaspoon and tablespoon must never share a word: a threefold dose difference.
    "1 teaspoon": {"hi": "1 छोटा चम्मच", "pa": "1 ਛੋਟਾ ਚਮਚਾ"},
    "{n} teaspoons": {"hi": "{n} छोटे चम्मच", "pa": "{n} ਛੋਟੇ ਚਮਚੇ"},
    "1 tablespoon": {"hi": "1 बड़ा चम्मच", "pa": "1 ਵੱਡਾ ਚਮਚਾ"},
    "{n} tablespoons": {"hi": "{n} बड़े चम्मच", "pa": "{n} ਵੱਡੇ ਚਮਚੇ"},
    "daily": {"hi": "रोज़ाना", "pa": "ਰੋਜ਼ਾਨਾ"},
    "in the morning": {"hi": "सुबह", "pa": "ਸਵੇਰੇ"},
    # Counts of doses (from 1-0-1): the draft turned these into clock times ("1 बजे").
    "1 dose in the morning": {"hi": "सुबह 1 खुराक", "pa": "ਸਵੇਰੇ 1 ਖੁਰਾਕ"},
    "{n} doses in the morning": {"hi": "सुबह {n} खुराक", "pa": "ਸਵੇਰੇ {n} ਖੁਰਾਕਾਂ"},
    "1 dose in the afternoon": {"hi": "दोपहर में 1 खुराक", "pa": "ਦੁਪਹਿਰ ਵੇਲੇ 1 ਖੁਰਾਕ"},
    "{n} doses in the afternoon": {"hi": "दोपहर में {n} खुराक", "pa": "ਦੁਪਹਿਰ ਵੇਲੇ {n} ਖੁਰਾਕਾਂ"},
    "1 dose at night": {"hi": "रात को 1 खुराक", "pa": "ਰਾਤ ਨੂੰ 1 ਖੁਰਾਕ"},
    "{n} doses at night": {"hi": "रात को {n} खुराक", "pa": "ਰਾਤ ਨੂੰ {n} ਖੁਰਾਕਾਂ"},
    # "Strength" is the amount of medicine per tablet, not physical power ("शक्ति"/"ਤਾਕਤ").
    "the strength could not be read.": {
        "hi": "दवा की मात्रा (mg में) पढ़ी नहीं जा सकी।",
        "pa": "ਦਵਾਈ ਦੀ ਮਾਤਰਾ (mg ਵਿੱਚ) ਪੜ੍ਹੀ ਨਹੀਂ ਜਾ ਸਕੀ।",
    },
    # The voice has no gender, so avoid feminine verb forms.
    "I do not have this information, so I cannot answer it.": {
        "hi": "मेरे पास यह जानकारी नहीं है, इसलिए इसका उत्तर नहीं दिया जा सकता।",
        "pa": "ਮੇਰੇ ਕੋਲ ਇਹ ਜਾਣਕਾਰੀ ਨਹੀਂ ਹੈ, ਇਸ ਲਈ ਇਸ ਦਾ ਜਵਾਬ ਨਹੀਂ ਦਿੱਤਾ ਜਾ ਸਕਦਾ।",
    },
    "Which medicine are you asking about? Your prescription has:": {
        "hi": "आप किस दवा के बारे में पूछ रहे हैं? आपकी पर्ची में ये हैं:",
        "pa": "ਤੁਸੀਂ ਕਿਹੜੀ ਦਵਾਈ ਬਾਰੇ ਪੁੱਛ ਰਹੇ ਹੋ? ਤੁਹਾਡੀ ਪਰਚੀ ਵਿੱਚ ਇਹ ਹਨ:",
    },
    "The time is not stated for:": {"hi": "इनका समय नहीं बताया गया है:", "pa": "ਇਨ੍ਹਾਂ ਲਈ ਸਮਾਂ ਨਹੀਂ ਦੱਸਿਆ ਗਿਆ:"},
}
for _english, _words in WHEN.items():
    OVERRIDES[f"{_english} you need to take these medicines:"] = {
        lang: f"{_words[lang]} {LEADS[lang]}" for lang in LEADS
    }


def ask_sarvam(text: str, language: str) -> str:
    for attempt in range(4):  # the network can blip; never lose a long run to one timeout
        try:
            return sarvam.translate(text, language)
        except sarvam.SarvamError:
            if attempt == 3:
                raise
            time.sleep(2 * (attempt + 1))


def translate(phrase: str, language: str) -> str:
    if phrase in CONNECTORS:
        return CONNECTORS[phrase][language]
    if phrase in OVERRIDES:
        return OVERRIDES[phrase][language]
    if "{n}" not in phrase:
        return ask_sarvam(phrase, language)
    out = ask_sarvam(phrase.replace("{n}", "2"), language)  # keep the number out of the way
    if out.count("2") != 1:
        raise SystemExit(f"cannot place the number in {phrase!r} -> {out!r} ({language})")
    return out.replace("2", "{n}")


book = {}
for language in LANGUAGES:
    book[language] = {}
    for phrase in required_phrases():
        book[language][phrase] = translate(phrase, language)
        print(f"{language}: {phrase!r} -> {book[language][phrase]!r}", file=sys.stderr)
json.dump(book, sys.stdout, ensure_ascii=False, indent=1, sort_keys=True)
sys.stdout.write("\n")
