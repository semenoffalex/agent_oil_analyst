"""Closed Route lists (ADR 0005).

Two closed EN+RU keyword/regex lists: Forecast verbs and Time-sensitive
markers. Matching is case-insensitive word-boundary matching. A miss is a
miss — the Analyst does not infer intent. The classify node must not decide
these (ADR 0014); they stay deterministic and unit-testable without a model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from analyst.config import RouteLists


def _compile(phrase: str) -> re.Pattern[str]:
    """Compile a list entry to a case-insensitive, word-boundary regex.

    Single words get \\b boundaries; multi-word phrases get boundaries around
    the whole phrase. Russian letters are handled by re.UNICODE (default).
    """
    escaped = re.escape(phrase)
    return re.compile(rf"(?<!\w){escaped}(?!\w)", re.IGNORECASE)


@dataclass(frozen=True)
class RouteMatcher:
    """Deterministic matcher over the closed Route lists."""

    _forecast: tuple[re.Pattern[str], ...]
    _time_sensitive: tuple[re.Pattern[str], ...]

    @classmethod
    def load(cls, path: Path) -> "RouteMatcher":
        lists = RouteLists.load(path)

        def _all_patterns(table: dict[str, list[str]]) -> tuple[re.Pattern[str], ...]:
            out: list[re.Pattern[str]] = []
            for phrases in table.values():
                out.extend(_compile(p) for p in phrases)
            return tuple(out)

        return cls(
            _forecast=_all_patterns(lists.forecast_verbs),
            _time_sensitive=_all_patterns(lists.time_sensitive),
        )

    def is_forecast_request(self, question: str) -> bool:
        """True iff an explicit Forecast verb (EN or RU) is present (ADR 0004)."""
        return any(p.search(question) for p in self._forecast)

    def is_time_sensitive(self, question: str) -> bool:
        """True iff a Time-sensitive marker (EN or RU) is present (ADR 0003)."""
        return any(p.search(question) for p in self._time_sensitive)
