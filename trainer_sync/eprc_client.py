"""
EPRC Running API client.

Confirmed endpoints (reverse-engineered from HAR captures):

  POST /oauth/token
       ?grant_type=password&scope=datacenter&username=X&password=Y
       Content-Type: application/x-www-form-urlencoded
       → { "access_token": "...", "expires_in": N, "refresh_token": "..." }

  GET  /currentWeeklyPlan?user=%22alexk%22        ← literal JSON quotes in param
       Authorization: Bearer <token>
       → list of 3 week objects (current + 2 previous), most-recent first

  POST /updateWorkoutResults?user=%22alexk%22
       Authorization: Bearer <token>
       body: workout dict with modified warmup/cooldown/etc.
       → (empty 200 body — just a save, no Garmin push)

  POST /generateJsonWorkout?user=%22alexk%22
       Authorization: Bearer <token>
       body: workout dict (same shape as above, with any modifications)
       → { "scheduleId": 0, "workoutId": <garmin_id>, "date": "YYYY-MM-DD" }
       The EPRC backend generates the structured workout and pushes it to
       the user's linked Garmin Connect account.

The correct push sequence for a workout with a changed warmup:
  1. updateWorkoutResults  (saves to EPRC spreadsheet)
  2. generateJsonWorkout   (sends to Garmin)
"""
from __future__ import annotations
import json
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

from .models import Lap, WeekPlan, Workout, WorkoutType

log = logging.getLogger(__name__)


class EprcAuthError(Exception):
    pass


class EprcApiError(Exception):
    pass


@dataclass
class _Token:
    access_token: str
    expires_at: datetime


class EprcClient:
    def __init__(self, username: str, password: str,
                 base_url: str = "https://eprc.me", timeout: float = 20.0):
        self._username = username
        self._password = password
        self._http = httpx.Client(
            base_url=base_url,
            timeout=timeout,
            headers={
                "User-Agent": "trainer-sync/0.1",
                "X-Requested-With": "XMLHttpRequest",
                "Accept": "*/*",
            },
        )
        self._token: _Token | None = None

    # ----------------------------------------------------------------- auth

    def _login(self) -> None:
        resp = self._http.post(
            "/oauth/token",
            params={
                "grant_type": "password",
                "scope": "datacenter",
                "username": self._username,
                "password": self._password,
            },
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                # Mirrors the browser login flow (js/login.js): Basic client:secret.
                "Authorization": "Basic Y2xpZW50OnNlY3JldA==",
            },
        )
        if resp.status_code != 200:
            raise EprcAuthError(f"Login failed HTTP {resp.status_code}: {resp.text[:300]}")
        data = resp.json()
        if "access_token" not in data:
            raise EprcAuthError(f"No access_token in response: {data}")
        expires_in = int(data.get("expires_in", 3600))
        self._token = _Token(
            access_token=data["access_token"],
            expires_at=datetime.utcnow() + timedelta(seconds=expires_in - 60),
        )
        self._http.headers["Authorization"] = f"Bearer {self._token.access_token}"
        log.info("EPRC auth OK, token valid for %ds", expires_in)

    def _ensure_auth(self) -> None:
        if self._token is None or datetime.utcnow() >= self._token.expires_at:
            self._login()

    def _user_param(self) -> str:
        # The server expects the user param as a JSON-quoted string, literally
        # including the double-quotes: "alexk" → sent as %22alexk%22.
        return json.dumps(self._username)

    # ----------------------------------------------------------------- http

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        self._ensure_auth()
        resp = self._http.get(path, params=params)
        if resp.status_code == 401:
            self._token = None
            self._login()
            resp = self._http.get(path, params=params)
        resp.raise_for_status()
        return resp.json()

    def _post(self, path: str, body: dict, params: dict[str, Any] | None = None) -> Any:
        self._ensure_auth()
        resp = self._http.post(path, json=body, params=params)
        if resp.status_code == 401:
            self._token = None
            self._login()
            resp = self._http.post(path, json=body, params=params)
        resp.raise_for_status()
        # Some endpoints return empty 200 body
        if resp.content:
            try:
                return resp.json()
            except Exception:
                pass
        return {}

    # --------------------------------------------------------------- public

    @retry(reraise=True, stop=stop_after_attempt(3),
           wait=wait_exponential(min=2, max=10),
           retry=retry_if_exception_type(httpx.TransportError))
    def get_current_week(self) -> WeekPlan:
        weeks = self._get("/currentWeeklyPlan", params={"user": self._user_param()})
        if not weeks:
            raise EprcApiError("No weeks in response")
        return _parse_week(weeks[0])

    @retry(reraise=True, stop=stop_after_attempt(3),
           wait=wait_exponential(min=2, max=10),
           retry=retry_if_exception_type(httpx.TransportError))
    def update_and_push(self, workout: Workout) -> dict:
        """
        1. Save modified workout to EPRC  (updateWorkoutResults)
        2. Push to Garmin                 (generateJsonWorkout)
        Returns the generateJsonWorkout response: {"scheduleId":0,"workoutId":N,"date":"..."}
        """
        params = {"user": self._user_param()}
        # Step 1 — save (empty response, raises on error)
        self._post("/updateWorkoutResults", body=workout._raw, params=params)
        # Step 2 — push to Garmin
        result = self._post("/generateJsonWorkout", body=workout._raw, params=params)
        log.info("Pushed %s to Garmin: workoutId=%s date=%s",
                 workout.title, result.get("workoutId"), result.get("date"))
        return result

    def close(self) -> None:
        self._http.close()


# ----------------------------------------------------------------- parsing

def _parse_week(raw: dict) -> WeekPlan:
    workouts: list[Workout] = []
    for w in raw.get("workouts", []):
        if not isinstance(w, dict):
            continue
        wo = _parse_workout(w)
        if wo:
            workouts.append(wo)
    workouts.sort(key=lambda x: x.day)
    days = [w.day for w in workouts]
    return WeekPlan(
        label=raw.get("weekDataAsString", ""),
        start=min(days) if days else date.today(),
        end=max(days) if days else date.today(),
        planned_km=float(raw.get("plannedKm") or 0),
        workouts=workouts,
    )


def _parse_workout(w: dict) -> Workout | None:
    title = w.get("title") or ""
    day = _day_from_title(title)
    if day is None:
        return None

    laps = [
        Lap(
            duration=str(lap_item.get("duration", "")),
            planned_pace=str(lap_item.get("plannedPace", "")),
            recovery=str(lap_item.get("recovery", "")),
        )
        for lap_item in (w.get("laps") or [])
        if isinstance(lap_item, dict)
    ]

    is_race = bool(w.get("isRace"))
    raw_type = str(w.get("type") or "")

    return Workout(
        day=day,
        title=title,
        type=WorkoutType.from_eprc(raw_type, is_race),
        raw_type=raw_type,
        planned_km=float(w.get("plannedKM") or 0),
        warmup_km=_f(w.get("warmup")),
        cooldown_km=_f(w.get("cooldown")),
        laps=laps,
        comment=str(w.get("comment") or "").strip(),
        is_race=is_race,
        _raw=w,
    )


def _f(v) -> float:
    try:
        return float(v) if v not in (None, "") else 0.0
    except (ValueError, TypeError):
        return 0.0


_DAY_ABB = {"SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"}


def _day_from_title(title: str) -> date | None:
    # "MON_20_04" → date(year, 4, 20)
    parts = title.split("_")
    if len(parts) != 3 or parts[0].upper() not in _DAY_ABB:
        return None
    try:
        dd, mm = int(parts[1]), int(parts[2])
    except ValueError:
        return None
    today = date.today()
    year = today.year
    if mm > today.month + 6:
        year -= 1
    elif mm < today.month - 6:
        year += 1
    try:
        return date(year, mm, dd)
    except ValueError:
        return None
