"""Table occupancy and turnover (CV-FR-73, P1, ``EdgeSettings.table_tracking``).

A table zone (seating zone with ``is_table``) becomes *occupied* once at least one non-employee
has been present continuously for ``table_occupied_after_seconds``; the session starts when that
presence began. It becomes *vacant* after ``table_vacant_after_seconds`` without any
non-employee; the session ends when the last person left. Each closed session reports its
duration and the maximum number of people seen at the table.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID


@dataclass(slots=True)
class TableSessionRecord:
    zone_id: UUID
    zone_version: int
    camera_id: UUID
    occupied_at: float
    vacated_at: float
    max_people: int

    @property
    def duration(self) -> float:
        return max(0.0, self.vacated_at - self.occupied_at)


class TableTracker:
    __slots__ = ("absent_since", "camera_id", "max_people", "occupied", "presence_since", "session_start", "zone_id", "zone_version")

    def __init__(self, zone_id: UUID, zone_version: int, camera_id: UUID) -> None:
        self.zone_id = zone_id
        self.zone_version = zone_version
        self.camera_id = camera_id
        self.occupied = False
        self.presence_since: float | None = None
        self.absent_since: float | None = None
        self.session_start = 0.0
        self.max_people = 0

    def update(self, t: float, people: int, occupied_after: float, vacant_after: float) -> TableSessionRecord | None:
        if people > 0:
            self.absent_since = None
            if self.presence_since is None:
                self.presence_since = t
            if not self.occupied and t - self.presence_since >= occupied_after - 1e-9:
                self.occupied = True
                self.session_start = self.presence_since
                self.max_people = people
            elif self.occupied:
                self.max_people = max(self.max_people, people)
            return None
        if not self.occupied:
            self.presence_since = None
            return None
        if self.absent_since is None:
            self.absent_since = t
        if t - self.absent_since >= vacant_after - 1e-9:
            return self._close(self.absent_since)
        return None

    def _close(self, vacated_at: float) -> TableSessionRecord:
        rec = TableSessionRecord(
            self.zone_id, self.zone_version, self.camera_id, self.session_start, max(vacated_at, self.session_start), max(1, self.max_people)
        )
        self.occupied = False
        self.presence_since = None
        self.absent_since = None
        self.max_people = 0
        return rec

    def close(self, t: float) -> TableSessionRecord | None:
        """Force-close an open session (shutdown / table removed)."""
        if not self.occupied:
            return None
        return self._close(self.absent_since if self.absent_since is not None else t)
