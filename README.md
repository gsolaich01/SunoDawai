# SunoDawai (सुनो दवाई)

A **voice-first medicine companion** for people who cannot easily read a prescription: older
relatives, patients who read only a regional language, families managing someone else's medicines.
Upload a prescription, ask out loud *"which medicines do I take in the morning?"* in **English,
Hindi or Punjabi** (11 languages with a key), and hear the answer back in the same language.

> Hackathon prototype. Use fictional or de-identified prescriptions only. It is not medical
> advice and must not be relied on for real dosing decisions.

## Run it (one command, no keys, no .env)

```sh
docker compose up --build
```

Open **http://localhost:6670** and press **Try the demo prescription**. That is it: the app starts
and works with **no API keys and no `.env` file**.

Judges' 90-second path:
1. **Try the demo prescription** (a fictional clinic's prescription with six medicines).
2. Open **Patient view** and press the mic (Chrome or Edge). Pick *English / हिन्दी / ਪੰਜਾਬੀ* and
   ask *"which medicines do I take in the morning?"* (or type it). The words appear as you speak, and the
   answer is shown and spoken in the same language.
3. Back in **Caregiver** view, entry 6 (Metformin) is flagged because its strength is smudged. Press
   **Add the clarification**, enter what the "doctor" said, then confirm it for the patient.

If port 6670 is busy, run `SUNO_PORT=8080 docker compose up --build`.

## Hackathon requirements checklist

| Requirement | Where / how to check |
|---|---|
| Public GitHub project | This repository. |
| `docker-compose.yml` starts the app with one command | `docker compose up --build` |
| Opens on a port that shows the app, not a default page | `ports: "6670:6670"` in `docker-compose.yml` -> http://localhost:6670 shows the SunoDawai main screen |
| Starts and shows its main screen with **no secret keys** | No key or `.env` is needed; the demo prescription works end to end. Features that need a key say **"key not set"** (photo upload, Sarvam voice). |
| `.env.example` with placeholder values; starts **without** a `.env` | `.env.example` (placeholders; an unedited copy is treated as "not set"). `.env` is git-ignored and never committed. |
| Own code, about 300+ lines, not a small edit of a starter | About 5,700 lines written here (app, web app, tests, scripts). `app/medvoice/` began as the supplied starter and was substantially extended; see *Code provenance*. |
| Tested from a clean copy of the repository | Built and started from an export of the tracked files only (no `.env`), with no keys set. |

Still needed outside the code: the YouTube demo video (3 minutes or less) and the PDF pitch deck.

## What works with and without keys

| Feature | No keys (default) | With keys in `.env` |
|---|---|---|
| Main screen, review, approval, clarification flow | yes | yes |
| Prescription | built-in fictional demo | **photo upload** read by Gemini (`GEMINI_API_KEY`) |
| Speaking a question | your browser's speech recognition (Chrome/Edge; Google processes the audio) | Sarvam speech-to-text, language auto-detected (`SARVAM_API_KEY`) |
| Typing a question | yes | yes |
| Answers in | **English, Hindi, Punjabi** from a built-in phrase table | **11 languages** via Sarvam translation |
| Voice that speaks answers | built-in eSpeak voice (robotic) | Sarvam natural voices |

If a feature needs a key it says **"key not set"** instead of failing. Copy `.env.example` to `.env`
to add keys; it is git-ignored. Never commit real keys.

## How it avoids inventing medical information

* **A language model never writes what you hear.** It only maps a question to one of *your* medicines
  and a question type (strict JSON, validated). Plain code builds every answer from the stored
  prescription and from notes a person confirmed. Anything else becomes *"ask your doctor"*, saved to a
  list, never a guess.
* **A fixed glossary, not guesses.** `Tab.`→tablet, `Syp.`→syrup, `BD`→twice a day, `1-0-1`→1 dose in the
  morning and 1 dose at night, `x 3 days`→for 3 days. `OD` means once a day only for oral medicines; for eye
  products or an unknown form it stays flagged. `QD`, `OU`, `OS` always need a person.
* **All or nothing translation.** Medicine names are protected, every number must survive, and if any
  English word would be left over the answer is given in English instead of a mixed sentence. The
  built-in Hindi and Punjabi phrases were machine-translated once, then reviewed and corrected by hand
  (for example teaspoon vs tablespoon and dose counts, see `scripts/generate_phrases.py`).
* **A human stays in charge.** Unreadable or missing fields block approval until a doctor's or
  pharmacist's clarification is recorded; the caregiver confirms the final wording.

## Tests

```sh
python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
python -m unittest discover -s tests          # offline: Gemini and Sarvam are mocked
```

## Layout

```
app/main.py            API, sessions, approval and reminders
app/assistant.py       question mapping, plain-language answers, doctor's-answer notes
app/language.py        language detection, Sarvam translation, built-in phrase table
app/medvoice/          extraction schema + prompt, review rules, glossary (starter code, extended)
app/demo.py            the fictional demo prescription
app/phrases.json       built-in English/Hindi/Punjabi phrase table (text only)
app/sarvam.py          Sarvam speech, voice, translation and language-id client
app/voice.py           speech output: Sarvam, or local eSpeak without a key
app/static/            single-page web app (no framework)
scripts/               developer tools to regenerate phrases.json and the demo image
tests/                 unit and end-to-end tests
```

## Code provenance

`app/medvoice/` began as the supplied "MedVoice Day 1" starter (extraction schema, prompt, abbreviation
checks, review rules, Gemini adapter); it was changed substantially here (field status, glossary,
review rules, model). Everything else, including the FastAPI app, SQLite store, caregiver and patient
screens, voice questions, clarification flow, language and translation layer, demo mode, tests and
Docker packaging, was written during the hackathon with AI coding assistance.

## Limits

* Machine translation can lose nuance in free text; numbers and medicine names are protected.
* Browser speech recognition needs Chrome or Edge and an internet connection; it needs you to pick the
  language. Punjabi recognition quality varies.
* Reminders only work while the patient view is open (no background notifications).
* One browser session is both caregiver and patient (no accounts); data is stored in a local SQLite volume.
# SunoDawai
