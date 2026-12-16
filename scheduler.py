import aiosqlite
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from database import DB_PATH


def setup_scheduler(bot):
    scheduler = AsyncIOScheduler(timezone="Europe/Kyiv")

    async def check_schedules():
        from datetime import datetime
        now_hhmm = datetime.now().strftime("%H:%M")
        async with aiosqlite.connect(DB_PATH) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                """SELECT s.*, r.owner_id, r.name as rest_name
                FROM schedules s
                JOIN restaurants r ON r.id = s.restaurant_id
                WHERE s.is_active = 1 AND s.time_hhmm = ?""",
                (now_hhmm,),
            )
            due = await cur.fetchall()
            for item in due:
                try:
                    await bot.send_message(
                        item["owner_id"],
                        f"⏰ <b>Нагадування про переоблік!</b>\n"
                        f"Заклад: {item['rest_name']}\n"
                        f"Графік: <b>{item['title']}</b> ({item['day_label']})",
                    )
                except Exception:
                    pass

    scheduler.add_job(check_schedules, "cron", minute="*")
    scheduler.start()
    return scheduler
