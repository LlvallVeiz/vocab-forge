"""Word bank storage: the :class:`Word` record, JSON persistence,
CSV/JSON import and export, and statistics aggregation.

Bank file format (JSON)::

    {
      "words": [
        {
          "word": "abundant",
          "meaning": "melimpah, berlimpah",
          "example": "The region has abundant rainfall.",
          "tags": ["academic", "adjective"],
          "box": 1,
          "times_seen": 0,
          "times_correct": 0,
          "last_reviewed": null,
          "next_due": "2026-12-07"
        }
      ]
    }

Dates are ISO ``YYYY-MM-DD`` strings in the file and
:class:`datetime.date` objects in memory.
"""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Iterable, List, Optional, Union

from .leitner import MAX_BOX, MIN_BOX, is_due, parse_iso_date

PathLike = Union[str, Path]

CSV_FIELDS = [
    "word",
    "meaning",
    "example",
    "tags",
    "box",
    "times_seen",
    "times_correct",
    "last_reviewed",
    "next_due",
]


class BankError(ValueError):
    """Raised for bank-level problems (duplicates, bad files, ...)."""


@dataclass
class Word:
    """One vocabulary entry plus its Leitner state."""

    word: str
    meaning: str
    example: str = ""
    tags: List[str] = field(default_factory=list)
    box: int = 1
    times_seen: int = 0
    times_correct: int = 0
    last_reviewed: Optional[date] = None
    next_due: Optional[date] = None

    def __post_init__(self) -> None:
        self.word = (self.word or "").strip()
        self.meaning = (self.meaning or "").strip()
        self.example = (self.example or "").strip()
        if not self.word:
            raise BankError("word must not be empty")
        if not self.meaning:
            raise BankError(f"meaning for {self.word!r} must not be empty")
        if isinstance(self.tags, str):
            self.tags = _split_tags(self.tags)
        self.tags = [str(t).strip() for t in self.tags if str(t).strip()]
        self.box = int(self.box)
        if self.box < MIN_BOX or self.box > MAX_BOX:
            raise BankError(f"box must be between {MIN_BOX} and {MAX_BOX}, got {self.box}")
        self.times_seen = int(self.times_seen)
        self.times_correct = int(self.times_correct)
        if self.times_seen < 0 or self.times_correct < 0:
            raise BankError("times_seen/times_correct must not be negative")
        if self.times_correct > self.times_seen:
            raise BankError("times_correct cannot exceed times_seen")
        if isinstance(self.last_reviewed, str):
            self.last_reviewed = parse_iso_date(self.last_reviewed)
        if isinstance(self.next_due, str):
            self.next_due = parse_iso_date(self.next_due)

    @property
    def accuracy(self) -> Optional[float]:
        """Fraction correct (0.0-1.0), or None if never reviewed."""
        if self.times_seen == 0:
            return None
        return self.times_correct / self.times_seen

    def to_dict(self) -> dict:
        return {
            "word": self.word,
            "meaning": self.meaning,
            "example": self.example,
            "tags": list(self.tags),
            "box": self.box,
            "times_seen": self.times_seen,
            "times_correct": self.times_correct,
            "last_reviewed": self.last_reviewed.isoformat() if self.last_reviewed else None,
            "next_due": self.next_due.isoformat() if self.next_due else None,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Word":
        if not isinstance(data, dict):
            raise BankError(f"word entry must be an object, got {type(data).__name__}")
        try:
            return cls(
                word=data.get("word", ""),
                meaning=data.get("meaning", ""),
                example=data.get("example", "") or "",
                tags=data.get("tags", []) or [],
                box=data.get("box", 1),
                times_seen=data.get("times_seen", 0),
                times_correct=data.get("times_correct", 0),
                last_reviewed=data.get("last_reviewed"),
                next_due=data.get("next_due"),
            )
        except BankError:
            raise
        except (TypeError, ValueError) as exc:
            raise BankError(f"invalid word entry {data!r}: {exc}") from exc


def _split_tags(raw: str) -> List[str]:
    parts = []
    for chunk in str(raw).replace("|", ";").split(";"):
        chunk = chunk.strip()
        if chunk:
            parts.append(chunk)
    return parts


class Bank:
    """An in-memory collection of :class:`Word` entries."""

    def __init__(self, words: Optional[Iterable[Word]] = None) -> None:
        self.words: List[Word] = list(words) if words else []
        seen = set()
        for w in self.words:
            key = w.word.lower()
            if key in seen:
                raise BankError(f"duplicate word in bank: {w.word!r}")
            seen.add(key)

    def __len__(self) -> int:
        return len(self.words)

    def __iter__(self):
        return iter(self.words)

    def get(self, word: str) -> Optional[Word]:
        key = word.strip().lower()
        for w in self.words:
            if w.word.lower() == key:
                return w
        return None

    def add(self, word: Word, today: Optional[date] = None) -> Word:
        """Add ``word``; raises :class:`BankError` on a duplicate.

        Duplicate detection is case-insensitive.  A new word with no
        ``next_due`` is scheduled as due on ``today`` (the CLI passes
        its resolved date; ``date.today()`` is only a last-resort
        default for direct library use).
        """
        if self.get(word.word) is not None:
            raise BankError(f"duplicate word: {word.word!r} already exists in the bank")
        if word.next_due is None:
            word.next_due = today if today is not None else date.today()
        self.words.append(word)
        return word

    def add_many(self, words: Iterable[Word], today: Optional[date] = None,
                 skip_duplicates: bool = False) -> int:
        """Add several words; returns how many were added."""
        added = 0
        for w in words:
            try:
                self.add(w, today=today)
                added += 1
            except BankError:
                if not skip_duplicates:
                    raise
        return added

    def filter(self, box: Optional[int] = None, tag: Optional[str] = None,
               due_only: bool = False, today: Optional[date] = None) -> List[Word]:
        result = list(self.words)
        if box is not None:
            result = [w for w in result if w.box == box]
        if tag is not None:
            wanted = tag.strip().lower()
            result = [w for w in result if wanted in {t.lower() for t in w.tags}]
        if due_only:
            ref = today if today is not None else date.today()
            result = [w for w in result if is_due(w, ref)]
        return result

    def to_dict(self) -> dict:
        return {"words": [w.to_dict() for w in self.words]}

    @classmethod
    def from_dict(cls, data) -> "Bank":
        if isinstance(data, list):
            entries = data
        elif isinstance(data, dict) and isinstance(data.get("words"), list):
            entries = data["words"]
        else:
            raise BankError("bank JSON must be a list of words or an object with a 'words' list")
        return cls([Word.from_dict(e) for e in entries])


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

def load_bank(path: PathLike) -> Bank:
    """Load a bank from ``path``; raises FileNotFoundError if missing."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"bank file not found: {p} (run 'init' first)")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BankError(f"bank file {p} is not valid JSON: {exc}") from exc
    return Bank.from_dict(data)


def save_bank(path: PathLike, bank: Bank) -> None:
    p = Path(path)
    if p.parent and str(p.parent) not in ("", "."):
        p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(bank.to_dict(), indent=2, ensure_ascii=False) + "\n",
                 encoding="utf-8")


def load_starter_words() -> List[Word]:
    """Load the bundled starter word list shipped with the package."""
    starter = Path(__file__).with_name("starter_words.json")
    data = json.loads(starter.read_text(encoding="utf-8"))
    entries = data["words"] if isinstance(data, dict) else data
    return [Word.from_dict(e) for e in entries]


# ---------------------------------------------------------------------------
# Import / export
# ---------------------------------------------------------------------------

def words_to_json(words: Iterable[Word]) -> str:
    return json.dumps({"words": [w.to_dict() for w in words]},
                      indent=2, ensure_ascii=False) + "\n"


def words_from_json_text(text: str) -> List[Word]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise BankError(f"import file is not valid JSON: {exc}") from exc
    return list(Bank.from_dict(data).words)


def words_to_csv(words: Iterable[Word]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_FIELDS)
    writer.writeheader()
    for w in words:
        d = w.to_dict()
        d["tags"] = ";".join(w.tags)
        d["last_reviewed"] = d["last_reviewed"] or ""
        d["next_due"] = d["next_due"] or ""
        writer.writerow(d)
    return buf.getvalue()


def words_from_csv_text(text: str) -> List[Word]:
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None or "word" not in reader.fieldnames or "meaning" not in reader.fieldnames:
        raise BankError("CSV import must have a header with at least 'word' and 'meaning' columns")
    words: List[Word] = []
    for lineno, row in enumerate(reader, start=2):
        if row is None or not (row.get("word") or "").strip():
            continue  # skip blank lines
        try:
            words.append(Word(
                word=row.get("word", ""),
                meaning=row.get("meaning", ""),
                example=row.get("example", "") or "",
                tags=_split_tags(row.get("tags", "") or ""),
                box=int(row["box"]) if (row.get("box") or "").strip() else 1,
                times_seen=int(row["times_seen"]) if (row.get("times_seen") or "").strip() else 0,
                times_correct=int(row["times_correct"]) if (row.get("times_correct") or "").strip() else 0,
                last_reviewed=(row.get("last_reviewed") or "").strip() or None,
                next_due=(row.get("next_due") or "").strip() or None,
            ))
        except (BankError, ValueError) as exc:
            raise BankError(f"invalid CSV row {lineno}: {exc}") from exc
    return words


def detect_format(path: PathLike, fmt: str = "auto") -> str:
    fmt = (fmt or "auto").lower()
    if fmt in ("csv", "json"):
        return fmt
    suffix = Path(path).suffix.lower()
    if suffix == ".csv":
        return "csv"
    if suffix == ".json":
        return "json"
    raise BankError(f"cannot determine format of {path!s}; use --format csv or --format json")


def import_words(path: PathLike, fmt: str = "auto") -> List[Word]:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"import file not found: {p}")
    text = p.read_text(encoding="utf-8")
    kind = detect_format(p, fmt)
    return words_from_csv_text(text) if kind == "csv" else words_from_json_text(text)


def export_words(words: Iterable[Word], path: PathLike, fmt: str = "auto") -> None:
    p = Path(path)
    kind = detect_format(p, fmt)
    text = words_to_csv(words) if kind == "csv" else words_to_json(words)
    if p.parent and str(p.parent) not in ("", "."):
        p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------

def compute_stats(words: Iterable[Word], today: date) -> dict:
    """Aggregate statistics for ``words`` as of ``today``.

    ``per_word`` is sorted worst-first: reviewed words by accuracy
    ascending (ties broken by more attempts first, then A-Z), then
    never-reviewed words alphabetically.
    """
    word_list = list(words)
    distribution = {box: 0 for box in range(MIN_BOX, MAX_BOX + 1)}
    total_seen = 0
    total_correct = 0
    due_today = 0
    for w in word_list:
        distribution[w.box] += 1
        total_seen += w.times_seen
        total_correct += w.times_correct
        if is_due(w, today):
            due_today += 1
    overall_accuracy = (total_correct / total_seen) if total_seen else None

    reviewed = [w for w in word_list if w.times_seen > 0]
    unreviewed = [w for w in word_list if w.times_seen == 0]
    reviewed.sort(key=lambda w: (w.accuracy, -w.times_seen, w.word.lower()))
    unreviewed.sort(key=lambda w: w.word.lower())

    return {
        "total_words": len(word_list),
        "box_distribution": distribution,
        "total_seen": total_seen,
        "total_correct": total_correct,
        "overall_accuracy": overall_accuracy,
        "due_today": due_today,
        "per_word": reviewed + unreviewed,
    }
