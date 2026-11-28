"""Answers come back entirely in the person's language, or fall back to English: never a
half-translated mix, and never with a changed number or a mangled medicine name."""

import base64
import json
import os
import tempfile
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app import language, sarvam
from app.main import app
from tests.fixture import upload_sample

WAV = b"RIFF-fake-wav"


def fake_translate(table):
    """A translator that swaps known English phrases and leaves everything else (tokens too)."""

    def translate(text, target):
        for english, other in table.items():
            text = text.replace(english, other)
        return text

    return translate


class DetectTests(unittest.TestCase):
    def test_what_the_person_spoke_wins(self):
        for code, short in [("hi-IN", "hi"), ("mr-IN", "mr"), ("ta-IN", "ta"), ("pa-IN", "pa"), ("en-IN", "en")]:
            self.assertEqual(language.detect_language("anything", code), short)

    def test_unsupported_spoken_language_falls_back_to_the_text(self):
        self.assertEqual(language.detect_language("hello there", "ur-IN"), "en")

    def test_script_decides_for_typed_questions(self):
        with patch("app.language.sarvam.enabled", return_value=False):
            cases = {
                "what time do I take it": "en", "ਇਹ ਦਵਾਈ ਕਦੋਂ ਲੈਣੀ ਹੈ": "pa", "આ દવા ક્યારે લેવી": "gu",
                "இந்த மருந்தை எப்போது": "ta", "ఈ మందు ఎప్పుడు": "te", "ಈ ಔಷಧ ಯಾವಾಗ": "kn",
                "ഈ മരുന്ന് എപ്പോൾ": "ml", "এই ওষুধ কখন": "bn", "କେବେ": "od", "दवाई कब लेनी है": "hi",
            }
            for text, expected in cases.items():
                self.assertEqual(language.detect_language(text), expected, text)

    def test_devanagari_asks_sarvam_because_hindi_and_marathi_share_it(self):
        with (
            patch("app.language.sarvam.enabled", return_value=True),
            patch("app.language.sarvam.identify_language", return_value="mr-IN") as lid,
        ):
            self.assertEqual(language.detect_language("औषध कधी घ्यायचे"), "mr")
        lid.assert_called_once()

    def test_identification_failure_defaults_to_hindi_for_devanagari(self):
        with (
            patch("app.language.sarvam.enabled", return_value=True),
            patch("app.language.sarvam.identify_language", side_effect=sarvam.SarvamError("down")),
        ):
            self.assertEqual(language.detect_language("दवाई कब"), "hi")


class LocalizeTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, SARVAM_API_KEY="k")
        env.start()
        self.addCleanup(env.stop)

    def run_with(self, translator, text, lang="hi", names=("zerodol-P",)):
        with patch("app.language.sarvam.translate", side_effect=translator):
            return language.localize(text, lang, list(names))

    def test_english_is_never_translated(self):
        with patch("app.language.sarvam.translate", side_effect=AssertionError("must not be called")):
            self.assertEqual(language.localize("Take 1 tablet.", "en"), ("Take 1 tablet.", True))

    def test_names_are_protected_and_restored_exactly(self):
        seen = []

        def translator(text, target):
            seen.append(text)
            return text.replace("Take", "लें").replace("tablet", "गोली")

        out, ok = self.run_with(translator, "Take 1 tablet of zerodol-P daily.")
        self.assertTrue(ok)
        self.assertEqual(out, "लें 1 गोली of zerodol-P daily.")
        self.assertNotIn("zerodol-P", seen[0])  # the translator never saw the name
        self.assertIn("MED1", seen[0])

    def test_a_dropped_name_token_falls_back_to_english(self):
        out, ok = self.run_with(lambda t, _: t.replace("MED1", ""), "Take zerodol-P daily.")
        self.assertEqual((out, ok), ("Take zerodol-P daily.", False))

    def test_a_changed_number_falls_back_to_english(self):
        for wrong in ("Take 2 tablets.", "Take tablets.", "Take 10 tablets."):
            out, ok = self.run_with(lambda t, _, w=wrong: w, "Take 1 tablets.")
            self.assertEqual((out, ok), ("Take 1 tablets.", False), wrong)

    def test_native_digits_for_the_same_number_are_accepted(self):
        out, ok = self.run_with(lambda t, _: "२ गोली लें", "Take 2 tablets.")
        self.assertEqual((out, ok), ("२ गोली लें", True))

    def test_numbers_inside_protected_names_do_not_confuse_the_check(self):
        out, ok = self.run_with(lambda t, _: t.replace("Take", "लें"), "Take Pantop 40mg, 1 tablet.", names=("Pantop 40mg",))
        self.assertEqual((out, ok), ("लें Pantop 40mg, 1 tablet.", True))

    def test_translator_outage_or_no_key_falls_back_to_english(self):
        with patch("app.language.sarvam.translate", side_effect=sarvam.SarvamError("down")):
            self.assertEqual(language.localize("Take 1 tablet.", "hi"), ("Take 1 tablet.", False))
        with patch.dict(os.environ, SARVAM_API_KEY=""):
            self.assertEqual(language.localize("Take 1 tablet.", "hi"), ("Take 1 tablet.", False))

    def test_unsupported_language_and_empty_output_fall_back(self):
        self.assertEqual(language.localize("Take 1.", "ur"), ("Take 1.", False))
        self.assertEqual(self.run_with(lambda t, _: "   ", "Take 1 tablet."), ("Take 1 tablet.", False))

    def test_long_text_is_split_without_losing_anything(self):
        text = " ".join(f"Sentence number {i} takes {i} tablets." for i in range(200))
        parts = language.chunks(text, 500)
        self.assertTrue(all(len(p) <= 500 for p in parts))
        self.assertEqual(" ".join(parts), text)
        calls = []
        out, ok = self.run_with(lambda t, _: calls.append(t) or t, text)
        self.assertTrue(ok and len(calls) == len(language.chunks(text)))


class QuestionMappingInEveryLanguageTests(unittest.TestCase):
    meds = [dict(id="L1", name="Pantop", strength="40 mg")]

    def test_the_backup_matcher_understands_which_medicine_in_the_morning_in_every_language(self):
        from app.assistant import keyword_map

        questions = {
            "mr": "सकाळी कोणते औषध घ्यायचे आहे?", "ta": "காலையில் எந்த மருந்து எடுக்க வேண்டும்?",
            "gu": "સવારે કઈ દવા લેવી?", "pa": "ਸਵੇਰੇ ਕਿਹੜੀ ਦਵਾਈ ਲੈਣੀ ਹੈ?", "te": "ఉదయం ఏ మందు వేసుకోవాలి?",
            "kn": "ಬೆಳಿಗ್ಗೆ ಯಾವ ಔಷಧ ತೆಗೆದುಕೊಳ್ಳಬೇಕು?", "ml": "രാവിലെ ഏത് മരുന്ന് കഴിക്കണം?",
            "bn": "সকালে কোন ওষুধ খেতে হবে?", "od": "ସକାଳେ କେଉଁ ଔଷଧ ଖାଇବି?", "hi": "सुबह कौन सी दवाई लेनी है?",
            "en": "Which medicine do I take in the morning?",
        }
        for code, question in questions.items():
            mapped = keyword_map(question, self.meds)
            self.assertEqual((mapped.question_type, mapped.time_of_day), ("when", "morning"), code)

    def test_a_flaky_model_gets_one_retry_before_the_backup(self):
        from app.assistant import map_question

        good = dict(medicine_ids=[], question_type="when", time_of_day="morning", note_ids=[])
        with (
            patch.dict(os.environ, SARVAM_API_KEY="k"),
            patch("app.assistant.sarvam.classify", side_effect=[sarvam.SarvamError("blip"), good]) as call,
        ):
            mapped = map_question("anything", self.meds, [])
        self.assertEqual(call.call_count, 2)
        self.assertEqual(mapped.time_of_day, "morning")

    def test_two_failures_fall_back_to_the_matcher(self):
        from app.assistant import map_question

        with (
            patch.dict(os.environ, SARVAM_API_KEY="k"),
            patch("app.assistant.sarvam.classify", side_effect=sarvam.SarvamError("down")) as call,
        ):
            mapped = map_question("सकाळी कोणते औषध घ्यायचे आहे?", self.meds, [])
        self.assertEqual(call.call_count, 2)
        self.assertEqual((mapped.question_type, mapped.time_of_day), ("when", "morning"))


class SarvamTranslateClientTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, SARVAM_API_KEY="k")
        env.start()
        self.addCleanup(env.stop)

    def mock(self, handler):
        transport = httpx.MockTransport(handler)
        return patch("app.sarvam._client", lambda: httpx.Client(base_url="https://api.sarvam.ai", transport=transport))

    def test_translate_request_shape(self):
        def handler(req):
            body = json.loads(req.content)
            self.assertEqual(req.url.path, "/translate")
            self.assertEqual(req.headers["api-subscription-key"], "k")
            self.assertEqual(
                (body["source_language_code"], body["target_language_code"], body["model"], body["numerals_format"]),
                ("en-IN", "ta-IN", "sarvam-translate:v1", "international"),
            )
            return httpx.Response(200, json={"translated_text": "வணக்கம்"})

        with self.mock(handler):
            self.assertEqual(sarvam.translate("Hello", "ta"), "வணக்கம்")

    def test_identify_language(self):
        with self.mock(lambda r: httpx.Response(200, json={"language_code": "mr-IN", "script_code": "Deva"})):
            self.assertEqual(sarvam.identify_language("औषध"), "mr-IN")

    def test_transcribe_returns_the_detected_language(self):
        with self.mock(lambda r: httpx.Response(200, json={"transcript": " hi ", "language_code": "ta-IN"})):
            self.assertEqual(sarvam.transcribe(b"a", "v.wav", "audio/wav"), ("hi", "ta-IN"))

    def test_empty_translation_is_an_error(self):
        with self.mock(lambda r: httpx.Response(200, json={"translated_text": " "})):
            with self.assertRaises(sarvam.SarvamError):
                sarvam.translate("x", "hi")


class AnswerLanguageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, DATA_DIR=folder.name, GEMINI_API_KEY="", SARVAM_API_KEY="k")
        env.start()
        self.addCleanup(env.stop)
        patch("app.assistant.audio_for", return_value=WAV).start()
        self.addCleanup(patch.stopall)
        self.client = TestClient(app).__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.client.get("/")
        upload_sample(self.client).raise_for_status()
        self.items = self.client.get("/api/review").json()["items"]

    def ask(self, text, lang=None):
        return self.client.post("/api/ask", json={"text": text, "language": lang}).json()

    def test_a_hindi_speaker_gets_a_hindi_answer_spoken_in_hindi(self):
        translator = fake_translate({"Sample A": "Sample A", "One tablet": "एक गोली", "In the morning": "सुबह"})
        with (
            patch("app.assistant.sarvam.classify", side_effect=sarvam.SarvamError("off")),
            patch("app.language.sarvam.translate", side_effect=translator),
            patch("app.assistant.audio_for", return_value=WAV) as speak,
        ):
            reply = self.ask("Sample A कब लेनी है?", "hi-IN")
        self.assertEqual((reply["language"], reply["translated"]), ("hi", True))
        self.assertIn("08:00 today", reply["answer"])
        self.assertTrue(speak.call_args.args[0].startswith("Sample A"))
        self.assertEqual(speak.call_args.args[1], "hi")  # voice matches the text
        self.assertEqual(base64.b64decode(reply["audio_b64"]), WAV)

    def test_the_answer_is_translated_as_a_whole_with_the_medicine_name_protected(self):
        seen = []

        def translator(text, target):
            seen.append((text, target))
            return text.replace("Please ask your doctor or pharmacist.", "कृपया डॉक्टर से पूछें।")

        with (
            patch("app.assistant.sarvam.classify", side_effect=sarvam.SarvamError("off")),
            patch("app.language.sarvam.translate", side_effect=translator),
        ):
            reply = self.ask("Sample A दूध के साथ लेनी है?", "mr-IN")
        self.assertEqual(seen[0][1], "mr")
        self.assertIn("कृपया डॉक्टर से पूछें।", reply["answer"])
        self.assertEqual(reply["language"], "mr")

    def test_translation_trouble_gives_english_and_says_so(self):
        with (
            patch("app.assistant.sarvam.classify", side_effect=sarvam.SarvamError("off")),
            patch("app.language.sarvam.translate", side_effect=sarvam.SarvamError("down")),
            patch("app.assistant.audio_for", return_value=WAV) as speak,
        ):
            reply = self.ask("Sample A कब लेनी है?", "ta-IN")
        self.assertEqual((reply["language"], reply["translated"]), ("en", False))
        self.assertIn("08:00 today", reply["answer"])
        self.assertEqual(speak.call_args.args[1], "en")  # never an English text read by a Tamil voice

    def test_an_english_question_gets_english_with_no_translation_call(self):
        with (
            patch("app.assistant.sarvam.classify", side_effect=sarvam.SarvamError("off")),
            patch("app.language.sarvam.translate", side_effect=AssertionError("not needed")),
        ):
            reply = self.ask("When should I take Sample A?")
        self.assertEqual((reply["language"], reply["translated"]), ("en", True))

    def test_typed_questions_are_detected_by_script(self):
        with (
            patch("app.assistant.sarvam.classify", side_effect=sarvam.SarvamError("off")),
            patch("app.language.sarvam.translate", side_effect=lambda t, _: t) as translate,
        ):
            reply = self.ask("Sample A ਕਦੋਂ ਲੈਣੀ ਹੈ")
        self.assertEqual(reply["language"], "pa")
        self.assertEqual(translate.call_args.args[1], "pa")


class ApprovalWordingLanguageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, DATA_DIR=folder.name, GEMINI_API_KEY="", SARVAM_API_KEY="k")
        env.start()
        self.addCleanup(env.stop)
        patch("app.main.audio_for", return_value=WAV).start()
        self.addCleanup(patch.stopall)
        self.client = TestClient(app).__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.client.get("/")
        upload_sample(self.client).raise_for_status()
        self.row = self.client.get("/api/review").json()["items"][0]

    def approve(self, language):
        body = dict(version=1, checked=True, spoken="", language=language, scheduled="2030-01-01T08:00:00Z")
        return self.client.post(f"/api/lines/{self.row['id']}/approve", json=body)

    def test_empty_wording_is_put_into_the_chosen_language(self):
        with patch("app.language.sarvam.translate", side_effect=lambda t, lang: t.replace("One tablet", "ஒரு மாத்திரை")):
            self.approve("ta").raise_for_status()
        spoken = self.client.get("/api/patient").json()["items"][0]["spoken"]
        self.assertIn("ஒரு மாத்திரை", spoken)
        self.assertIn("Sample A 10 mg", spoken)  # the name is untouched

    def test_default_wording_never_stored_half_translated(self):
        with patch("app.language.sarvam.translate", side_effect=sarvam.SarvamError("down")):
            self.assertEqual(self.approve("ta").status_code, 503)
        self.assertEqual(self.client.get("/api/patient").json()["items"], [])

    def test_english_and_auto_need_no_translation(self):
        with patch("app.language.sarvam.translate", side_effect=AssertionError("no")):
            self.approve("auto").raise_for_status()


if __name__ == "__main__":
    unittest.main()
