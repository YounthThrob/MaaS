"""Injectable UTC clock abstraction for deterministic testing."""

from datetime import datetime, timezone
from typing import Protocol


class Clock(Protocol):
    """Clock interface returning timezone-aware UTC datetimes."""

    def now(self) -> datetime:
        """Return the current UTC datetime."""
        ...


class SystemClock:
    """Default production clock backed by system UTC time."""

    def now(self) -> datetime:
        """Return current timezone-aware UTC datetime."""
        return datetime.now(timezone.utc)
