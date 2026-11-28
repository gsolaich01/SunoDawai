# SunoDawai

SunoDawai is a local, voice-first medicine companion prototype. A caregiver checks a source prescription and approves the exact Hindi text to play. The patient can replay it and respond to a one-time reminder. Use fictional or de-identified examples for evaluation.

## Run with Docker

From the folder containing `docker-compose.yml`, run:

```sh
docker compose up --build
```

Open **http://localhost:6670**. The app listens on port 6670 inside the container too. The first build needs internet for the base image and Python packages. Put your keys in a `.env` file next to `docker-compose.yml` (see below); photo reading needs `GEMINI_API_KEY`, and voice needs `SARVAM_API_KEY`. The named volume retains data across restarts. If another app is using port 6670, set SUNO_PORT to a free port before starting Compose (this changes only the port on your computer; avoid 6665–6669, which browsers block). To stop, run `docker compose down`. Use the same browser on the same origin to reopen the plan.

## Try the prototype

1. Choose **Upload a prescription photo** and pick a JPG, PNG or WebP of a fictional or de-identified prescription (tick the permission box). `tests/fixtures/prescription.png` is a fictional two-medicine example you can upload to try the flow. The welcome button plays an independent Hindi greeting.
2. Compare each entry with **View source**. Choose **Flag for clarification** on any entry the photo does not make clear. Unresolved entries cannot be approved through the backend.
3. Check the Hindi wording you type and the one-time reminder time. **Listen to draft wording** plays exactly what is in the text box. Tick the confirmation and choose **Confirm for patient**.
4. Open **Patient view** and press **सुनो · Listen**. Only the approved occurrence appears. **Edit confirmed entry** in caregiver view withdraws its audio and reminder until reconfirmation.
5. A reminder’s controls appear when it is due. Before then use **Preview reminder** to see it; responses (**बाद में** snooze ten minutes, **ले ली** taken) open at the scheduled time. Refresh to verify persistence.

The time picker uses the device’s local timezone. Each entry creates one dated occurrence. Patient view checks for changes every 4.5 seconds while visible. Background phone notifications, automatic speech at the scheduled time, repeated schedules, separate user accounts and cross-device sharing are outside this build. Do not rely on this prototype for real-world dosing decisions. A caregiver and patient share one browser session. Held source ambiguities remain blocked throughout the prototype.

## Photo transcription

Photo upload needs `GEMINI_API_KEY`; without it the upload screen says so and no plan can be loaded. Set it in a local ignored `.env` file (or your shell) and restart. Optionally set `GEMINI_MODEL` to a vision and structured-output model available on your account. The configured default is `gemini-3.1-flash-lite`. New uploads are sent to Google only after the user confirms permission. One JPEG, PNG or WebP up to 5 MiB / 15 megapixels is supported. The server re-encodes the image, strips metadata, requests structured transcription and applies the review gate. If transcription fails, the previous plan stays intact. There is no built-in sample plan, and a live photo never receives made-up text as a fallback.

Hindi speech uses Sarvam AI when `SARVAM_API_KEY` is set and falls back to local eSpeak NG otherwise. Edited words are rendered and versioned with the approved entry. The voice is synthetic. The full spoken wording, including name and strength, is supplied or checked by the caregiver. The app does not translate, infer clock times from abbreviations, or generate clinical advice; the only interpretation is the fixed, clearly labelled shorthand table described under Voice questions.

## Voice questions (Sarvam AI)

The patient view opens with a large **Ask by voice** button. Typing is optional. Set `SARVAM_API_KEY` to turn voice on; without it you can still type questions, and answers are spoken with the local eSpeak voice.

- **Speech to text:** Sarvam `saaras:v4`, language auto-detected (Hindi, English, Punjabi and others). Override with `SARVAM_STT_MODEL` / `SARVAM_STT_LANGUAGE`.
- **Text to speech:** Sarvam `bulbul:v3`, speaker `shubh`. Override with `SARVAM_TTS_MODEL` / `SARVAM_TTS_SPEAKER` (a speaker must match its model). If Sarvam fails, the local eSpeak voice is used.
- **Question mapping:** Sarvam `sarvam-105b-conversations` (`SARVAM_LLM_MODEL`) is asked only to map a question to the patient’s own medicine ids and a question type, using strict JSON. If it returns anything unexpected, or is down, a keyword matcher is used instead.

**Nothing is invented.** The language model never writes what is spoken. Answers are built by code from only two sources: fields extracted from the patient’s own prescription, quoted as written, and notes that a person confirmed, quoted with who said it and when. A field that is not written says so; a field that is written but unclear is not read out. Common shorthand (BD, TDS, AC, `1-0-1`) gets a labelled “usual meaning, confirm with your pharmacist” line from a fixed table; ambiguous ones (OD) are not expanded. Answers read straight from a photo carry a notice that nobody has checked them yet.

When a question is not answered by the prescription (for example “can I take it with milk?”), the app says so, saves it under **Ask your doctor**, and does not guess. After the patient asks the doctor, pharmacist or caregiver, anyone can press **Add the answer**, say it, check the transcript, listen to it back, pick who said it and confirm. Only then is it saved and quoted on later questions.

Voice recordings go to Sarvam AI (the browser asks once). Questions and confirmed notes stay in the local database and are deleted when the plan is replaced.

## Storage and demo boundaries

The browser receives an opaque HttpOnly session cookie. SQLite stores the approved plan, source, audio and responses in the Docker volume. This local demo uses no accounts. Its two views share their session permissions. Closing a tab keeps the data. Replacing the plan deletes the previous plan and responses for that browser after confirmation. Losing the cookie loses browser access. The container exposes the app on localhost by default; use fictional data for this prototype.

## Run without Docker (Python 3.12)

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --port 6670
```

## Verification

`python -m unittest discover -s tests` runs the whole suite offline, with Gemini and Sarvam mocked and the local eSpeak voice for audio. It covers upload errors, the review gate, approval, speech, revisions, snooze, concurrent responses, session isolation, plan replacement, the Sarvam client (mock transport) and voice questions. The GitHub Actions workflow runs the same tests, then builds with Docker Compose and waits for the health check.

## Code provenance

The supplied MedVoice Day 1 starter contributed the extraction schema, prompt, abbreviation checks, review rules and the optional Gemini adapter in `app/medvoice/`. The adapter’s model setting and timeout were adjusted here. This prototype adds the FastAPI application, transactional SQLite store, caregiver and patient interfaces, local Hindi voice rendering, reminders, fixtures, automated checks and Docker packaging. The new implementation was created with AI coding assistance. Describe authorship and starter reuse accurately when entering the hackathon.
