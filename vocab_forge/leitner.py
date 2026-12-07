"""Leitner-box spaced-repetition scheduling.

The classic Leitner system uses five boxes.  A card answered correctly
moves one box up (capped at box 5); a card answered incorrectly returns
to box 1.  Each box has its own review interval, so cards in higher
boxes are reviewed less often:

    Box 1 -> every  1 day   (daily)
    Box 2 -> every  2 days
    Box 3 -> every  4 days
    Box 4 -> every  7 days
    Box 5 -> every 14 days

After a review, ``next_due`` is the review date plus the interval of
the *new* box.  All date-dependent functions take an explicit
``today`` argument so tests can inject a fixed date; nothing in this
module calls ``date.today()``.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Iterable, List, Optional

MIN_BOX = 1
MAX_BOX = 5

#: Review interval in days for each Leitner box.
INTERVALS_DAYS = {
    1: 1,
    2: 2,
    3: 4,
    4: 7,
    5: 14,
}


def _validate_box(box: int) -> int:
    if not isinstance(box, int) or isinstance(box, bool):
        raise ValueError(f"box must be an integer, got {box!r}")
    if box < MIN_BOX or box > MAX_BOX:
        raise ValueError(f"box must be between {MIN_BOX} and {MAX_BOX}, got {box}")
    return box


def interval_for_box(box: int) -> int:
    """Return the review interval (in days) for ``box``."""
    return INTERVALS_DAYS[_validate_box(box)]


def promote(box: int) -> int:
    """Return the box after a correct answer (``box + 1``, capped at 5)."""
    return min(MAX_BOX, _validate_box(box) + 1)


def demote(box: int) -> int:
    """Return the box after a wrong answer (always box 1)."""
    _validate_box(box)
    return MIN_BOX


def next_box(box: int, correct: bool) -> int:
    """Return the box a card moves to after an answer."""
    return promote(box) if correct else demote(box)


def compute_next_due(box: int, review_date: date) -> date:
    """Return ``review_date`` plus the interval of ``box``."""
    return review_date + timedelta(days=interval_for_box(box))


def review_word(word, correct: bool, today: date):
    """Apply one review to ``word`` in place and return it.

    ``word`` is any object with ``box``, ``times_seen``,
    ``times_correct``, ``last_reviewed`` and ``next_due`` attributes
    (see :class:`vocab_forge.bank.Word`).  A correct answer promotes
    the word one box up; a wrong answer demotes it to box 1.
    ``next_due`` is computed from the interval of the new box.
    """
    word.box = next_box(word.box, correct)
    word.times_seen += 1
    if correct:
        word.times_correct += 1
    word.last_reviewed = today
    word.next_due = compute_next_due(word.box, today)
    return word


def is_due(word, today: date) -> bool:
    """Return True if ``word`` is due on or before ``today``.

    A word with no ``next_due`` (never scheduled) is treated as due
    immediately.
    """
    if word.next_due is None:
        return True
    return word.next_due <= today


def due_words(words: Iterable, today: date) -> List:
    """Return the due words ordered for review.

    Only words with ``next_due <= today`` (or no ``next_due``) are
    included.  Ordering is by box ascending (box 1 first), then by
    oldest ``next_due``, then alphabetically for stability.
    """
    due = [w for w in words if is_due(w, today)]
    due.sort(
        key=lambda w: (
            w.box,
            w.next_due if w.next_due is not None else date.min,
            w.word.lower(),
        )
    )
    return due


def parse_iso_date(value: Optional[str]) -> Optional[date]:
    """Parse an ISO ``YYYY-MM-DD`` string, returning None for empty input."""
    if value is None or value == "":
        return None
    return date.fromisoformat(value)
