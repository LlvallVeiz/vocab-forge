"""Tests for vocab-forge (stdlib unittest only)."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vocab_forge import leitner
from vocab_forge.bank import (
    Bank,
    BankError,
    Word,
    compute_stats,
    export_words,
    import_words,
    load_bank,
    load_starter_words,
    save_bank,
)
from vocab_forge.cli import main
from vocab_forge.quiz import (
    MODE_FILL_BLANK,
    MODE_MEANING_TO_WORD,
    MODE_WORD_TO_MEANING,
    check_answer,
    mask_example,
    normalize_answer,
    run_quiz,
    select_quiz_words,
    split_glosses,
)

TODAY = date(2026, 12, 7)


def make_word(word="abundant", meaning="melimpah, berlimpah",
              example="The region has abundant rainfall.", **kw):
    return Word(word=word, meaning=meaning, example=example, **kw)


class LeitnerTests(unittest.TestCase):
    def test_promote_moves_up_one_box(self):
        self.assertEqual(leitner.promote(1), 2)
        self.assertEqual(leitner.promote(3), 4)

    def test_promote_caps_at_box_5(self):
        self.assertEqual(leitner.promote(5), 5)

    def test_demote_returns_to_box_1(self):
        for box in (1, 2, 3, 4, 5):
            self.assertEqual(leitner.demote(box), 1)

    def test_interval_table(self):
        self.assertEqual(leitner.INTERVALS_DAYS, {1: 1, 2: 2, 3: 4, 4: 7, 5: 14})

    def test_invalid_box_rejected(self):
        with self.assertRaises(ValueError):
            leitner.interval_for_box(6)
        with self.assertRaises(ValueError):
            leitner.promote(0)

    def test_next_due_uses_interval_of_new_box(self):
        # Correct from box 1 -> box 2 -> +2 days.
        w = make_word(box=1)
        leitner.review_word(w, correct=True, today=TODAY)
        self.assertEqual(w.box, 2)
        self.assertEqual(w.next_due, TODAY + timedelta(days=2))

    def test_next_due_for_each_box(self):
        for box, days in leitner.INTERVALS_DAYS.items():
            self.assertEqual(leitner.compute_next_due(box, TODAY),
                             TODAY + timedelta(days=days))

    def test_wrong_answer_demotes_and_schedules_tomorrow(self):
        w = make_word(box=4, times_seen=3, times_correct=3)
        leitner.review_word(w, correct=False, today=TODAY)
        self.assertEqual(w.box, 1)
        self.assertEqual(w.next_due, TODAY + timedelta(days=1))

    def test_review_updates_counters_and_last_reviewed(self):
        w = make_word()
        leitner.review_word(w, correct=True, today=TODAY)
        leitner.review_word(w, correct=False, today=TODAY)
        self.assertEqual(w.times_seen, 2)
        self.assertEqual(w.times_correct, 1)
        self.assertEqual(w.last_reviewed, TODAY)

    def test_box_5_correct_stays_and_waits_14_days(self):
        w = make_word(box=5)
        leitner.review_word(w, correct=True, today=TODAY)
        self.assertEqual(w.box, 5)
        self.assertEqual(w.next_due, TODAY + timedelta(days=14))

    def test_due_selection_includes_overdue_and_today_excludes_future(self):
        overdue = make_word("overdue", next_due=TODAY - timedelta(days=3))
        due_today = make_word("today", next_due=TODAY)
        future = make_word("future", next_due=TODAY + timedelta(days=1))
        result = leitner.due_words([future, due_today, overdue], TODAY)
        self.assertEqual([w.word for w in result], ["overdue", "today"])

    def test_due_ordering_box_then_oldest_due(self):
        b2_old = make_word("b2old", box=2, next_due=TODAY - timedelta(days=5))
        b1_new = make_word("b1new", box=1, next_due=TODAY)
        b1_old = make_word("b1old", box=1, next_due=TODAY - timedelta(days=2))
        b3 = make_word("b3", box=3, next_due=TODAY - timedelta(days=9))
        result = leitner.due_words([b2_old, b3, b1_new, b1_old], TODAY)
        self.assertEqual([w.word for w in result], ["b1old", "b1new", "b2old", "b3"])

    def test_word_without_next_due_is_due(self):
        w = make_word(next_due=None)
        self.assertTrue(leitner.is_due(w, TODAY))


class AnswerCheckingTests(unittest.TestCase):
    def test_normalize_case_and_whitespace(self):
        self.assertEqual(normalize_answer("  Abundant   "), "abundant")
        self.assertEqual(normalize_answer("terdiri   dari"), "terdiri dari")

    def test_normalize_punctuation(self):
        self.assertEqual(normalize_answer("Melimpah!"), "melimpah")
        self.assertEqual(normalize_answer("'abundant'."), "abundant")

    def test_meaning_to_word_accepts_normalized_answer(self):
        w = make_word()
        self.assertTrue(check_answer(w, MODE_MEANING_TO_WORD, "  ABUNDANT "))
        self.assertFalse(check_answer(w, MODE_MEANING_TO_WORD, "scarce"))

    def test_typo_is_rejected_strict_checking(self):
        w = make_word()
        self.assertFalse(check_answer(w, MODE_MEANING_TO_WORD, "abundent"))

    def test_word_to_meaning_accepts_any_gloss(self):
        w = make_word(meaning="melimpah, berlimpah")
        self.assertTrue(check_answer(w, MODE_WORD_TO_MEANING, "berlimpah"))
        self.assertTrue(check_answer(w, MODE_WORD_TO_MEANING, "MELIMPAH"))

    def test_word_to_meaning_accepts_semicolon_gloss_and_full_meaning(self):
        w = make_word(meaning="tepat; sesuai")
        self.assertTrue(check_answer(w, MODE_WORD_TO_MEANING, "sesuai"))
        self.assertTrue(check_answer(w, MODE_WORD_TO_MEANING, "tepat sesuai"))

    def test_word_to_meaning_rejects_wrong_answer(self):
        w = make_word()
        self.assertFalse(check_answer(w, MODE_WORD_TO_MEANING, "langka"))

    def test_empty_answer_is_wrong(self):
        w = make_word()
        self.assertFalse(check_answer(w, MODE_MEANING_TO_WORD, "   "))

    def test_split_glosses(self):
        self.assertEqual(split_glosses("a, b; c/d"), ["a", "b", "c", "d"])


class FillBlankTests(unittest.TestCase):
    def test_masks_target_word(self):
        masked = mask_example("The region has abundant rainfall.", "abundant")
        self.assertEqual(masked, "The region has _____ rainfall.")

    def test_masks_case_insensitively(self):
        masked = mask_example("Abundant rain fell.", "abundant")
        self.assertEqual(masked, "_____ rain fell.")

    def test_masks_all_occurrences(self):
        masked = mask_example("Data and more data here.", "data")
        self.assertEqual(masked, "_____ and more _____ here.")

    def test_word_not_in_example_raises(self):
        with self.assertRaises(ValueError):
            mask_example("Nothing relevant here.", "abundant")

    def test_whole_word_only(self):
        # 'cat' inside 'category' must not be masked.
        with self.assertRaises(ValueError):
            mask_example("This category is broad.", "cat")


class BankTests(unittest.TestCase):
    def test_add_and_save_load_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bank.json"
            bank = Bank()
            bank.add(make_word(tags=["academic", "adjective"]), today=TODAY)
            save_bank(path, bank)
            loaded = load_bank(path)
            self.assertEqual(len(loaded), 1)
            w = loaded.get("ABUNDANT")
            self.assertEqual(w.meaning, "melimpah, berlimpah")
            self.assertEqual(w.tags, ["academic", "adjective"])
            self.assertEqual(w.box, 1)
            self.assertEqual(w.next_due, TODAY)

    def test_duplicate_word_rejected_case_insensitive(self):
        bank = Bank()
        bank.add(make_word(), today=TODAY)
        with self.assertRaises(BankError):
            bank.add(make_word(word="Abundant"), today=TODAY)

    def test_empty_word_or_meaning_rejected(self):
        with self.assertRaises(BankError):
            Word(word="", meaning="x")
        with self.assertRaises(BankError):
            Word(word="x", meaning=" ")

    def test_load_missing_bank_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                load_bank(Path(tmp) / "nope.json")

    def test_filter_by_box_tag_and_due(self):
        bank = Bank([
            make_word("a", box=1, tags=["verb"], next_due=TODAY),
            make_word("b", box=2, tags=["noun"], next_due=TODAY + timedelta(days=3)),
            make_word("c", box=2, tags=["verb"], next_due=TODAY - timedelta(days=1)),
        ])
        self.assertEqual([w.word for w in bank.filter(box=2)], ["b", "c"])
        self.assertEqual([w.word for w in bank.filter(tag="VERB")], ["a", "c"])
        self.assertEqual([w.word for w in bank.filter(due_only=True, today=TODAY)], ["a", "c"])

    def test_stats_aggregation(self):
        words = [
            make_word("a", box=1, times_seen=4, times_correct=1, next_due=TODAY),
            make_word("b", box=2, times_seen=2, times_correct=2,
                      next_due=TODAY + timedelta(days=2)),
            make_word("c", box=2, times_seen=0, times_correct=0, next_due=TODAY),
        ]
        stats = compute_stats(words, TODAY)
        self.assertEqual(stats["total_words"], 3)
        self.assertEqual(stats["box_distribution"], {1: 1, 2: 2, 3: 0, 4: 0, 5: 0})
        self.assertEqual(stats["total_seen"], 6)
        self.assertEqual(stats["total_correct"], 3)
        self.assertAlmostEqual(stats["overall_accuracy"], 0.5)
        self.assertEqual(stats["due_today"], 2)

    def test_stats_per_word_worst_first(self):
        words = [
            make_word("good", times_seen=4, times_correct=4),
            make_word("bad", times_seen=4, times_correct=1),
            make_word("new", times_seen=0, times_correct=0),
            make_word("mid", times_seen=2, times_correct=1),
        ]
        stats = compute_stats(words, TODAY)
        self.assertEqual([w.word for w in stats["per_word"]],
                         ["bad", "mid", "good", "new"])

    def test_accuracy_property(self):
        self.assertIsNone(make_word().accuracy)
        self.assertEqual(make_word(times_seen=4, times_correct=3).accuracy, 0.75)


class ImportExportTests(unittest.TestCase):
    def sample_words(self):
        return [
            make_word(tags=["academic", "adjective"], box=3, times_seen=5,
                      times_correct=4, last_reviewed=TODAY,
                      next_due=TODAY + timedelta(days=4)),
            make_word("method", "metode, cara", "This method works.",
                      tags=["noun"], box=1, next_due=TODAY),
        ]

    def test_json_round_trip_preserves_words(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "out.json"
            export_words(self.sample_words(), path)
            loaded = import_words(path)
            self.assertEqual([w.to_dict() for w in loaded],
                             [w.to_dict() for w in self.sample_words()])

    def test_csv_round_trip_preserves_words(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "out.csv"
            export_words(self.sample_words(), path)
            loaded = import_words(path)
            self.assertEqual([w.to_dict() for w in loaded],
                             [w.to_dict() for w in self.sample_words()])

    def test_import_plain_list_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "in.json"
            path.write_text(json.dumps([
                {"word": "factor", "meaning": "faktor",
                 "example": "Cost is a factor.", "tags": ["noun"]}
            ]), encoding="utf-8")
            loaded = import_words(path)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0].word, "factor")
            self.assertEqual(loaded[0].box, 1)

    def test_import_bad_json_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text("{not json", encoding="utf-8")
            with self.assertRaises(BankError):
                import_words(path)

    def test_import_csv_without_required_header_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.csv"
            path.write_text("foo,bar\n1,2\n", encoding="utf-8")
            with self.assertRaises(BankError):
                import_words(path)

    def test_import_missing_file_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                import_words(Path(tmp) / "missing.csv")


class QuizLogicTests(unittest.TestCase):
    def test_run_quiz_promotes_on_correct(self):
        w = make_word(next_due=TODAY)
        result = run_quiz([w], MODE_MEANING_TO_WORD, 5,
                          lambda q: "abundant", TODAY)
        self.assertEqual(result.correct, 1)
        self.assertEqual(w.box, 2)
        self.assertEqual(w.next_due, TODAY + timedelta(days=2))

    def test_run_quiz_demotes_on_wrong(self):
        w = make_word(box=3, next_due=TODAY)
        result = run_quiz([w], MODE_WORD_TO_MEANING, 5,
                          lambda q: "salah", TODAY)
        self.assertEqual(result.correct, 0)
        self.assertEqual(w.box, 1)

    def test_run_quiz_respects_count(self):
        words = [make_word(f"w{i}", next_due=TODAY) for i in range(5)]
        result = run_quiz(words, MODE_MEANING_TO_WORD, 2,
                          lambda q: q.word.word, TODAY)
        self.assertEqual(result.total, 2)

    def test_run_quiz_only_asks_due_words(self):
        due = make_word("due", next_due=TODAY)
        future = make_word("future", next_due=TODAY + timedelta(days=5))
        result = run_quiz([future, due], MODE_MEANING_TO_WORD, 10,
                          lambda q: q.word.word, TODAY)
        self.assertEqual([r.word.word for r in result.results], ["due"])
        self.assertEqual(future.times_seen, 0)

    def test_fill_blank_skips_words_without_target_in_example(self):
        ok = make_word("method", "metode", "This method works.", next_due=TODAY)
        bad = make_word("factor", "faktor", "No target here.", next_due=TODAY)
        selected = select_quiz_words([bad, ok], MODE_FILL_BLANK, 10, TODAY)
        self.assertEqual([w.word for w in selected], ["method"])

    def test_fill_blank_prompt_is_masked(self):
        w = make_word(next_due=TODAY)
        seen = {}

        def provider(question):
            seen["prompt"] = question.prompt
            return "abundant"

        run_quiz([w], MODE_FILL_BLANK, 1, provider, TODAY)
        self.assertIn("_____", seen["prompt"])
        self.assertNotIn("abundant rainfall", seen["prompt"])

    def test_provider_exhaustion_ends_quiz_early(self):
        words = [make_word(f"w{i}", next_due=TODAY) for i in range(3)]
        answers = iter(["w0"])

        def provider(question):
            return next(answers)

        result = run_quiz(words, MODE_MEANING_TO_WORD, 10, provider, TODAY)
        self.assertEqual(result.total, 1)


class StarterWordTests(unittest.TestCase):
    def test_starter_list_has_30_words(self):
        self.assertEqual(len(load_starter_words()), 30)

    def test_every_starter_example_contains_target_word(self):
        for w in load_starter_words():
            # Raises ValueError if the word is missing (fill-blank needs it).
            masked = mask_example(w.example, w.word)
            self.assertIn("_____", masked)

    def test_starter_words_are_unique_and_tagged(self):
        words = load_starter_words()
        self.assertEqual(len({w.word.lower() for w in words}), 30)
        for w in words:
            self.assertTrue(w.meaning)
            self.assertTrue(w.tags)


class CliTests(unittest.TestCase):
    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_init_seeds_starter_words(self):
        with tempfile.TemporaryDirectory() as tmp:
            bank = str(Path(tmp) / "bank.json")
            code, out, _ = self.run_cli(["--bank", bank, "--today", "2026-12-07", "init"])
            self.assertEqual(code, 0)
            self.assertIn("30 starter words", out)
            self.assertEqual(len(load_bank(bank)), 30)

    def test_init_refuses_to_overwrite_without_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            bank = str(Path(tmp) / "bank.json")
            self.run_cli(["--bank", bank, "init"])
            code, _, err = self.run_cli(["--bank", bank, "init"])
            self.assertNotEqual(code, 0)
            self.assertIn("already exists", err)
            code, _, _ = self.run_cli(["--bank", bank, "init", "--force"])
            self.assertEqual(code, 0)

    def test_add_then_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            bank = str(Path(tmp) / "bank.json")
            self.run_cli(["--bank", bank, "init"])
            code, _, _ = self.run_cli(
                ["--bank", bank, "add", "rapid", "cepat, pesat",
                 "The rapid growth surprised everyone.", "--tags", "adjective"])
            self.assertEqual(code, 0)
            code, out, _ = self.run_cli(["--bank", bank, "list", "--tag", "adjective"])
            self.assertEqual(code, 0)
            self.assertIn("rapid", out)

    def test_add_duplicate_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            bank = str(Path(tmp) / "bank.json")
            self.run_cli(["--bank", bank, "init"])
            code, _, err = self.run_cli(
                ["--bank", bank, "add", "Abundant", "melimpah", "Abundant rain."])
            self.assertNotEqual(code, 0)
            self.assertIn("duplicate", err)

    def test_missing_bank_fails_with_stderr(self):
        with tempfile.TemporaryDirectory() as tmp:
            bank = str(Path(tmp) / "missing.json")
            code, _, err = self.run_cli(["--bank", bank, "list"])
            self.assertNotEqual(code, 0)
            self.assertIn("not found", err)

    def test_stats_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            bank = str(Path(tmp) / "bank.json")
            self.run_cli(["--bank", bank, "--today", "2026-12-07", "init"])
            code, out, _ = self.run_cli(
                ["--bank", bank, "--today", "2026-12-07", "stats"])
            self.assertEqual(code, 0)
            self.assertIn("Total words: 30", out)
            self.assertIn("Due today: 30", out)
            self.assertIn("Box 1: 30", out)

    def test_quiz_with_answers_file_updates_boxes(self):
        with tempfile.TemporaryDirectory() as tmp:
            bank_path = Path(tmp) / "bank.json"
            answers = Path(tmp) / "answers.txt"
            self.run_cli(["--bank", str(bank_path), "--today", "2026-12-07", "init"])
            # Due order is alphabetical within box 1: abundant, accurate, ...
            answers.write_text("abundant\nwrong\n", encoding="utf-8")
            code, out, _ = self.run_cli(
                ["--bank", str(bank_path), "--today", "2026-12-07",
                 "quiz", "--mode", "meaning-to-word", "--count", "2",
                 "--answers", str(answers)])
            self.assertEqual(code, 0)
            self.assertIn("Score: 1/2", out)
            bank = load_bank(bank_path)
            self.assertEqual(bank.get("abundant").box, 2)
            self.assertEqual(bank.get("abundant").next_due, date(2026, 12, 9))
            self.assertEqual(bank.get("accurate").box, 1)
            self.assertEqual(bank.get("accurate").times_seen, 1)

    def test_export_import_cli_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            bank = str(Path(tmp) / "bank.json")
            csv_path = str(Path(tmp) / "words.csv")
            bank2 = str(Path(tmp) / "bank2.json")
            self.run_cli(["--bank", bank, "init"])
            code, _, _ = self.run_cli(["--bank", bank, "export", csv_path])
            self.assertEqual(code, 0)
            code, out, _ = self.run_cli(["--bank", bank2, "import", csv_path])
            self.assertEqual(code, 0)
            self.assertIn("Imported 30", out)
            self.assertEqual(len(load_bank(bank2)), 30)

    def test_import_bad_file_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            bank = str(Path(tmp) / "bank.json")
            bad = Path(tmp) / "bad.json"
            bad.write_text("nope", encoding="utf-8")
            code, _, err = self.run_cli(["--bank", bank, "import", str(bad)])
            self.assertNotEqual(code, 0)
            self.assertTrue(err.strip())


if __name__ == "__main__":
    unittest.main()
