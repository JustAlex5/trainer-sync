"""Internal domain model — thin wrapper over the EPRC JSON shape."""
from __future__ import annotations
import copy
from dataclasses import dataclass, field
from datetime import date
from enum import Enum


class WorkoutType(str, Enum):
    EASY    = "EASY RUN"
    LONG    = "LONG RUN"
    INTERVALS = "INTERVALS"
    ACCS    = "EASY INC ACCS"
    TEMPO   = "TEMPO"
    REST    = "REST"
    RACE    = "RACE"
    OTHER   = "OTHER"

    @classmethod
    def from_eprc(cls, raw: str, is_race: bool) -> "WorkoutType":
        if is_race:
            return cls.RACE
        mapping = {c.value: c for c in cls}
        return mapping.get((raw or "").strip().upper(), cls.OTHER)

    @property
    def needs_warmup(self) -> bool:
        """Workout types where a warmup makes sense."""
        return self in (self.INTERVALS, self.ACCS, self.TEMPO, self.OTHER, self.RACE)


@dataclass
class Lap:
    duration: str       # km as string ("1.6", "10") or time ("3:00")
    planned_pace: str   # "3:55", "10k easy", "FAST", "EASY"
    recovery: str = ""  # "1:40", "ACCS", "RECOVERY", ""


@dataclass
class Workout:
    day: date
    title: str            # "MON_20_04"
    type: WorkoutType
    raw_type: str         # original EPRC string
    planned_km: float
    warmup_km: float      # from the plan (may be overridden by user)
    cooldown_km: float
    laps: list[Lap]
    comment: str = ""
    is_race: bool = False
    _raw: dict = field(default_factory=dict, repr=False)  # original EPRC dict

    @property
    def is_rest(self) -> bool:
        return self.type == WorkoutType.REST or self.planned_km == 0.0

    def with_warmup(self, km: float) -> "Workout":
        """Return a copy with warmup_km overridden and _raw updated."""
        w = copy.copy(self)
        w.warmup_km = km
        w._raw = {**self._raw, "warmup": str(km)}
        return w


@dataclass
class WeekPlan:
    label: str          # "19-25/04"
    start: date
    end: date
    planned_km: float
    workouts: list[Workout]

    def workout_on(self, d: date) -> Workout | None:
        return next((w for w in self.workouts if w.day == d), None)
