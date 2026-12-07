"""Quiz logic: question building, answer checking, and quiz sessions.

Answer checking is *strict but normalized*: answers are compared
case-insensitively after collapsing whitespace and stripping
punctuation, but typos are NOT forgiven.  In ``word-to-meaning``
mode, an answer is accepted if it matches the full meaning or any
single gloss (meanings may list several glosses separated by commas,
semicolons, or slashes).

Quiz sessions are scriptable: :func:`run_quiz` takes an
``answer_provider`` callable that receives a :class:`Question` and
returns the user's answer string.  The CLI supplies a provider that
reads from stdin (or from an ``--answers`` file); tests supply a
plain function.
"""

from __future__ import annotations

import re
import string
from dataclasses import dataclass, field
from datetime import date
from typing import Callable, Iterable, List, Optional

from .leitner import due_words, review_word

MODE_MEANING_TO_WORD = "meaning-to-word"
MODE_WORD_TO_MEANING = "word-to-meaning"
MODE_FILL_BLANK = "fill-blank"

MODES = (MODE_MEANING_TO_WORD, MODE_WORD_TO_MEANING, MODE_FILL_BLANK)

BLANK = "_____"

_PUNCT_TO_SPACE = str.maketrans({c: " " for c in string.punctuation})


def normalize_answer(text: str) -> str:
    """Normalize an answer for comparison.

    Lowercases, replaces punctuation with spaces, and collapses
    runs of whitespace.  No typo tolerance is applied beyond this.
    """
    if text is None:
        return ""
    lowered = str(text).lower().translate(_PUNCT_TO_SPACE)
    return " ".join(lowered.split())


def split_glosses(meaning: str) -> List[str]:
    """Split a meaning into individual glosses on , ; or / separators."""
    parts = re.split(r"[,;/]", meaning or "")
    return [p.strip() for p in parts if p.strip()]


def check_answer(word, mode: str, user_answer: str) -> bool:
    """Return True if ``user_answer`` is correct for ``word`` in ``mode``."""
    given = normalize_answer(user_answer)
    if not given:
        return False
    if mode in (MODE_MEANING_TO_WORD, MODE_FILL_BLANK):
        return given == normalize_answer(word.word)
    if mode == MODE_WORD_TO_MEANING:
        if given == normalize_answer(word.meaning):
            return True
        return any(given == normalize_answer(g) for g in split_glosses(word.meaning))
    raise ValueError(f"unknown quiz mode: {mode!r}")


def mask_example(example: str, target_word: str) -> str:
    """Mask whole-word, case-insensitive occurrences of ``target_word``.

    Every occurrence is replaced with ``_____``.  Raises
    :class:`ValueError` if the target word does not appear in the
    example as a whole word (so ``cat`` inside ``category`` does not
    count); quiz selection skips such words in fill-blank mode.
    """
    pattern = re.compile(r"\b" + re.escape(target_word.strip()) + r"\b", re.IGNORECASE)
    if not pattern.search(example or ""):
        raise ValueError(f"word {target_word!r} not found in example: {example!r}")
    return pattern.sub(BLANK, example)


@dataclass
class Question:
    word: object  # vocab_forge.bank.Word
    mode: str
    prompt: str


@dataclass
class QuestionResult:
    word: object
    mode: str
    prompt: str
    user_answer: str
    correct: bool
    box_before: int
    box_after: int


@dataclass
class QuizResult:
    results: List[QuestionResult] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def correct(self) -> int:
        return sum(1 for r in self.results if r.correct)

    @property
    def accuracy(self) -> Optional[float]:
        if not self.results:
            return None
        return self.correct / len(self.results)


def build_question(word, mode: str) -> Question:
    """Build the question prompt for ``word`` in ``mode``.

    Raises :class:`ValueError` for an unknown mode, or (in
    fill-blank mode) when the word does not occur in its example.
    """
    if mode == MODE_MEANING_TO_WORD:
        prompt = f"What is the English word for: {word.meaning}?"
    elif mode == MODE_WORD_TO_MEANING:
        prompt = f"What does '{word.word}' mean?"
    elif mode == MODE_FILL_BLANK:
        prompt = f"Fill in the blank: {mask_example(word.example, word.word)}"
    else:
        raise ValueError(f"unknown quiz mode: {mode!r}")
    return Question(word=word, mode=mode, prompt=prompt)


def select_quiz_words(words: Iterable, mode: str, count: int, today: date) -> List:
    """Pick up to ``count`` due words for a quiz, in review order.

    Words come from :func:`vocab_forge.leitner.due_words` (box
    ascending, then oldest ``next_due``).  In fill-blank mode, words
    whose example does not contain the target word are skipped.
    """
    if mode not in MODES:
        raise ValueError(f"unknown quiz mode: {mode!r}")
    if count <= 0:
        return []
    selected = []
    for w in due_words(words, today):
        if mode == MODE_FILL_BLANK:
            try:
                mask_example(w.example, w.word)
            except ValueError:
                continue
        selected.append(w)
        if len(selected) >= count:
            break
    return selected


def run_quiz(words: Iterable, mode: str, count: int,
             answer_provider: Callable[[Question], str], today: date,
             on_result: Optional[Callable[[QuestionResult], None]] = None) -> QuizResult:
    """Run a quiz session over the due words in ``words``.

    Each selected word is reviewed exactly once: the answer is
    checked, the Leitner state is updated for ``today``, and a
    :class:`QuestionResult` is recorded.  If the provider raises
    ``StopIteration`` or ``EOFError`` (e.g. an exhausted answers
    file or Ctrl-D), the session ends early with the results so far.
    """
    selected = select_quiz_words(words, mode, count, today)
    result = QuizResult()
    for w in selected:
        question = build_question(w, mode)
        try:
            answer = answer_provider(question)
        except (StopIteration, EOFError):
            break
        if answer is None:
            answer = ""
        box_before = w.box
        correct = check_answer(w, mode, answer)
        review_word(w, correct, today)
        qr = QuestionResult(
            word=w,
            mode=mode,
            prompt=question.prompt,
            user_answer=answer,
            correct=correct,
            box_before=box_before,
            box_after=w.box,
        )
        result.results.append(qr)
        if on_result is not None:
            on_result(qr)
    return result
