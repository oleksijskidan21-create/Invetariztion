import os
from io import BytesIO
from aiogram import Bot, Dispatcher, F, types
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart
from aiogram.filters.command import CommandObject
from aiogram.types import (
    BufferedInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    WebAppInfo,
)

from database import (
    get_inventory_report,
    get_user_venue,
    get_venue_items,
    join_venue_by_code,
    upsert_items_bulk,
)
from excel_export import build_inventory_excel, parse_inventory_excel

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://invetariztion-production.up.railway.app").strip()

bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()


def main_kb(venue_code: str) -> ReplyKeyboardMarkup:
    app_url = f"{WEBAPP_URL}?code={venue_code}"
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📋 Відкрити інвентаризацію", web_app=WebAppInfo(url=app_url))],
            [
                KeyboardButton(text="📊 Звіт за поточний переоблік"),
                KeyboardButton(text="📥 Завантажити Excel"),
            ],
            [
                KeyboardButton(text="📤 Імпорт каталогу (Excel)"),
                KeyboardButton(text="👥 Код для персоналу"),
            ],
        ],
        resize_keyboard=True,
    )


@dp.message(CommandStart())
async def cmd_start(message: types.Message, command: CommandObject) -> None:
    payload = (command.args or "").strip()
    if payload.startswith("REST-"):
        venue = await join_venue_by_code(
            message.from_user.id,
            message.from_user.full_name or "Співробітник",
            payload,
        )
        if venue:
            await message.answer(
                f"✅ Ви підключені до закладу <b>{venue['title']}</b> у режимі сліпого переобліку.\n"
                "Натисніть <b>«📋 Відкрити інвентаризацію»</b>, щоб вносити фактичні залишки.",
                reply_markup=main_kb(venue["venue_code"]),
            )
            return

    venue = await get_user_venue(message.from_user.id)
    await message.answer(
        f"👋 Вітаємо у <b>Ревізор Pro / Revizor Kitchen</b>!\n"
        f"Заклад: <b>{venue['title']}</b>\n\n"
        "Оберіть дію в меню нижче або відкрийте Mini App для переобліку:",
        reply_markup=main_kb(venue["venue_code"]),
    )


@dp.message(F.text == "📊 Звіт за поточний переоблік")
async def msg_report(message: types.Message) -> None:
    venue = await get_user_venue(message.from_user.id)
    rep = await get_inventory_report(venue["id"])

    lines = [
        f"🍽 <b>{venue['title']}</b>",
        "📌 Сесія: Поточний переоблік",
        f"📦 Пораховано позицій: <b>{rep['counted_count']} з {rep['total_count']}</b>",
        f"💰 Загальний баланс різниці: <b>{rep['total_diff_money']:.2f} грн</b>",
    ]
    if rep["shortages"]:
        lines.append("\n🔴 <b>Найбільші нестачі:</b>")
        for s in rep["shortages"][:5]:
            lines.append(f"• {s['name']}: {s['diff_qty']} {s['unit']} ({s['diff_money']:.0f} грн)")

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📱 Відкрити в Mini App",
                    web_app=WebAppInfo(url=f"{WEBAPP_URL}?code={venue['venue_code']}"),
                )
            ]
        ]
    )
    await message.answer("\n".join(lines), reply_markup=kb)


@dp.message(F.text == "👥 Код для персоналу")
async def msg_staff_code(message: types.Message) -> None:
    venue = await get_user_venue(message.from_user.id)
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start={venue['venue_code']}"
    await message.answer(
        f"🔑 <b>Код закладу: {venue['venue_code']}</b>\n\n"
        "Надішліть це посилання кухарю або бармену, щоб вони підключилися до вашого складу "
        "в режимі сліпого переобліку:\n"
        f"{link}"
    )


@dp.message(F.text == "📥 Завантажити Excel")
async def msg_export_excel(message: types.Message) -> None:
    venue = await get_user_venue(message.from_user.id)
    items = await get_venue_items(venue["id"])
    xlsx_bytes = build_inventory_excel(venue["title"], items)
    doc = BufferedInputFile(xlsx_bytes, filename="inventory_report.xlsx")
    await message.answer_document(doc, caption=f"📊 Звіт переобліку — {venue['title']}")


@dp.message(F.text == "📤 Імпорт каталогу (Excel)")
async def msg_import_hint(message: types.Message) -> None:
    venue = await get_user_venue(message.from_user.id)
    items = await get_venue_items(venue["id"])
    template_bytes = build_inventory_excel(venue["title"], items)
    doc = BufferedInputFile(template_bytes, filename="catalog_template.xlsx")
    await message.answer_document(
        doc,
        caption=(
            "📥 <b>Масовий імпорт товарів та залишків</b>\n\n"
            "1. Завантажте цей шаблон або вивантажте список залишків із вашої POS-системи (Poster / iiko / 1C).\n"
            "2. Надішліть файл <code>.xlsx</code> прямо сюди в чат.\n\n"
            "Система автоматично оновить ціни й облікові норми для наявних позицій і додасть нові!"
        ),
    )


@dp.message(F.document)
async def handle_excel_upload(message: types.Message) -> None:
    doc = message.document
    if not doc or not (doc.file_name or "").lower().endswith(".xlsx"):
        await message.answer("⚠️ Надішліть файл у форматі <code>.xlsx</code>.")
        return

    buf = BytesIO()
    await bot.download(doc, destination=buf)
    parsed = parse_inventory_excel(buf.getvalue())
    if not parsed:
        await message.answer("⚠️ Не вдалося знайти рядки товарів у таблиці.")
        return

    venue = await get_user_venue(message.from_user.id)
    updated = await upsert_items_bulk(venue["id"], parsed)
    await message.answer(f"✅ Імпорт завершено! Оновлено/додано позицій: <b>{updated}</b>.")
