"""Key-free demo mode: the built-in prescription, answers in English, Hindi and Punjabi
from the built-in phrase table, and a hard guarantee against half-translated sentences."""

import base64
import os
import re
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import assistant, demo, language
from app.assistant import QuestionMap, compose_answer, protected_names
from app.main import app
from app.phrasebook import required_phrases

WAV = b"RIFF-fake-wav"


def demo_lines(**changes):
    return [
        dict(id=m.raw_name, status="draft", evidence=m.model_dump(mode="json"), clarification=None) | changes
        for m in demo.demo_medicines()
    ]


def ask(kind="when", tod="none", ids=()):
    return QuestionMap(medicine_ids=list(ids), question_type=kind, time_of_day=tod, note_ids=[])


def latin_outside_names(text, names):
    for name in names:
        text = text.replace(name, "")
    return [w for w in re.findall(r"[A-Za-z]{2,}", text) if not w.isupper() and w.lower() not in language.ABBREVIATION_OK]


class DemoDataTests(unittest.TestCase):
    def test_five_clear_entries_and_one_deliberately_flagged(self):
        from app.medvoice.review import review_extraction

        flagged = [m.raw_name for m in demo.demo_medicines() if review_extraction(m).reasons]
        self.assertEqual(flagged, ["Tab. Metformin"])

    def test_every_row_has_a_crop_box_inside_the_image(self):
        for m in demo.demo_medicines():
            self.assertTrue(0 <= m.box.ymin < m.box.ymax <= 1000)

    def test_the_image_exists_and_is_stored_as_a_jpeg(self):
        self.assertTrue(demo.demo_image_jpeg().startswith(b"\xff\xd8"))


class DemoAnswersInEveryLanguageTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, SARVAM_API_KEY="", GEMINI_API_KEY="")
        env.start()
        self.addCleanup(env.stop)
        self.lines = demo_lines()
        self.names = protected_names(self.lines)

    def english(self, kind="how_to_take", tod="none", ids=None):
        ids = [l["id"] for l in self.lines] if ids is None else ids
        return compose_answer(self.lines, [], ask(kind, tod, ids)).text

    def test_morning_in_english_lists_the_right_medicines(self):
        text = self.english("when", "morning", [])
        self.assertIn("Tablet Pantoprazole 40mg: 1 tablet, once a day, before breakfast", text)
        self.assertIn("Tablet Calcium-D3 500mg: 1 dose in the morning, after food", text)
        self.assertNotIn("Cetirizine", text.split("The time is not stated")[0])
        self.assertIn("The time is not stated for:", text)

    def test_every_part_of_the_day_and_every_medicine_translates_fully_or_not_at_all(self):
        questions = [self.english("when", tod, []) for tod in ("morning", "afternoon", "evening", "night")]
        questions += [self.english("how_to_take", ids=[l["id"]]) for l in self.lines]
        questions += [self.english(kind) for kind in ("dose", "food", "duration", "when")]
        for lang in ("hi", "pa"):
            for text in questions:
                out, ok = language.localize(text, lang, self.names)
                self.assertTrue(ok, (lang, text))
                self.assertEqual(latin_outside_names(out, self.names), [], (lang, out))
                self.assertEqual(language.numbers(out), language.numbers(text), (lang, text))
                self.assertNotIn("बजे", out)
                self.assertNotIn("ਵਜੇ", out)  # a dose count is never a clock time

    def test_hindi_morning_answer(self):
        out, ok = language.localize(self.english("when", "morning", []), "hi", self.names)
        self.assertTrue(ok)
        self.assertIn("सुबह आपको ये दवाइयाँ लेनी हैं:", out)
        self.assertIn("टैबलेट Pantoprazole 40mg: 1 टैबलेट, दिन में एक बार, नाश्ते से पहले", out)
        self.assertIn("सुबह 1 खुराक", out)

    def test_punjabi_morning_answer(self):
        out, ok = language.localize(self.english("when", "morning", []), "pa", self.names)
        self.assertTrue(ok)
        self.assertIn("ਸਵੇਰੇ ਤੁਹਾਨੂੰ ਇਹ ਦਵਾਈਆਂ ਲੈਣ ਦੀ ਲੋੜ ਹੈ:", out)
        self.assertIn("ਸਵੇਰੇ 1 ਖੁਰਾਕ", out)

    def test_syrup_spoons_are_not_confused(self):
        text = self.english("how_to_take", ids=["Syp. Demo-Cough"])
        self.assertIn("2 teaspoons", text)
        hi, _ = language.localize(text, "hi", self.names)
        pa, _ = language.localize(text, "pa", self.names)
        self.assertIn("2 छोटे चम्मच", hi)
        self.assertIn("2 ਛੋਟੇ ਚਮਚੇ", pa)

    def test_a_sarvam_outage_falls_back_to_the_built_in_table_not_to_english(self):
        from app import sarvam

        text = self.english("when", "morning", [])
        with (
            patch.dict(os.environ, SARVAM_API_KEY="a-real-looking-key"),
            patch("app.language.sarvam.translate", side_effect=sarvam.SarvamError("down")),
        ):
            out, ok = language.localize(text, "hi", self.names)
        self.assertTrue(ok)
        self.assertIn("सुबह आपको ये दवाइयाँ लेनी हैं:", out)

    def test_with_a_key_sarvam_is_preferred_over_the_table(self):
        text = self.english("when", "morning", [])
        with (
            patch.dict(os.environ, SARVAM_API_KEY="a-real-looking-key"),
            patch("app.language.sarvam.translate", side_effect=lambda t, _: t),
        ):
            out, ok = language.localize(text, "hi", self.names)
        self.assertEqual((out, ok), (text, True))  # the (identity) online translation was used

    def test_unsupported_language_gives_english_not_a_mixture(self):
        text = self.english("when", "morning", [])
        self.assertEqual(language.localize(text, "ta", self.names), (text, False))

    def test_unknown_words_force_english_instead_of_a_half_translation(self):
        lines = demo_lines()
        lines[0]["clarification"] = "1 tab daily with grapefruit juice"
        text = compose_answer(lines, [], ask("how_to_take", ids=["Tab. Paracetamol"])).text
        self.assertEqual(language.localize(text, "hi", protected_names(lines)), (text, False))

    def test_a_clarification_made_of_known_words_translates(self):
        lines = demo_lines()
        lines[0]["clarification"] = "1 tab daily after dinner"
        text = compose_answer(lines, [], ask("how_to_take", ids=["Tab. Paracetamol"])).text
        out, ok = language.localize(text, "hi", protected_names(lines))
        self.assertTrue(ok)
        self.assertIn("1 टैबलेट रोज़ाना रात के खाने के बाद", out)


class FindingTheMedicineWithoutKeysTests(unittest.TestCase):
    meds = [dict(id=m.raw_name, name=m.raw_name, strength=m.raw_strength) for m in demo.demo_medicines()]

    def ids(self, question):
        return assistant.keyword_map(question, self.meds).medicine_ids

    def test_a_latin_name_inside_a_hindi_or_punjabi_question_is_found(self):
        self.assertEqual(self.ids("क्या मैं Paracetamol दूध के साथ ले सकता हूँ?"), ["Tab. Paracetamol"])
        self.assertEqual(self.ids("Pantoprazole ਕਦੋਂ ਲੈਣੀ ਹੈ?"), ["Tab. Pantoprazole"])

    def test_a_main_word_of_the_name_is_enough(self):
        self.assertEqual(self.ids("calcium kab leni hai"), ["Tab. Calcium-D3"])
        self.assertEqual(self.ids("how much of the cough syrup"), ["Syp. Demo-Cough"])

    def test_a_shared_word_never_matches_two_medicines(self):
        twins = [dict(id="A", name="Sample A", strength=None), dict(id="B", name="Sample B", strength=None)]
        for question, expected in [("Sample B कितनी लेनी है", ["B"]), ("when is Sample A", ["A"]), ("sample", [])]:
            self.assertEqual(assistant.keyword_map(question, twins).medicine_ids, expected, question)

    def test_no_medicine_named_means_none_not_a_guess(self):
        self.assertEqual(self.ids("which medicine in the morning"), [])
        self.assertEqual(self.ids("tablet"), [])  # the form word alone names nothing

    def test_a_milk_question_about_a_named_medicine_goes_to_the_doctors_list(self):
        mapped = assistant.keyword_map("can I take Paracetamol with milk", self.meds)
        answer = compose_answer(demo_lines(), [], mapped)
        self.assertEqual((answer.ask_doctor, answer.line_id), (True, "Tab. Paracetamol"))


class DemoEndpointTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, DATA_DIR=folder.name, SARVAM_API_KEY="", GEMINI_API_KEY="")
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(app).__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.client.get("/")

    def load(self, previous_id=None):
        return self.client.post("/api/demo", json={"previous_id": previous_id})

    def test_the_main_screen_and_review_work_with_no_keys(self):
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("SunoDawai", page.text)
        state = self.client.get("/api/review").json()
        self.assertEqual((state["live_enabled"], state["voice_enabled"], state["plan"]), (False, False, None))

    def test_upload_without_a_key_says_key_not_set(self):
        got = self.client.post("/api/upload", data={"consent": True}, files={"file": ("x.png", b"x", "image/png")})
        self.assertEqual(got.status_code, 503)
        self.assertIn("GEMINI_API_KEY", got.json()["detail"])

    def test_loading_the_demo_creates_the_plan_and_serves_its_image(self):
        self.load().raise_for_status()
        items = self.client.get("/api/review").json()["items"]
        self.assertEqual(len(items), 6)
        self.assertEqual([bool(i["reasons"]) for i in items], [False] * 5 + [True])
        image = self.client.get("/api/source")
        self.assertTrue(image.content.startswith(b"\xff\xd8"))
        self.assertEqual(image.headers["content-type"], "image/jpeg")

    def test_replacing_needs_the_current_plan_id_and_other_browsers_are_isolated(self):
        self.load().raise_for_status()
        self.assertEqual(self.load().status_code, 409)
        plan_id = self.client.get("/api/review").json()["plan"]["id"]
        self.load(plan_id).raise_for_status()
        other = TestClient(app).__enter__()
        self.addCleanup(other.__exit__, None, None, None)
        other.get("/")
        self.assertIsNone(other.get("/api/review").json()["plan"])

    def test_questions_are_answered_in_hindi_punjabi_and_english_with_no_keys(self):
        self.load().raise_for_status()
        cases = {"hi-IN": "सुबह आपको ये दवाइयाँ लेनी हैं:", "pa-IN": "ਸਵੇਰੇ ਤੁਹਾਨੂੰ ਇਹ ਦਵਾਈਆਂ ਲੈਣ ਦੀ ਲੋੜ ਹੈ:", "en-IN": "In the morning you need to take these medicines:"}
        for code, lead in cases.items():
            with patch("app.assistant.audio_for", return_value=WAV) as speak:
                reply = self.client.post("/api/ask", json={"text": "morning medicines", "language": code}).json()
            self.assertEqual((reply["translated"], reply["language"]), (True, code[:2]), code)
            self.assertIn(lead, reply["answer"], code)
            self.assertEqual(speak.call_args.args[1], code[:2])  # the voice matches the text
            self.assertEqual(base64.b64decode(reply["audio_b64"]), WAV)

    def test_a_language_without_a_built_in_table_falls_back_to_english_and_says_so(self):
        self.load().raise_for_status()
        with patch("app.assistant.audio_for", return_value=WAV) as speak:
            reply = self.client.post("/api/ask", json={"text": "morning medicines", "language": "ta-IN"}).json()
        self.assertEqual((reply["translated"], reply["language"]), (False, "en"))
        self.assertEqual(speak.call_args.args[1], "en")

    def test_the_flagged_demo_entry_can_be_clarified_then_confirmed(self):
        self.load().raise_for_status()
        flagged = self.client.get("/api/review").json()["items"][5]
        self.client.post(
            f"/api/lines/{flagged['id']}/clarify",
            json=dict(version=1, text="500 mg once a day after dinner", source="doctor", confirmed=True),
        ).raise_for_status()
        with patch("app.main.audio_for", return_value=WAV):
            approved = self.client.post(
                f"/api/lines/{flagged['id']}/approve",
                json=dict(version=2, checked=True, spoken="", language="auto", scheduled="2030-01-01T08:00:00Z"),
            )
        self.assertEqual(approved.status_code, 200)


if __name__ == "__main__":
    unittest.main()
