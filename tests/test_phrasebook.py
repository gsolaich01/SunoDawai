"""The built-in phrase table must cover every fixed sentence, and must be safe to speak."""

import unittest

from app import language
from app.phrasebook import required_phrases


class PhrasebookTests(unittest.TestCase):
    def test_every_required_phrase_is_translated_into_hindi_and_punjabi(self):
        book = language.phrasebook()
        for lang in ("hi", "pa"):
            missing = [p for p in required_phrases() if not book.get(lang, {}).get(p, "").strip()]
            self.assertEqual(missing, [], f"{lang} is missing phrases: regenerate app/phrases.json")

    def test_the_table_has_no_stale_entries(self):
        for lang in ("hi", "pa"):
            self.assertEqual(set(language.phrasebook()[lang]) - set(required_phrases()), set())

    def test_templates_keep_their_number_slot(self):
        for lang in ("hi", "pa"):
            for phrase, translated in language.phrasebook()[lang].items():
                self.assertEqual(phrase.count("{n}"), translated.count("{n}"), (lang, phrase))

    def test_no_phrase_reads_as_a_clock_time(self):
        for lang, words in (("hi", "बजे"), ("pa", "ਵਜੇ")):
            for phrase, translated in language.phrasebook()[lang].items():
                self.assertNotIn(words, translated, (lang, phrase))

    def test_the_two_spoons_never_share_a_word(self):
        for lang in ("hi", "pa"):
            book = language.phrasebook()[lang]
            self.assertNotEqual(book["1 teaspoon"], book["1 tablespoon"])
            self.assertNotEqual(book["{n} teaspoons"], book["{n} tablespoons"])

    def test_dose_counts_are_doses_not_bare_numbers(self):
        book = language.phrasebook()
        self.assertIn("खुराक", book["hi"]["1 dose in the morning"])
        self.assertIn("ਖੁਰਾਕ", book["pa"]["1 dose in the morning"])

    def test_voice_has_no_gender_in_its_refusals(self):
        refusal = language.phrasebook()["hi"]["I do not have this information, so I cannot answer it."]
        self.assertNotIn("सकती", refusal)

    def test_offline_translation_protects_names_and_rejects_changed_numbers(self):
        out, ok = language.localize_offline("Tablet MedX 40mg: 2 tablets, once a day.", "hi", ["MedX 40mg"])
        self.assertEqual((out, ok), ("टैबलेट MedX 40mg: 2 टैबलेट, दिन में एक बार।", True))
        self.assertEqual(language.localize_offline("Take with grapefruit.", "hi", []), ("Take with grapefruit.", False))
        self.assertEqual(language.localize_offline("once a day", "ur", [])[1], False)


if __name__ == "__main__":
    unittest.main()
