"""Telegram message formatting."""
from __future__ import annotations
from datetime import date

from .models import WeekPlan, Workout, WorkoutType


_EMOJI = {
    WorkoutType.EASY:      "🚶",
    WorkoutType.LONG:      "🏃",
    WorkoutType.INTERVALS: "⚡",
    WorkoutType.ACCS:      "💨",
    WorkoutType.TEMPO:     "🎯",
    WorkoutType.RACE:      "🏁",
    WorkoutType.REST:      "💤",
    WorkoutType.OTHER:     "🏃",
}


def format_weekly_summary(
    week: WeekPlan,
    sync_results: list[tuple[Workout, str | None]],
    default_warmup_km: float,
) -> str:
    """
    Saturday-evening message. Shows the week + sync status.
    Tells user how to override warmups.
    """
    lines = [f"📅 *Week {_esc(week.label)}*", ""]

    for w in week.workouts:
        emoji = _EMOJI.get(w.type, "🏃")
        day_str = w.day.strftime("%a %d/%m")

        if w.is_rest:
            lines.append(f"{emoji} {day_str} — Rest")
            continue

        lines.append(f"{emoji} *{day_str}* — {_esc(w.raw_type)}, {w.planned_km:g} km")

        detail = _detail(w)
        if detail:
            lines.append(f"    ↳ {detail}")
        if w.comment:
            lines.append(f"    📝 _{_esc(w.comment)}_")

        gid = _find_garmin_id(w, sync_results)
        if gid and gid != "dry-run":
            lines.append(f"    ✅ synced to Garmin")
        elif gid == "dry-run":
            lines.append(f"    🔵 dry-run")
        else:
            lines.append(f"    ❌ sync failed — tap to retry")

    lines += [
        "",
        f"📊 Total: *{week.planned_km:g} km*",
        "",
        f"💡 Default warmup: *{default_warmup_km:g} km*",
        "To override a workout's warmup, reply:",
        "`warmup MON 5` — set Monday warmup to 5 km",
        "Then I'll re-sync that workout to Garmin.",
    ]
    return "\n".join(lines)


def format_morning_reminder(today: date, w: Workout | None) -> str:
    emoji = _EMOJI.get(w.type if w else WorkoutType.REST, "💤")

    if w is None or w.is_rest:
        return f"{emoji} *{today.strftime('%A %d/%m')}* — Rest day, enjoy it 🛋"

    lines = [
        f"{emoji} *{today.strftime('%A %d/%m')}* — {_esc(w.raw_type)}",
        f"📏 {w.planned_km:g} km",
    ]
    detail = _detail(w)
    if detail:
        lines.append(f"↳ {detail}")
    if w.comment:
        lines.append(f"📝 _{_esc(w.comment)}_")
    lines.append("\nHave a great run 💪")
    return "\n".join(lines)


def format_override_confirm(w: Workout, old_km: float, new_km: float, garmin_id: str) -> str:
    return (
        f"✅ *{_esc(w.title)}* warmup changed {old_km:g} km → *{new_km:g} km* "
        f"and re-synced to Garmin (id `{garmin_id}`)"
    )


def format_override_error(msg: str) -> str:
    return (
        f"❌ {msg}\n\n"
        "Format: `warmup MON 5` or `warmup MON_27_04 5`\n"
        "Days: SUN MON TUE WED THU FRI SAT"
    )


# ----------------------------------------------------------------- helpers

def _detail(w: Workout) -> str:
    if not w.laps:
        return ""
    if w.type == WorkoutType.EASY and len(w.laps) == 1:
        pace = w.laps[0].planned_pace
        return pace if pace else f"{w.planned_km:g} km easy"

    parts: list[str] = []
    if w.warmup_km:
        parts.append(f"{w.warmup_km:g}k WU")
    parts.extend(_compress_laps(w.laps))
    if w.cooldown_km:
        parts.append(f"{w.cooldown_km:g}k CD")
    return " + ".join(parts)


def _compress_laps(laps) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(laps):
        lap = laps[i]
        j = i + 1
        while j < len(laps) and _same(laps[j], lap):
            j += 1
        count = j - i
        desc = _lap_str(lap)
        out.append(f"{count}×{desc}" if count > 1 else desc)
        i = j
    return out


def _same(a, b) -> bool:
    return a.duration == b.duration and a.planned_pace == b.planned_pace and a.recovery == b.recovery


def _lap_str(lap) -> str:
    dur = lap.duration
    if ":" in dur:
        base = f"{dur}min"
    else:
        try:
            base = f"{float(dur):g}k"
        except ValueError:
            base = dur
    pace = lap.planned_pace
    if pace and pace not in ("", "__:__", "_:__"):
        base = f"{base}@{pace}"
    rec = lap.recovery
    if rec and rec.upper() not in ("", "ACCS", "RECOVERY"):
        base = f"{base}(r:{rec})"
    return base


def _find_garmin_id(w: Workout, results: list[tuple[Workout, str | None]]) -> str | None:
    for rw, gid in results:
        if rw.title == w.title:
            return gid
    return None


def _esc(s: str) -> str:
    return (s or "").replace("_", r"\_").replace("*", r"\*").replace("`", r"\`")
