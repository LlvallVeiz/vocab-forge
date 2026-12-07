# vocab-forge

A vocabulary-builder CLI with Leitner-box spaced repetition. Build a
personal word bank (English words with Indonesian meanings), then quiz
yourself on the words that are due — correct answers push a word to a
higher box so it is reviewed less often, wrong answers send it back to
box 1 for daily practice.

Pure Python 3.12, standard library only — no dependencies to install.

## How the Leitner system works

Words live in five boxes. Every review moves a word:

- **Correct answer** → promote one box up (box 5 stays at box 5).
- **Wrong answer** → demote straight back to box 1.

Each box has its own review interval (the classic Leitner schedule).
After a review, the next due date is the review date plus the interval
of the **new** box:

| Box | Review interval |
|-----|-----------------|
| 1   | every 1 day (daily) |
| 2   | every 2 days |
| 3   | every 4 days |
| 4   | every 7 days |
| 5   | every 14 days |

A word is *due* when its `next_due` date is today or in the past.
Quizzes ask due words first, ordered by box ascending (box 1 first),
then by oldest `next_due`, so the words you struggle with most come
up first and most often.

## Quiz modes

| Mode | Prompt | You type |
|------|--------|----------|
| `meaning-to-word` | the Indonesian meaning | the English word |
| `word-to-meaning` | the English word | its meaning (any one gloss is accepted) |
| `fill-blank` | the example sentence with the word masked as `_____` | the missing word |

Answer checking is **strict but normalized**: comparison is
case-insensitive, extra whitespace is collapsed, and punctuation is
ignored — but typos are not forgiven. In `word-to-meaning` mode, a
meaning may list several glosses separated by commas, semicolons, or
slashes (`melimpah, berlimpah`); matching any single gloss (or the
full meaning) counts as correct. In `fill-blank` mode the target word
is masked with a case-insensitive whole-word match; words whose
example sentence does not contain the target word are skipped in that
mode.

Quizzes are interactive by default (answers read from stdin), or
non-interactive with `--answers FILE` (one answer per line), which is
handy for scripted smoke tests.

## Quick start

```bash
# Create a bank seeded with 30 academic starter words
python3 -m vocab_forge init

# Add your own word
python3 -m vocab_forge add rapid "cepat, pesat" "The rapid growth surprised everyone." --tags adjective

# See what's due and quiz yourself
python3 -m vocab_forge list --due
python3 -m vocab_forge quiz --mode fill-blank --count 10

# Check progress
python3 -m vocab_forge stats
```

The bank defaults to `vocab.json` in the current directory; use
`--bank PATH` (before or after the command) to keep several banks.
`--today YYYY-MM-DD` overrides the current date, mainly for testing.

## Commands

| Command | Description |
|---------|-------------|
| `init [--force]` | Create a bank seeded with the bundled starter list (30 English academic words with Indonesian meanings). Refuses to overwrite an existing bank unless `--force` is given. |
| `add WORD MEANING EXAMPLE [--tags a,b]` | Add a word. Duplicate words (case-insensitive) are rejected. |
| `list [--box N] [--tag T] [--due]` | List words, optionally filtered by box, tag, or due-today. |
| `quiz [--mode MODE] [--count N] [--answers FILE]` | Quiz due words. Updates boxes and due dates, then saves the bank. |
| `stats` | Total words, box distribution, overall accuracy, due-today count, and a per-word accuracy table sorted worst-first. |
| `import FILE [--format csv\|json] [--replace]` | Import words (format auto-detected from the extension). Merges into the bank, skipping duplicates, or replaces it with `--replace`. Creates the bank if it does not exist yet. |
| `export FILE [--format csv\|json]` | Export all words to CSV or JSON. |

Exit codes: `0` on success, non-zero with a clear message on stderr
for errors such as a duplicate word, a missing bank, or a malformed
import file.

## Data format

The bank is a JSON file holding a list of words. Each word carries its
Leitner state:

```json
{
  "words": [
    {
      "word": "abundant",
      "meaning": "melimpah, berlimpah",
      "example": "The region has abundant rainfall throughout the year.",
      "tags": ["academic", "adjective"],
      "box": 1,
      "times_seen": 0,
      "times_correct": 0,
      "last_reviewed": null,
      "next_due": "2026-12-07"
    }
  ]
}
```

CSV export uses the same fields as columns; `tags` are joined with
`;`. CSV import requires at least `word` and `meaning` columns — the
remaining columns are optional and default to a fresh box-1 word.
JSON import accepts either the bank format above or a plain list of
word objects.

The bundled starter list lives in `vocab_forge/starter_words.json`
and is loaded by `init`. Every starter example sentence contains its
target word, so all 30 words work in fill-blank mode.

## Project layout

```
vocab_forge/
  __init__.py        package version
  __main__.py        `python3 -m vocab_forge` entry point
  leitner.py         5-box scheduling: promotion, demotion, intervals, due selection
  bank.py            Word record, JSON bank storage, CSV/JSON import-export, stats
  quiz.py            question building, answer checking, quiz sessions
  cli.py             argparse commands (init/add/list/quiz/stats/import/export)
  starter_words.json bundled starter word list
tests/
  test_vocab_forge.py
```

All date-dependent logic takes an explicit `today` parameter (the CLI
resolves it once, from `--today` or the real date), so the scheduling
rules are fully deterministic under test.

## Running the tests

```bash
python3 -m unittest discover -s tests -v
```

The suite (stdlib `unittest`, no pytest needed) covers Leitner
promotion/demotion and due-date computation with injected dates, due
selection ordering, answer normalization and gloss matching,
fill-blank masking, bank add/list and duplicate rejection, CSV/JSON
round-trips, starter-list seeding, statistics aggregation, and CLI
smoke tests including a scripted quiz via `--answers`.
