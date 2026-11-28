"""Flagged entries: ask the professional, record their answer, then approve normally."""

import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.store import initialize, transaction
from tests.fixture import upload_sample

WAV = b"RIFF-fake-wav"


class ClarifyTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, DATA_DIR=folder.name, GEMINI_API_KEY="", SARVAM_API_KEY="")
        env.start()
        self.addCleanup(env.stop)
        for target in ("app.assistant.audio_for", "app.main.audio_for"):
            patcher = patch(target, return_value=WAV)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = TestClient(app).__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.client.get("/")
        upload_sample(self.client).raise_for_status()
        self.clear, self.flagged = self.client.get("/api/review").json()["items"]

    def item(self, which):
        return next(
            i for i in self.client.get("/api/review").json()["items"] if i["id"] == which["id"]
        )

    def clarify(self, row, version=1, **overrides):
        body = dict(
            version=version, text="दिन में दो बार, खाने के बाद", source="doctor", confirmed=True
        )
        return self.client.post(f"/api/lines/{row['id']}/clarify", json=body | overrides)

    def approve(self, row, version):
        when = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        return self.client.post(
            f"/api/lines/{row['id']}/approve",
            json=dict(version=version, checked=True, scheduled=when, spoken="दिन में दो बार, खाने के बाद लें।"),
        )

    def test_blocked_until_clarified_then_approvable_and_visible_to_patient(self):
        self.assertEqual(self.approve(self.flagged, 1).status_code, 409)
        self.assertEqual(self.clarify(self.flagged, confirmed=False).status_code, 422)
        self.assertEqual(self.approve(self.flagged, 1).status_code, 409)  # still blocked
        self.clarify(self.flagged).raise_for_status()
        row = self.item(self.flagged)
        self.assertEqual((row["status"], row["version"]), ("draft", 2))
        self.assertEqual((row["clarification"], row["clarified_by"]), ("दिन में दो बार, खाने के बाद", "doctor"))
        self.assertTrue(row["clarified_at"])
        self.approve(self.flagged, 2).raise_for_status()
        shown = self.client.get("/api/patient").json()["items"]
        self.assertEqual([i["id"] for i in shown], [self.flagged["id"]])

    def test_stale_version_and_clean_entries_are_rejected(self):
        self.clarify(self.flagged).raise_for_status()
        self.assertEqual(self.clarify(self.flagged, version=1).status_code, 409)
        self.assertEqual(self.clarify(self.clear).status_code, 409)  # nothing to clarify

    def test_held_entry_can_be_clarified_and_reclarified(self):
        self.client.post(f"/api/lines/{self.clear['id']}/hold", json={"version": 1}).raise_for_status()
        self.clarify(self.clear, version=2).raise_for_status()
        self.assertEqual(self.item(self.clear)["status"], "draft")
        self.clarify(self.clear, version=3, text="सिर्फ़ रात को").raise_for_status()
        self.assertEqual(self.item(self.clear)["clarification"], "सिर्फ़ रात को")

    def test_a_response_already_recorded_locks_the_entry(self):
        self.clarify(self.flagged).raise_for_status()
        with transaction(True) as db:
            db.execute("UPDATE lines SET taken_at='2026-01-01T00:00:00+00:00' WHERE id=?", (self.flagged["id"],))
        self.assertEqual(self.clarify(self.flagged, version=2).status_code, 409)

    def test_voice_questions_quote_the_clarification(self):
        self.clarify(self.flagged).raise_for_status()
        reply = self.client.post("/api/ask", json={"text": "Sample B कब लेनी है?"}).json()
        self.assertTrue(reply["answered"])
        self.assertIn("दिन में दो बार, खाने के बाद", reply["answer"])
        self.assertNotIn("डॉक्टर ने", reply["answer"])

    def test_other_browser_cannot_clarify_my_entry(self):
        other = TestClient(app).__enter__()
        self.addCleanup(other.__exit__, None, None, None)
        other.get("/")
        got = other.post(
            f"/api/lines/{self.flagged['id']}/clarify",
            json=dict(version=1, text="x", source="doctor", confirmed=True),
        )
        self.assertEqual(got.status_code, 404)

    def test_existing_databases_gain_the_clarification_columns(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        with patch.dict(os.environ, DATA_DIR=folder.name):
            db = sqlite3.connect(os.path.join(folder.name, "suno.sqlite3"))
            db.executescript(
                """CREATE TABLE plans (owner TEXT PRIMARY KEY, id TEXT NOT NULL, sample INTEGER NOT NULL, image BLOB);
                CREATE TABLE lines (id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES plans(owner) ON DELETE CASCADE,
                position INTEGER NOT NULL, evidence TEXT NOT NULL, reasons TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'draft', version INTEGER NOT NULL DEFAULT 1,
                spoken TEXT NOT NULL DEFAULT '', scheduled TEXT, audio BLOB, snooze_until TEXT, taken_at TEXT);"""
            )
            db.close()
            initialize()
            with transaction() as db:
                columns = {r["name"] for r in db.execute("PRAGMA table_info(lines)")}
        self.assertLessEqual({"clarification", "clarified_by", "clarified_at"}, columns)


class WordingTests(ClarifyTests):
    """Approval wording is optional and can be in any language."""

    def approve_with(self, row, version, **fields):
        when = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        body = dict(version=version, checked=True, scheduled=when) | fields
        return self.client.post(f"/api/lines/{row['id']}/approve", json=body)

    def spoken_for(self, row):
        return next(
            i["spoken"] for i in self.client.get("/api/patient").json()["items"] if i["id"] == row["id"]
        )

    def test_empty_wording_speaks_the_prescription_text_as_written(self):
        item = self.item(self.clear)
        self.assertEqual(item["default_spoken"], "Sample A 10 mg. One tablet, 08:00 today, after breakfast, Today only")
        self.approve_with(self.clear, 1).raise_for_status()
        self.assertEqual(self.spoken_for(self.clear), item["default_spoken"])

    def test_any_language_is_accepted_and_the_chosen_voice_is_used(self):
        cases = [("gu", "જમ્યા પછી એક ગોળી લો"), ("mr", "जेवणानंतर एक गोळी घ्या"), ("en", "One tablet after food")]
        for index, (language, words) in enumerate(cases):
            with patch("app.main.audio_for", return_value=WAV) as speak:
                self.approve_with(self.clear, 1 + index * 2, spoken=words, language=language).raise_for_status()
            speak.assert_called_once_with(words, language)
            self.assertEqual(self.spoken_for(self.clear), words)
            self.client.post(
                f"/api/lines/{self.clear['id']}/edit", json={"version": 2 + index * 2}
            ).raise_for_status()

    def test_clarified_shorthand_is_not_read_out_as_letters(self):
        self.clarify(self.flagged, text="दिन में दो बार, खाने के बाद").raise_for_status()
        spoken = self.item(self.flagged)["default_spoken"]
        self.assertEqual(spoken, "Sample B. दिन में दो बार, खाने के बाद")
        self.assertNotIn("[?]", spoken)

    def test_nothing_stored_and_nothing_typed_is_refused(self):
        from app.assistant import default_wording

        self.assertEqual(default_wording(dict(evidence={"unclear_fields": []}, clarification=None)), "")
        self.assertEqual(
            self.approve_with(self.clear, 1, spoken="   ", checked=False).status_code, 422
        )

    def test_draft_preview_works_without_typing_anything(self):
        with patch("app.main.audio_for", return_value=WAV) as speak:
            got = self.client.post(
                f"/api/preview/{self.clear['id']}", json={"version": 1, "spoken": "", "language": "auto"}
            )
        self.assertEqual(got.content, WAV)
        self.assertIn("Sample A 10 mg", speak.call_args.args[0])


class VoiceLanguageTests(unittest.TestCase):
    def test_script_detection_and_explicit_choice(self):
        from app.voice import guess_language, language_code

        self.assertEqual(guess_language("One tablet"), "en-IN")
        self.assertEqual(guess_language("એક ગોળી"), "gu-IN")
        self.assertEqual(guess_language("ਇੱਕ ਗੋਲੀ"), "pa-IN")
        self.assertEqual(guess_language("एक गोली"), "hi-IN")
        self.assertEqual(language_code("एक गोली", "mr"), "mr-IN")  # Marathi shares Devanagari
        self.assertEqual(language_code("x", "auto"), "en-IN")

    def test_local_fallback_voice_exists_for_every_language(self):
        from app.voice import local_audio

        for code, words in [("en-IN", "One tablet"), ("gu-IN", "એક ગોળી"), ("mr-IN", "एक गोळी"), ("pa-IN", "ਇੱਕ ਗੋਲੀ")]:
            self.assertGreater(len(local_audio(words, code)), 1000, code)


if __name__ == "__main__":
    unittest.main()
