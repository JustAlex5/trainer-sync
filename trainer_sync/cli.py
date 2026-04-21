"""
CLI — python -m trainer_sync <command>

  run         Start the bot + scheduler (what systemd calls)
  sync-now    Push this week to Garmin right now (no Telegram)
  remind-now  Send today's morning reminder right now
  plan        Print the current week plan (read-only)
  test-tg     Send a test message to confirm Telegram works
"""
from __future__ import annotations
import argparse
import asyncio
import logging
import sys

from . import config


def main() -> int:
    p = argparse.ArgumentParser(prog="trainer-sync")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run",        help="start the bot + scheduler")
    sub.add_parser("sync-now",   help="push this week to Garmin now")
    sub.add_parser("remind-now", help="send today's reminder now")
    sub.add_parser("plan",       help="print current week plan")
    sub.add_parser("test-tg",    help="send a Telegram test message")
    args = p.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s  %(message)s",
    )
    settings = config.load()

    if args.cmd == "run":
        from .bot import TrainerBot
        TrainerBot(settings).run()

    elif args.cmd == "sync-now":
        from .bot import TrainerBot
        bot = TrainerBot(settings)
        asyncio.run(bot.weekly_sync_job())

    elif args.cmd == "remind-now":
        from .bot import TrainerBot
        bot = TrainerBot(settings)
        asyncio.run(bot.morning_reminder_job())

    elif args.cmd == "plan":
        from .eprc_client import EprcClient
        eprc = EprcClient(settings.eprc_username, settings.eprc_password, settings.eprc_base_url)
        try:
            week = eprc.get_current_week()
            print(f"\n{week.label}  ({week.start} → {week.end})  {week.planned_km} km\n")
            for w in week.workouts:
                wu = f"  WU={w.warmup_km:g}k" if w.warmup_km else ""
                tag = " 🏁" if w.is_race else ""
                print(f"  {w.day.strftime('%a %d/%m')}  {w.raw_type:<15}{wu}  {w.planned_km:>5.1f} km{tag}")
                for lap in w.laps:
                    print(f"    {lap.duration:>6}  @{lap.planned_pace or '-':<10}  rec={lap.recovery or '-'}")
                if w.comment:
                    print(f"    💬 {w.comment}")
        finally:
            eprc.close()

    elif args.cmd == "test-tg":
        import httpx
        resp = httpx.post(
            f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage",
            json={"chat_id": settings.telegram_chat_id, "text": "✅ trainer-sync is connected."},
        )
        print("OK" if resp.status_code == 200 else f"FAIL: {resp.text}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
