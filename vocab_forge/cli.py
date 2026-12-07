"""Command-line interface for vocab-forge.

Usage: ``python3 -m vocab_forge [--bank PATH] <command> ...``

Exit codes: 0 on success; 1 on a handled error (missing bank,
duplicate word, bad import file, ...) with the reason on stderr;
2 for argument-parsing errors (argparse default).
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path
from typing import List, Optional

from . import __version__
from .bank import (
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
from .quiz import MODES, run_quiz

DEFAULT_BANK = "vocab.json"


def _add_common(parser: argparse.ArgumentParser) -> None:
    """Add --bank/--today to a subparser so they work after the command too."""
    parser.add_argument("--bank", dest="bank_sub", default=None,
                        help="path to the bank JSON file")
    parser.add_argument("--today", dest="today_sub", default=None,
                        help="override today's date (YYYY-MM-DD), mainly for testing")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vocab-forge",
        description="Vocabulary builder with Leitner-box spaced repetition.",
    )
    parser.add_argument("--version", action="version", version=f"vocab-forge {__version__}")
    parser.add_argument("--bank", default=DEFAULT_BANK,
                        help=f"path to the bank JSON file (default: {DEFAULT_BANK})")
    parser.add_argument("--today", default=None,
                        help="override today's date (YYYY-MM-DD), mainly for testing")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="create a bank seeded with the starter word list")
    p_init.add_argument("--force", action="store_true",
                        help="overwrite the bank file if it already exists")
    _add_common(p_init)

    p_add = sub.add_parser("add", help="add a word to the bank")
    p_add.add_argument("word")
    p_add.add_argument("meaning")
    p_add.add_argument("example")
    p_add.add_argument("--tags", default="",
                       help="comma-separated tags, e.g. --tags academic,verb")
    _add_common(p_add)

    p_list = sub.add_parser("list", help="list words in the bank")
    p_list.add_argument("--box", type=int, default=None, help="only show words in this box (1-5)")
    p_list.add_argument("--tag", default=None, help="only show words with this tag")
    p_list.add_argument("--due", action="store_true", help="only show words due today")
    _add_common(p_list)

    p_quiz = sub.add_parser("quiz", help="quiz the words due today")
    p_quiz.add_argument("--mode", choices=MODES, default="meaning-to-word",
                        help="quiz mode (default: meaning-to-word)")
    p_quiz.add_argument("--count", type=int, default=10,
                        help="maximum number of questions (default: 10)")
    p_quiz.add_argument("--answers", default=None,
                        help="file with one answer per line (non-interactive mode)")
    _add_common(p_quiz)

    p_stats = sub.add_parser("stats", help="show bank statistics")
    _add_common(p_stats)

    p_import = sub.add_parser("import", help="import words from a CSV or JSON file")
    p_import.add_argument("file")
    p_import.add_argument("--format", choices=("auto", "csv", "json"), default="auto")
    p_import.add_argument("--replace", action="store_true",
                          help="replace the whole bank instead of merging")
    _add_common(p_import)

    p_export = sub.add_parser("export", help="export words to a CSV or JSON file")
    p_export.add_argument("file")
    p_export.add_argument("--format", choices=("auto", "csv", "json"), default="auto")
    _add_common(p_export)

    return parser


def _bank_path(args) -> str:
    return getattr(args, "bank_sub", None) or args.bank


def _today(args) -> date:
    raw = getattr(args, "today_sub", None) or args.today
    if raw:
        return date.fromisoformat(raw)
    return date.today()


def _parse_tags(raw: str) -> List[str]:
    return [t.strip() for t in (raw or "").split(",") if t.strip()]


# ---------------------------------------------------------------------------
# Command handlers
# ---------------------------------------------------------------------------

def cmd_init(args) -> int:
    path = _bank_path(args)
    if Path(path).exists() and not args.force:
        print(f"Error: bank file already exists: {path} (use --force to overwrite)",
              file=sys.stderr)
        return 1
    today = _today(args)
    bank = Bank()
    bank.add_many(load_starter_words(), today=today)
    save_bank(path, bank)
    print(f"Created bank {path} with {len(bank)} starter words.")
    return 0


def cmd_add(args) -> int:
    path = _bank_path(args)
    bank = load_bank(path)
    word = Word(word=args.word, meaning=args.meaning, example=args.example,
                tags=_parse_tags(args.tags))
    bank.add(word, today=_today(args))
    save_bank(path, bank)
    print(f"Added '{word.word}' (box 1, due {word.next_due.isoformat()}).")
    return 0


def cmd_list(args) -> int:
    bank = load_bank(_bank_path(args))
    if args.box is not None and not (1 <= args.box <= 5):
        print("Error: --box must be between 1 and 5", file=sys.stderr)
        return 1
    words = bank.filter(box=args.box, tag=args.tag, due_only=args.due, today=_today(args))
    if not words:
        print("No words found.")
        return 0
    for w in words:
        tags = f" [{', '.join(w.tags)}]" if w.tags else ""
        due = w.next_due.isoformat() if w.next_due else "-"
        print(f"{w.word} (box {w.box}, due {due}) - {w.meaning}{tags}")
        if w.example:
            print(f"    {w.example}")
    print(f"{len(words)} word(s).")
    return 0


def cmd_quiz(args) -> int:
    path = _bank_path(args)
    bank = load_bank(path)
    today = _today(args)
    if args.count <= 0:
        print("Error: --count must be a positive integer", file=sys.stderr)
        return 1

    if args.answers:
        answers_path = Path(args.answers)
        if not answers_path.exists():
            print(f"Error: answers file not found: {answers_path}", file=sys.stderr)
            return 1
        lines = answers_path.read_text(encoding="utf-8").splitlines()
        iterator = iter(lines)

        def provider(question):
            print(question.prompt)
            answer = next(iterator)  # StopIteration ends the quiz early
            print(f"> {answer}")
            return answer
    else:
        def provider(question):
            return input(question.prompt + " ")

    def feedback(result) -> None:
        if result.correct:
            print(f"Correct! '{result.word.word}' moves to box {result.box_after}.")
        else:
            if result.mode == "word-to-meaning":
                expected = result.word.meaning
            else:
                expected = result.word.word
            print(f"Wrong. The answer is '{expected}'. "
                  f"'{result.word.word}' returns to box 1.")

    result = run_quiz(bank.words, args.mode, args.count, provider, today,
                      on_result=feedback)
    if result.total == 0:
        print("No words are due for review today.")
        return 0
    save_bank(path, bank)
    pct = round(100 * result.accuracy) if result.accuracy is not None else 0
    print(f"Score: {result.correct}/{result.total} ({pct}%)")
    return 0


def cmd_stats(args) -> int:
    bank = load_bank(_bank_path(args))
    stats = compute_stats(bank.words, _today(args))
    print(f"Total words: {stats['total_words']}")
    print(f"Due today: {stats['due_today']}")
    print("Box distribution:")
    for box in range(1, 6):
        print(f"  Box {box}: {stats['box_distribution'][box]}")
    if stats["overall_accuracy"] is None:
        print("Overall accuracy: no reviews yet")
    else:
        print(f"Overall accuracy: {stats['total_correct']}/{stats['total_seen']} "
              f"({stats['overall_accuracy']:.0%})")
    print("Per-word accuracy (worst first):")
    print(f"  {'word':<20} {'box':<5} {'seen':<6} {'correct':<8} accuracy")
    for w in stats["per_word"]:
        acc = f"{w.accuracy:.0%}" if w.accuracy is not None else "-"
        print(f"  {w.word:<20} {w.box:<5} {w.times_seen:<6} {w.times_correct:<8} {acc}")
    return 0


def cmd_import(args) -> int:
    path = _bank_path(args)
    words = import_words(args.file, args.format)
    if args.replace or not Path(path).exists():
        bank = Bank()
    else:
        bank = load_bank(path)
    added = bank.add_many(words, today=_today(args), skip_duplicates=True)
    skipped = len(words) - added
    save_bank(path, bank)
    msg = f"Imported {added} word(s) into {path}."
    if skipped:
        msg += f" Skipped {skipped} duplicate(s)."
    print(msg)
    return 0


def cmd_export(args) -> int:
    bank = load_bank(_bank_path(args))
    export_words(bank.words, args.file, args.format)
    print(f"Exported {len(bank)} word(s) to {args.file}.")
    return 0


_HANDLERS = {
    "init": cmd_init,
    "add": cmd_add,
    "list": cmd_list,
    "quiz": cmd_quiz,
    "stats": cmd_stats,
    "import": cmd_import,
    "export": cmd_export,
}


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handler = _HANDLERS[args.command]
    try:
        return handler(args)
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except (BankError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except EOFError:
        print("\nQuiz interrupted.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
