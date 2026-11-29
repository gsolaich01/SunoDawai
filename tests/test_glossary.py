"""Common prescription terms are spelled out by fixed tables; ambiguous ones are never guessed."""

import unittest

from app.medvoice import glossary
from app.medvoice.review import review_extraction
from app.medvoice.schemas import ExtractedMedicine


def extracted(**fields):
    base = dict(
        raw_line="x", raw_name="Tab. Pantop 40mg", raw_strength="40 mg", raw_dose="1 tab",
        raw_schedule="OD", raw_food=None, raw_duration=None, raw_route=None, box=None,
        legibility="clear", unclear_fields=[],
    )
    return ExtractedMedicine(**(base | fields))


class ExpandTests(unittest.TestCase):
    def test_dosage_forms_in_names(self):
        for raw, spoken in [
            ("Tab. ceroxim 250mg", "Tablet ceroxim 250mg"),
            ("Syp. Co-faid", "Syrup Co-faid"),
            ("Cap Omez", "Capsule Omez"),
            ("Inj. Zofer", "Injection Zofer"),
            ("Syr Ascoril", "Syrup Ascoril"),
            ("Paracetamol", "Paracetamol"),
        ]:
            self.assertEqual(glossary.display_name(raw), spoken)

    def test_form_is_detected_from_the_name_or_the_dose(self):
        self.assertEqual(glossary.detect_form("Syp. X"), "Syrup")
        self.assertEqual(glossary.detect_form("Pantop", "1 tab"), "Tablet")
        self.assertIsNone(glossary.detect_form("Pantop", None))

    def test_frequencies(self):
        cases = {
            "BD": "twice a day", "bd": "twice a day", "BID": "twice a day",
            "TDS": "three times a day", "TID": "three times a day", "QID": "four times a day",
            "HS": "at bedtime", "SOS": "when needed", "PRN": "when needed",
            "STAT": "immediately", "OD": "once a day",
        }
        for term, spoken in cases.items():
            self.assertEqual(glossary.expand(term, oral=True), spoken, term)

    def test_meal_timing_and_combinations(self):
        self.assertEqual(glossary.expand("BD AC", True), "twice a day before food")
        self.assertEqual(glossary.expand("TDS PC", True), "three times a day after food")

    def test_x_y_z_counts(self):
        self.assertEqual(glossary.expand("1-0-1", True), "1 dose in the morning and 1 dose at night")
        self.assertEqual(
            glossary.expand("1-1-1", True),
            "1 dose in the morning and 1 dose in the afternoon and 1 dose at night",
        )
        self.assertEqual(glossary.expand("2-0-1", True), "2 doses in the morning and 1 dose at night")
        self.assertEqual(glossary.expand("0-0-1", True), "1 dose at night")

    def test_durations(self):
        self.assertEqual(glossary.expand("x 3 days", True), "for 3 days")
        self.assertEqual(glossary.expand("× 5 d", True), "for 5 days")
        self.assertEqual(glossary.expand("for 2 weeks", True), "for 2 weeks")
        self.assertEqual(glossary.expand("7 days", True), "7 days")
        self.assertEqual(glossary.expand("Review after 3 days", True), "Review after 3 days")

    def test_loose_forms_in_sentences(self):
        self.assertEqual(glossary.expand("1 tab daily after dinner", True), "1 tablet daily after dinner")
        self.assertEqual(glossary.expand("2 caps at night", True), "2 capsules at night")

    def test_od_is_not_guessed_for_non_oral_products(self):
        self.assertEqual(glossary.expand("OD", oral=False), "OD")
        self.assertEqual(glossary.unresolved("OD", oral=False), ["OD"])
        self.assertEqual(glossary.unresolved("OD", oral=True), [])

    def test_always_ambiguous_terms_are_left_alone(self):
        for term in ("QD", "OU", "OS"):
            self.assertEqual(glossary.expand(term, True), term)
            self.assertEqual(glossary.unresolved(term, True), [term])

    def test_terms_inside_words_are_not_touched(self):
        for word in ("Product", "Body", "Hospital", "Odd"):
            self.assertEqual(glossary.expand(word, True), word)

    def test_eye_route_makes_a_tablet_name_non_oral(self):
        self.assertFalse(glossary.is_oral("Tablet", "eye"))
        self.assertTrue(glossary.is_oral("Tablet", "by mouth"))
        self.assertFalse(glossary.is_oral(None))


class ReviewGateTests(unittest.TestCase):
    def reasons(self, **fields):
        return review_extraction(extracted(**fields)).reasons

    def test_standard_shorthand_no_longer_blocks_a_clear_tablet(self):
        for schedule in ("OD", "BD", "TDS", "QID", "HS", "1-0-1", "BD AC", "SOS"):
            self.assertEqual(self.reasons(raw_schedule=schedule), [], schedule)

    def test_od_on_an_eye_product_or_unknown_form_still_blocks(self):
        self.assertTrue(self.reasons(raw_schedule="OD", raw_route="eye"))
        self.assertTrue(self.reasons(raw_name="Pantop", raw_dose="1", raw_schedule="OD"))

    def test_qd_ou_os_still_block(self):
        for schedule in ("QD", "OU", "OS"):
            self.assertTrue(self.reasons(raw_schedule=schedule), schedule)

    def test_unreadable_or_missing_fields_still_block(self):
        self.assertTrue(self.reasons(unclear_fields=["strength"]))
        self.assertTrue(self.reasons(raw_schedule=None))
        self.assertTrue(self.reasons(raw_dose=None))


class StoredFlagsTests(unittest.TestCase):
    def test_startup_rechecks_flags_on_unconfirmed_entries_only(self):
        import os
        import tempfile
        from unittest.mock import patch

        from app.store import initialize, transaction

        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, DATA_DIR=folder):
            initialize()
            evidence = extracted(raw_schedule="BD").model_dump_json()
            with transaction(True) as db:
                db.execute("INSERT INTO plans(owner,id,sample,image) VALUES('o','p',0,NULL)")
                for ident, status in (("draft", "draft"), ("held", "held"), ("done", "approved")):
                    db.execute(
                        "INSERT INTO lines(id,owner,position,evidence,reasons,status) VALUES(?,?,0,?,?,?)",
                        (ident, "o", evidence, '["BD flagged under the old rules"]', status),
                    )
                db.execute(
                    "INSERT INTO lines(id,owner,position,evidence,reasons) VALUES('old','o',1,'{not json',?)",
                    ('["kept"]',),
                )
            initialize()
            with transaction() as db:
                got = {r["id"]: r["reasons"] for r in db.execute("SELECT id,reasons FROM lines")}
        self.assertEqual(got["draft"], "[]")
        self.assertEqual(got["held"], "[]")
        self.assertEqual(got["done"], '["BD flagged under the old rules"]')  # confirmed: untouched
        self.assertEqual(got["old"], '["kept"]')  # unreadable evidence: untouched


if __name__ == "__main__":
    unittest.main()
