"""
Telegram bot.

Outgoing messages (scheduled):
  Saturday 18:00  → weekly summary of next week + all workouts synced to Garmin
  Every morning 06:00 → today's workout reminder

Incoming commands (from you):
  warmup MON 5         → set Monday warmup to 5 km, re-sync that workout
  warmup WED_22_04 4   → same but explicit title (for disambiguation)
  sync                 → force re-sync of whole week (skips already-pushed)
  plan                 → print current week plan

The bot only responds to messages from your own chat_id for security.
"""
from __future__ import annotations
import asyncio
import logging
import re
from datetime import date, time, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import Application, ContextTypes, MessageHandler, filters

from .config import Settings
from .eprc_client import EprcClient
from .formatter import (
    format_morning_reminder,
    format_override_confirm,
    format_override_error,
    format_weekly_summary,
)
from .models import Workout, WorkoutType
from .state import State

log = logging.getLogger(__name__)

# Matches: "warmup MON 5"  or  "warmup MON_27_04 5"  or  "warmup mon 5.5"
_WARMUP_RE = re.compile(
    r"^\s*warmup\s+([A-Za-z]{3}(?:_\d{2}_\d{2})?)\s+(\d+(?:\.\d+)?)\s*$",
    re.IGNORECASE,
)

_DAY_ABBR = {
    "SUN": 0, "MON": 1, "TUE": 2, "WED": 3, "THU": 4, "FRI": 5, "SAT": 6,
}


class TrainerBot:
    def __init__(self, settings: Settings):
        self._settings = settings
        self._state = State(settings.state_db_path)
        self._app = (
            Application.builder()
            .token(settings.telegram_bot_token)
            .build()
        )
        self._app.add_handler(
            MessageHandler(filters.TEXT & ~filters.COMMAND, self._on_message)
        )

    # ----------------------------------------------------------- outgoing

    async def _send(self, text: str) -> None:
        await self._app.bot.send_message(
            chat_id=self._settings.telegram_chat_id,
            text=text,
            parse_mode=ParseMode.MARKDOWN,
            disable_web_page_preview=True,
        )

    async def weekly_sync_job(self) -> None:
        log.info("weekly_sync_job starting")
        s = self._settings
        eprc = EprcClient(s.eprc_username, s.eprc_password, s.eprc_base_url)
        try:
            week = eprc.get_current_week()
            overrides = self._state.get_all_overrides(week.label)
            self._state.clear_old_overrides(week.label)

            results: list[tuple[Workout, str | None]] = []
            for w in week.workouts:
                if w.is_rest:
                    results.append((w, None))
                    continue

                # Apply warmup: user override > plan value > default (only for
                # workouts that need a warmup and whose plan has none or < default)
                effective_warmup = self._effective_warmup(w, overrides)
                if effective_warmup != w.warmup_km:
                    w = w.with_warmup(effective_warmup)

                pushed = self._state.get_pushed(week.label, w.title)
                if pushed:
                    prev_gid, prev_warmup = pushed
                    if abs(prev_warmup - w.warmup_km) < 0.01:
                        log.info("%s already pushed (gid=%s), skipping", w.title, prev_gid)
                        results.append((w, prev_gid))
                        continue
                    # warmup changed — re-push
                    log.info("%s warmup changed (%.1f→%.1f), re-pushing",
                             w.title, prev_warmup, w.warmup_km)

                if s.dry_run:
                    log.info("DRY RUN: would push %s (warmup=%.1f)", w.title, w.warmup_km)
                    results.append((w, "dry-run"))
                    continue

                try:
                    resp = eprc.update_and_push(w)
                    gid = str(resp.get("workoutId", ""))
                    self._state.mark_pushed(week.label, w.title, w.warmup_km, gid)
                    results.append((w, gid))
                except Exception:
                    log.exception("Failed to push %s", w.title)
                    results.append((w, None))

            msg = format_weekly_summary(week, results, s.default_warmup_km)
            await self._send(msg)
        finally:
            eprc.close()

    async def morning_reminder_job(self) -> None:
        log.info("morning_reminder_job starting")
        s = self._settings
        eprc = EprcClient(s.eprc_username, s.eprc_password, s.eprc_base_url)
        try:
            today = date.today()
            week = eprc.get_current_week()
            w = week.workout_on(today)
            msg = format_morning_reminder(today, w)
            await self._send(msg)
        finally:
            eprc.close()

    # ----------------------------------------------------------- incoming

    async def _on_message(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        # Security: only respond to the configured chat
        if update.effective_chat.id != self._settings.telegram_chat_id:
            log.warning("Ignoring message from unknown chat %s", update.effective_chat.id)
            return

        text = (update.message.text or "").strip()
        log.info("Received: %r", text)

        if text.lower() in ("plan", "/plan"):
            await self._cmd_plan()
        elif text.lower() in ("sync", "/sync"):
            await self._cmd_sync()
        elif m := _WARMUP_RE.match(text):
            await self._cmd_warmup(m.group(1).upper(), float(m.group(2)))
        else:
            await self._send(
                "Commands:\n"
                "`warmup MON 7` — override warmup for Monday, re-sync\n"
                "`plan` — show this week's plan\n"
                "`sync` — force re-sync of whole week"
            )

    async def _cmd_plan(self) -> None:
        s = self._settings
        eprc = EprcClient(s.eprc_username, s.eprc_password, s.eprc_base_url)
        try:
            week = eprc.get_current_week()
            lines = [f"📅 *{week.label}* — {week.planned_km:g} km", ""]
            for w in week.workouts:
                day = w.day.strftime("%a %d/%m")
                if w.is_rest:
                    lines.append(f"💤 {day} — Rest")
                else:
                    wu = f" WU={w.warmup_km:g}k" if w.warmup_km else ""
                    lines.append(f"🏃 *{day}* {w.raw_type} {w.planned_km:g}km{wu}")
            await self._send("\n".join(lines))
        finally:
            eprc.close()

    async def _cmd_sync(self) -> None:
        await self._send("🔄 Re-syncing this week...")
        await self.weekly_sync_job()

    async def _cmd_warmup(self, day_input: str, new_km: float) -> None:
        """
        day_input is either:
          - "MON"            → find workout for the Monday of current week
          - "MON_20_04"      → exact workout title
        """
        s = self._settings
        eprc = EprcClient(s.eprc_username, s.eprc_password, s.eprc_base_url)
        try:
            week = eprc.get_current_week()

            # Resolve to a Workout
            w = _resolve_workout(week.workouts, day_input)
            if w is None:
                await self._send(format_override_error(
                    f"Can't find a workout for `{day_input}` in week {week.label}."
                ))
                return

            if w.is_rest:
                await self._send(format_override_error(f"{day_input} is a rest day."))
                return

            if new_km < 0 or new_km > 20:
                await self._send(format_override_error(f"{new_km} km doesn't look right."))
                return

            old_km = w.warmup_km
            w = w.with_warmup(new_km)

            if s.dry_run:
                await self._send(f"🔵 DRY RUN: would set {w.title} warmup {old_km:g}→{new_km:g} km")
                return

            # Save override so weekly_sync_job respects it going forward
            self._state.set_warmup_override(week.label, w.title, new_km)

            resp = eprc.update_and_push(w)
            gid = str(resp.get("workoutId", ""))
            self._state.mark_pushed(week.label, w.title, new_km, gid)

            await self._send(format_override_confirm(w, old_km, new_km, gid))
        except Exception as exc:
            log.exception("warmup override failed")
            await self._send(f"❌ Error: {exc}")
        finally:
            eprc.close()

    def _effective_warmup(self, w: Workout, overrides: dict[str, float]) -> float:
        """
        Priority:
          1. Explicit user override (set via Telegram this week)
          2. Whatever the plan already has (coach set it)
          3. Default from config (only if type needs a warmup and plan has none)
        """
        if w.title in overrides:
            return overrides[w.title]
        if w.warmup_km > 0:
            return w.warmup_km
        if w.type.needs_warmup:
            return self._settings.default_warmup_km
        return 0.0

    # ------------------------------------------------------------ lifecycle

    def run(self) -> None:
        """Start the bot and the scheduler. Blocks forever."""
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(levelname)-7s %(name)s  %(message)s",
        )
        s = self._settings
        tz = s.timezone

        scheduler = AsyncIOScheduler(timezone=tz)

        # Saturday 18:00 → weekly summary + Garmin push
        scheduler.add_job(
            self.weekly_sync_job,
            CronTrigger.from_crontab("0 18 * * SAT", timezone=tz),
            id="weekly",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
        )
        # Every morning 06:00 → today's reminder
        scheduler.add_job(
            self.morning_reminder_job,
            CronTrigger.from_crontab("0 6 * * *", timezone=tz),
            id="morning",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=600,
        )

        async def post_init(app):
            scheduler.start()

        self._app.post_init = post_init

        log.info("Bot starting... weekly=SAT 18:00, morning=daily 06:00, tz=%s", tz)
        if s.dry_run:
            log.warning("DRY RUN — no actual Garmin pushes or Telegram sends")

        self._app.run_polling(allowed_updates=["message"])


# ------------------------------------------------------------------ helpers

def _resolve_workout(workouts: list[Workout], day_input: str) -> Workout | None:
    """Match "MON" to the Monday workout, or "MON_20_04" to exact title."""
    if "_" in day_input:
        # Exact title match
        return next((w for w in workouts if w.title.upper() == day_input.upper()), None)
    else:
        # Match by weekday abbreviation
        abbr = day_input[:3].upper()
        day_num = _DAY_ABBR.get(abbr)
        if day_num is None:
            return None
        # weekday(): Mon=0..Sun=6. EPRC uses SUN=0..SAT=6. Convert.
        return next(
            (w for w in workouts if w.day.strftime("%a").upper()[:3] == abbr),
            None,
        )
