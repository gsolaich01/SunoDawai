"""Answers sound like a person reading the confirmed instructions, and a time-of-day
question lists only the medicines in that part of the day."""

import unittest

from app import assistant
from app.assistant import QuestionMap, compose_answer


def med(name, schedule, clarification=None, status="approved", **fields):
    evidence = dict(
        raw_name=name, raw_strength=None, raw_dose=None, raw_schedule=schedule, raw_food=None,
        raw_duration=None, raw_route=None, raw_instructions=None, unclear_fields=[],
        legibility="clear",
    ) | fields
    return dict(
        id=name, status=status, evidence=evidence, clarification=clarification,
        clarified_by="doctor" if clarification else None,
        clarified_at="2026-11-28T10:00:00+00:00" if clarification else None,
    )


PRESCRIPTION = [
    med("Tab. ceroxim 250mg", "BD", "1 टैबलेट डेली"),
    med("Tab. Pantop 40mg", "OD", "1 tab daily after dinner"),
    med("Tab. zerodol-P", "BD", "1 tab daily after breakfast and dinner"),
    med("Tab. Surbex-XT", "OD", "1 tab daily after dinner"),
    med("Syp. Co-faid", "BD", "2 tabel spoon syrup after breakfast dinner"),
]


def ask(kind="when", tod="none", ids=()):
    return QuestionMap(medicine_ids=list(ids), question_type=kind, time_of_day=tod, note_ids=[])


class TimeOfDayTests(unittest.TestCase):
    def test_morning_lists_only_the_morning_medicines(self):
        text = compose_answer(PRESCRIPTION, [], ask(tod="morning")).text
        self.assertIn("Tablet zerodol-P: 1 tablet daily after breakfast and dinner", text)
        self.assertIn("Syrup Co-faid: 2 tabel spoon syrup after breakfast dinner", text)
        self.assertNotIn("Pantop", text)
        self.assertNotIn("Surbex", text)

    def test_medicine_with_no_time_given_is_named_once_not_guessed(self):
        text = compose_answer(PRESCRIPTION, [], ask(tod="morning")).text
        self.assertIn("The time is not stated for: Tablet ceroxim 250mg (1 टैबलेट डेली).", text)
        self.assertNotIn("Tablet ceroxim 250mg:", text)  # not claimed as a morning medicine

    def test_night_and_evening_include_after_dinner(self):
        for tod in ("night", "evening"):
            text = compose_answer(PRESCRIPTION, [], ask(tod=tod)).text
            for name in ("Pantop", "zerodol-P", "Surbex", "Co-faid"):
                self.assertIn(name, text, (tod, name))

    def test_nothing_in_that_part_of_the_day(self):
        text = compose_answer(PRESCRIPTION, [], ask(tod="afternoon")).text
        self.assertIn("There is no medicine for the afternoon", text)

    def test_clock_times_place_a_medicine_in_the_day(self):
        lines = [med("Tab. A", "08:00 today"), med("Tab. B", "9 PM"), med("Tab. C", "1 pm")]
        for tod, name in (("morning", "Tablet A"), ("night", "Tablet B"), ("afternoon", "Tablet C")):
            text = compose_answer(lines, [], ask(tod=tod)).text
            self.assertIn(name, text)
            self.assertEqual(sum(n in text for n in ("Tablet A", "Tablet B", "Tablet C")), 1, (tod, text))

    def test_x_y_z_counts_are_spoken_for_the_slot_with_a_check_note(self):
        text = compose_answer([med("Tab. D", "1-0-1")], [], ask(tod="morning")).text
        self.assertIn("Tablet D: 1 dose in the morning", text)
        self.assertIn(assistant.GLOSSARY_NOTE, text)
        self.assertNotIn("1-0-1", text)

    def test_a_zero_slot_in_the_count_is_not_spoken_as_zero(self):
        text = compose_answer([med("Tab. E", "1-0-1")], [], ask(tod="afternoon")).text
        self.assertNotIn("Tablet E:", text)

    def test_held_entries_are_never_described(self):
        lines = [med("Tab. F", "BD", "after breakfast", status="held")]
        text = compose_answer(lines, [], ask(tod="morning")).text
        self.assertNotIn("after breakfast", text)
        self.assertIn("Tablet F", text)  # named only as having no confirmed time


class PlainSpeechTests(unittest.TestCase):
    def test_no_reading_back_of_where_it_came_from(self):
        for kind in ("how_to_take", "when", "dose", "food", "duration"):
            for tod in ("none", "morning"):
                text = compose_answer(PRESCRIPTION, [], ask(kind, tod)).text
                for stilted in ("written on the prescription", "told on", "November", "timing:", "dose:"):
                    self.assertNotIn(stilted, text, (kind, tod, stilted))

    def test_one_medicine_is_a_single_informative_sentence(self):
        text = compose_answer(PRESCRIPTION, [], ask("how_to_take", ids=("Tab. Pantop 40mg",))).text
        self.assertEqual(text, "Tablet Pantop 40mg: 1 tablet daily after dinner.")

    def test_unwritten_things_are_not_filled_in(self):
        answer = compose_answer([med("Tab. G", None)], [], ask("food"))
        self.assertTrue(answer.ask_doctor)
        self.assertNotIn("Tablet G:", answer.text)

    def test_unclear_part_is_flagged_not_read(self):
        lines = [med("Tab. H", "illegible", unclear_fields=["schedule"], raw_dose="1 tab")]
        text = compose_answer(lines, [], ask("how_to_take")).text
        self.assertIn("Tablet H: 1 tablet.", text)
        self.assertIn("the timing could not be read", text)
        self.assertNotIn("illegible", text)


if __name__ == "__main__":
    unittest.main()
