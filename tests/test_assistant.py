"""Voice Q&A: answers come only from stored prescription text and confirmed notes."""

import base64
import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app import assistant, sarvam
from app.main import app
from tests.fixture import upload_sample

WAV = b"RIFF-fake-wav"


def line(status="draft", **fields):
    evidence = dict(
        raw_name="Paracetamol", raw_strength="500 mg", raw_dose="1 tab", raw_schedule=None,
        raw_food=None, raw_duration=None, raw_route=None, raw_instructions=None,
        unclear_fields=[], legibility="clear",
    )
    evidence.update(fields)
    return dict(id="L1", status=status, evidence=evidence)


def ask(kind="how_to_take", ids=("L1",), tod="none", notes=()):
    return assistant.QuestionMap(
        medicine_ids=list(ids), question_type=kind, time_of_day=tod, note_ids=list(notes)
    )


class SarvamClientTests(unittest.TestCase):
    def mock(self, handler):
        transport = httpx.MockTransport(handler)
        return patch(
            "app.sarvam._client",
            lambda: httpx.Client(base_url="https://api.sarvam.ai", transport=transport),
        )

    def setUp(self):
        env = patch.dict(os.environ, SARVAM_API_KEY="secret-key")
        env.start()
        self.addCleanup(env.stop)

    def test_transcribe_sends_key_model_and_file(self):
        seen = {}

        def handler(req):
            seen["key"] = req.headers["api-subscription-key"]
            seen["body"] = req.content
            return httpx.Response(200, json={"transcript": " कब लेनी है "})

        with self.mock(handler):
            text = sarvam.transcribe(b"audio", "v.webm", "audio/webm")
        self.assertEqual(text, ("कब लेनी है", None))
        self.assertEqual(seen["key"], "secret-key")
        self.assertIn(b"saaras:v4", seen["body"])
        self.assertIn(b"unknown", seen["body"])

    def test_browser_codec_suffix_is_stripped_from_the_upload_type(self):
        seen = {}

        def handler(req):
            seen["body"] = req.content
            return httpx.Response(200, json={"transcript": "ok"})

        with self.mock(handler):
            sarvam.transcribe(b"audio", "v.webm", "audio/webm;codecs=opus")
        self.assertIn(b"Content-Type: audio/webm\r\n", seen["body"])
        self.assertNotIn(b"codecs", seen["body"])

    def test_sarvam_error_message_is_kept_but_key_is_redacted(self):
        body = {"error": {"message": "Invalid file type: audio/x for key secret-key"}}
        with self.mock(lambda r: httpx.Response(400, json=body)):
            with self.assertRaises(sarvam.SarvamError) as ctx:
                sarvam.transcribe(b"a", "v.wav", "audio/wav")
        self.assertIn("HTTP 400: Invalid file type", str(ctx.exception))
        self.assertNotIn("secret-key", str(ctx.exception))

    def test_synthesize_decodes_audio_and_uses_language_code(self):
        def handler(req):
            body = json.loads(req.content)
            self.assertEqual(body["language_code"], "hi-IN")
            self.assertEqual(body["model"], "bulbul:v3")
            return httpx.Response(200, json={"audios": [base64.b64encode(WAV).decode()]})

        with self.mock(handler):
            self.assertEqual(sarvam.synthesize("नमस्ते"), WAV)

    def test_synthesize_refuses_multiple_audio_chunks(self):
        with self.mock(lambda r: httpx.Response(200, json={"audios": ["AA==", "AA=="]})):
            with self.assertRaises(sarvam.SarvamError):
                sarvam.synthesize("x")

    def test_classify_uses_strict_schema_and_both_auth_headers(self):
        def handler(req):
            body = json.loads(req.content)
            self.assertEqual(body["temperature"], 0)
            self.assertTrue(body["response_format"]["json_schema"]["strict"])
            self.assertEqual(req.headers["authorization"], "Bearer secret-key")
            self.assertEqual(req.headers["api-subscription-key"], "secret-key")
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"a": 1}'}}]})

        with self.mock(handler):
            self.assertEqual(sarvam.classify("s", "u", {}), {"a": 1})

    def test_errors_never_leak_the_key(self):
        with self.mock(lambda r: httpx.Response(403, text="secret-key rejected")):
            with self.assertRaises(sarvam.SarvamError) as ctx:
                sarvam.synthesize("x")
        self.assertNotIn("secret-key", str(ctx.exception))


class ComposeTests(unittest.TestCase):
    def test_reads_stored_fields_verbatim_and_flags_unchecked(self):
        answer = assistant.compose_answer(
            [line(raw_schedule="after dinner, 8 PM", raw_food="with water")], [], ask("when")
        )
        self.assertTrue(answer.answered)
        self.assertIn("after dinner, 8 PM", answer.text)
        self.assertIn(assistant.UNCHECKED, answer.text)
        self.assertNotIn("with water", answer.text)  # only the field that was asked about

    def test_nothing_written_means_ask_the_doctor_not_a_guess(self):
        answer = assistant.compose_answer([line()], [], ask("food"))
        self.assertFalse(answer.answered)
        self.assertTrue(answer.ask_doctor)
        self.assertIn(assistant.ASK_PROFESSIONAL, answer.text)
        self.assertNotIn("पानी", answer.text)

    def test_unclear_field_is_never_read_out(self):
        answer = assistant.compose_answer(
            [line(raw_dose="1 tab?", raw_schedule="BD", unclear_fields=["dose"])], [], ask("dose")
        )
        self.assertNotIn("1 tab?", answer.text)
        self.assertTrue(answer.ask_doctor)

    def test_held_entry_is_not_described(self):
        answer = assistant.compose_answer([line("held", raw_schedule="BD")], [], ask("when"))
        self.assertNotIn("BD", answer.text)
        self.assertTrue(answer.ask_doctor)

    def test_standard_shorthand_is_spelled_out_in_plain_words(self):
        answer = assistant.compose_answer([line(raw_schedule="BD AC")], [], ask("when"))
        self.assertIn("Paracetamol 500 mg: twice a day before food", answer.text)
        self.assertIn(assistant.GLOSSARY_NOTE, answer.text)
        self.assertNotIn("BD AC", answer.text)

    def test_od_is_once_daily_for_tablets_but_not_guessed_for_eyes_or_unknown_forms(self):
        tablet = assistant.compose_answer([line(raw_schedule="OD")], [], ask("when"))
        self.assertIn("Paracetamol 500 mg: once a day", tablet.text)
        for odd in (dict(raw_route="eye"), dict(raw_dose=None)):  # eye product / form unknown
            answer = assistant.compose_answer([line(raw_schedule="OD", **odd)], [], ask("when"))
            self.assertIn("OD is not clear here", answer.text, odd)
            self.assertNotIn("Paracetamol 500 mg: once a day", answer.text, odd)  # not stated as fact

    def test_morning_question_uses_the_written_pattern(self):
        morning = line(raw_schedule="1-0-1")
        other = dict(line(raw_name="Cetirizine", raw_schedule="0-0-1"), id="L2")
        answer = assistant.compose_answer([morning, other], [], ask("when", ids=(), tod="morning"))
        self.assertIn("Paracetamol 500 mg: 1 dose in the morning", answer.text)
        self.assertNotIn("Cetirizine", answer.text)

    def test_which_medicine_when_several_and_none_named(self):
        lines = [line(), dict(line(raw_name="Cetirizine"), id="L2")]
        answer = assistant.compose_answer(lines, [], ask("dose", ids=()))
        self.assertFalse(answer.answered)
        self.assertFalse(answer.ask_doctor)
        self.assertIn("Cetirizine", answer.text)

    def test_confirmed_notes_are_spoken_plainly_without_citing_the_source(self):
        note = dict(id="N1", line_id="L1", text="गुनगुने पानी के साथ लें", source="doctor",
                    created_at="2026-11-28T10:00:00+00:00")
        answer = assistant.compose_answer([line("approved")], [note], ask("other", notes=("N1",)))
        self.assertTrue(answer.answered)
        self.assertEqual(answer.text, "Paracetamol 500 mg: गुनगुने पानी के साथ लें.")
        self.assertNotIn("prescription", answer.text)
        self.assertNotIn("told", answer.text)

    def test_note_for_another_medicine_is_not_used(self):
        note = dict(id="N1", line_id="L2", text="दूध के साथ", source="doctor",
                    created_at="2026-11-28T10:00:00+00:00")
        answer = assistant.compose_answer([line()], [note], ask("other", notes=("N1",)))
        self.assertTrue(answer.ask_doctor)
        self.assertNotIn("दूध", answer.text)

    def test_long_answers_are_trimmed_for_speech_not_screen(self):
        text = " ".join(["This is a sentence."] * 300)
        spoken = assistant.speakable(text)
        self.assertLessEqual(len(spoken), 2400)
        self.assertTrue(spoken.endswith("."))  # cut at a sentence end; the screen has it all


class KeywordMapTests(unittest.TestCase):
    meds = [dict(id="L1", name="Paracetamol", strength="500 mg")]

    def test_milk_question_is_other(self):
        m = assistant.keyword_map("Paracetamol दूध के साथ लेनी है?", self.meds)
        self.assertEqual((m.medicine_ids, m.question_type), (["L1"], "other"))

    def test_how_and_when_together_means_everything(self):
        m = assistant.keyword_map("paracetamol कैसे लेनी है, कब लेनी है?", self.meds)
        self.assertEqual(m.question_type, "how_to_take")

    def test_evening_after_dinner_question(self):
        m = assistant.keyword_map("शाम को after dinner कौन सी दवाई लेनी है", self.meds)
        self.assertEqual(m.time_of_day, "evening")
        self.assertEqual(m.question_type, "how_to_take")  # time of day AND food

    def test_evening_after_dinner_answers_both_parts(self):
        lines = [line(raw_schedule="0-0-1", raw_food="after dinner")]
        m = assistant.keyword_map("शाम को after dinner कौन सी दवाई लेनी है", self.meds)
        answer = assistant.compose_answer(lines, [], m)
        self.assertIn("1 dose at night", answer.text)
        self.assertIn("after dinner", answer.text)


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        env = patch.dict(os.environ, DATA_DIR=self.folder.name, GEMINI_API_KEY="", SARVAM_API_KEY="")
        env.start()
        self.addCleanup(env.stop)
        audio = patch("app.assistant.audio_for", return_value=WAV)
        audio.start()
        self.addCleanup(audio.stop)
        self.client = TestClient(app).__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.client.get("/")
        upload_sample(self.client).raise_for_status()
        self.items = self.client.get("/api/review").json()["items"]

    def other_browser(self):
        other = TestClient(app).__enter__()
        self.addCleanup(other.__exit__, None, None, None)
        other.get("/")
        return other

    def ask(self, text, client=None):
        return (client or self.client).post("/api/ask", json={"text": text})

    def test_typed_question_is_answered_from_the_prescription(self):
        reply = self.ask("Sample A कब लेनी है?").json()
        self.assertTrue(reply["answered"])
        self.assertIn("08:00 today", reply["answer"])
        self.assertEqual(base64.b64decode(reply["audio_b64"]), WAV)

    def test_unwritten_question_is_saved_for_the_doctor_once(self):
        for _ in range(2):
            reply = self.ask("Sample A दूध के साथ लेनी है?").json()
        self.assertFalse(reply["answered"])
        self.assertNotIn("दूध के साथ लें", reply["answer"])
        questions = self.client.get("/api/assistant").json()["questions"]
        self.assertEqual([q["text"] for q in questions], ["Sample A दूध के साथ लेनी है?"])

    def test_unclear_medicine_is_not_answered(self):
        reply = self.ask("Sample B कितनी लेनी है?").json()
        self.assertFalse(reply["answered"])

    def test_doctor_answer_flow_then_it_is_quoted(self):
        question = "Sample A दूध के साथ लेनी है?"
        self.ask(question)
        asked = self.client.get("/api/assistant").json()
        line_id, question_id = self.items[0]["id"], asked["questions"][0]["id"]
        note = dict(line_id=line_id, text="दूध के साथ न लें, पानी के साथ लें",
                    source="doctor", question_id=question_id)
        self.assertEqual(self.client.post("/api/notes", json=dict(note, confirmed=False)).status_code, 422)
        self.client.post("/api/notes", json=dict(note, confirmed=True)).raise_for_status()
        note_id = self.client.get("/api/assistant").json()["notes"][0]["id"]
        self.assertTrue(self.client.get("/api/assistant").json()["questions"][0]["answered"])
        # With the mapper selecting the note, the saved words are quoted exactly.
        with (
            patch("app.assistant.sarvam.enabled", return_value=True),
            patch("app.assistant.sarvam.classify", return_value=dict(
                medicine_ids=[line_id], question_type="other", time_of_day="none", note_ids=[note_id])),
        ):
            reply = self.ask(question).json()
        self.assertTrue(reply["answered"])
        self.assertIn("दूध के साथ न लें, पानी के साथ लें", reply["answer"])
        self.assertNotIn("डॉक्टर ने", reply["answer"])

    def test_model_inventing_ids_or_prose_falls_back_to_keywords(self):
        bad = [
            dict(medicine_ids=["not-mine"], question_type="when", time_of_day="none", note_ids=[]),
            dict(medicine_ids=[], question_type="when", time_of_day="none", note_ids=[],
                 answer="Take it with milk"),
            dict(medicine_ids=[], question_type="invented", time_of_day="none", note_ids=[]),
        ]
        for result in bad:
            with (
                patch("app.assistant.sarvam.enabled", return_value=True),
                patch("app.assistant.sarvam.classify", return_value=result),
            ):
                reply = self.ask("Sample A कब लेनी है?").json()
            self.assertIn("08:00 today", reply["answer"])
            self.assertNotIn("milk", reply["answer"])

    def test_model_outage_falls_back_to_keywords(self):
        with (
            patch("app.assistant.sarvam.enabled", return_value=True),
            patch("app.assistant.sarvam.classify", side_effect=sarvam.SarvamError("down")),
        ):
            self.assertIn("08:00 today", self.ask("Sample A कब लेनी है?").json()["answer"])

    def test_voice_question_end_to_end(self):
        with (
            patch("app.assistant.sarvam.enabled", return_value=True),
            patch("app.assistant.sarvam.classify", side_effect=sarvam.SarvamError("down")),
            patch("app.assistant.sarvam.transcribe", return_value=("Sample A कब लेनी है?", "hi-IN")),
        ):
            reply = self.client.post(
                "/api/ask/voice", files={"audio": ("v.webm", io.BytesIO(b"x"), "audio/webm")}
            ).json()
        self.assertEqual(reply["transcript"], "Sample A कब लेनी है?")
        self.assertIn("08:00 today", reply["answer"])

    def test_transcribe_endpoint_returns_the_heard_text_without_answering(self):
        with (
            patch("app.assistant.sarvam.enabled", return_value=True),
            patch("app.assistant.sarvam.transcribe", return_value=("paracetamol कब लेनी है", "hi-IN")),
        ):
            got = self.client.post(
                "/api/transcribe", files={"audio": ("v.wav", io.BytesIO(b"x"), "audio/wav")}
            )
        self.assertEqual(got.json(), {"transcript": "paracetamol कब लेनी है", "language_code": "hi-IN"})

    def test_speech_failure_tells_the_user_why(self):
        with (
            patch("app.assistant.sarvam.enabled", return_value=True),
            patch("app.assistant.sarvam.transcribe", side_effect=sarvam.SarvamError("HTTP 400: Invalid file type")),
        ):
            got = self.client.post(
                "/api/transcribe", files={"audio": ("v.wav", io.BytesIO(b"x"), "audio/wav")}
            )
        self.assertEqual(got.status_code, 502)
        self.assertIn("Invalid file type", got.json()["detail"])

    def test_voice_without_key_says_type_instead(self):
        response = self.client.post(
            "/api/ask/voice", files={"audio": ("v.webm", io.BytesIO(b"x"), "audio/webm")}
        )
        self.assertEqual(response.status_code, 503)

    def test_other_browser_cannot_see_or_use_my_notes(self):
        line_id = self.items[0]["id"]
        self.client.post("/api/notes", json=dict(
            line_id=line_id, text="पानी के साथ", source="caregiver", confirmed=True))
        other = self.other_browser()
        self.assertEqual(other.get("/api/assistant").json()["notes"], [])
        self.assertEqual(
            other.post("/api/notes", json=dict(
                line_id=line_id, text="x", source="doctor", confirmed=True)).status_code, 404)
        self.assertIn("There is no prescription yet", self.ask("When do I take it?", other).json()["answer"])

    def test_replacing_the_plan_removes_its_notes_and_questions(self):
        self.ask("Sample A दूध के साथ लेनी है?")
        self.client.post("/api/notes", json=dict(
            line_id=self.items[0]["id"], text="पानी", source="doctor", confirmed=True))
        plan_id = self.client.get("/api/review").json()["plan"]["id"]
        upload_sample(self.client, plan_id).raise_for_status()
        after = self.client.get("/api/assistant").json()
        self.assertEqual((after["notes"], after["questions"]), ([], []))

    def test_note_transcription_and_readback(self):
        with patch("app.assistant.sarvam.enabled", return_value=True), patch(
            "app.assistant.sarvam.transcribe", return_value=("पानी के साथ लें", "hi-IN")
        ):
            got = self.client.post(
                "/api/notes/transcribe", files={"audio": ("n.webm", io.BytesIO(b"x"), "audio/webm")}
            ).json()
        self.assertEqual(got["transcript"], "पानी के साथ लें")
        self.assertEqual(self.client.post("/api/notes/preview", json={"text": "पानी"}).content, WAV)


if __name__ == "__main__":
    unittest.main()
