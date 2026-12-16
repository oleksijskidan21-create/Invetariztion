import os
from io import BytesIO
from aiogram import Bot, Dispatcher, F, types
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    BufferedInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    WebAppInfo,
)

from database import bulk_upsert_products, get_workspace_state, join_restaurant_by_code, seed_demo_restaurant
from excel_export import build_import_template_xlsx, build_inventory_xlsx, parse_uploaded_catalog

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://example.com")

bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()


def main_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📋 Відкрити інвентаризацію", web_app=WebAppInfo(url=WEBAPP_URL))],
            [KeyboardButton(text="📊 Звіт за поточний переоблік"), KeyboardButton(text="📥 Завантажити Excel")],
            [KeyboardButton(text="📤 Імпорт каталогу (Excel)"), KeyboardButton(text="👥 Код для персоналу")],
        ],
        resize_keyboard=True,
    )


@dp.message(Command("start"))
async def cmd_start(message: types.Message, command: CommandObject):
    user_id = message.from_user.id
    full_name = message.from_user.full_name

    if command.args:
        rest = await join_restaurant_by_code(user_id, full_name, command.args)
        if rest:
            await message.answer(
                f"✅ Ви приєдналися до закладу <b>{rest['name']}</b> як працівник!\n"
                "Натискайте кнопку нижче, щоб почати переоблік.",
                reply_markup=main_kb(),
            )
            return

    await seed_demo_restaurant(user_id, full_name)
    await message.answer(
        "👋 <b>Вітаю у системі ресторанної інвентаризації!</b>\n\n"
        "• Проводьте сліпий переоблік по зонах (Кухня, Бар, Склад)\n"
        "• Налаштовуйте щоденні, тижневі та місячні графіки\n"
        "• Імпортуйте прайси та вивантажуйте Excel-акт в 1 клік\n\n"
        "Натисніть <b>«📋 Відкрити інвентаризацію»</b>, щоб відкрити Mini App:",
        reply_markup=main_kb(),
    )


@dp.message(F.text == "📤 Імпорт каталогу (Excel)")
async def msg_import_guide(message: types.Message):
    buf = build_import_template_xlsx()
    doc = BufferedInputFile(buf.read(), filename="Shablon_Katalog_RestoStock.xlsx")
    await message.answer_document(
        doc,
        caption=(
            "📤 <b>Масовий імпорт товарів та залишків</b>\n\n"
            "1. Завантажте цей шаблон або вивантажте список залишків із вашої POS-системи (Poster / iiko / 1C).\n"
            "2. Надішліть файл <b>.xlsx</b> або <b>.csv</b> прямо сюди в чат (або завантажте у вкладці <i>«Каталог»</i> всередині Mini App).\n\n"
            "Система автоматично оновить ціни й облікові норми для наявних позицій і додасть нові!"
        ),
    )


@dp.message(F.document)
async def handle_excel_upload(message: types.Message):
    doc = message.document
    fname = doc.file_name or ""
    if not (fname.lower().endswith(".xlsx") or fname.lower().endswith(".csv")):
        await message.answer("⚠️ Будь ласка, надішліть файл у форматі <b>.xlsx</b> або <b>.csv</b>.")
        return

    wait_msg = await message.answer("⏳ Обробляю файл каталогу...")
    buf = BytesIO()
    await bot.download(doc, destination=buf)
    rows = parse_uploaded_catalog(fname, buf.getvalue())

    if not rows:
        await wait_msg.edit_text("❌ Не вдалося знайти позиції у файлі. Перевірте, чи є колонка з назвою товару.")
        return

    res = await bulk_upsert_products(message.from_user.id, message.from_user.full_name, rows, replace_mode=False)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="📱 Перевірити в Mini App", web_app=WebAppInfo(url=WEBAPP_URL))]]
    )
    await wait_msg.edit_text(
        f"✅ <b>Імпорт завершено!</b>\n\n"
        f"🆕 Додано нових позицій: <b>{res['added']}</b>\n"
        f"🔄 Оновлено існуючих: <b>{res['updated']}</b>",
        reply_markup=kb,
    )


@dp.message(F.text == "📊 Звіт за поточний переоблік")
async def msg_report(message: types.Message):
    state = await get_workspace_state(message.from_user.id, message.from_user.full_name)
    counted = [x for x in state["items"] if x["actual_qty"] is not None]
    shortages = [x for x in counted if x["diff_qty"] < -0.001]

    lines = [
        f"🏪 <b>{state['restaurant']['name']}</b>",
        f"📌 Сесія: <b>{state['session']['title']}</b>",
        f"📦 Пораховано позицій: <b>{len(counted)} з {len(state['items'])}</b>",
        f"💰 Загальний баланс різниці: <b>{state['total_diff_uah']:+.2f} грн</b>\n",
    ]
    if shortages:
        lines.append("🔴 <b>Найбільші нестачі:</b>")
        for s in shortages[:5]:
            lines.append(f"• {s['name']}: {s['diff_qty']:+.2f} {s['unit']} ({s['diff_uah']:+.0f} грн)")
    else:
        lines.append("✅ Нестач серед порахованих позицій не виявлено.")

    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="📱 Відкрити в Mini App", web_app=WebAppInfo(url=WEBAPP_URL))]]
    )
    await message.answer("\n".join(lines), reply_markup=kb)


@dp.message(F.text == "📥 Завантажити Excel")
async def msg_excel(message: types.Message):
    state = await get_workspace_state(message.from_user.id, message.from_user.full_name)
    buf = build_inventory_xlsx(state)
    doc = BufferedInputFile(buf.read(), filename="Inventory_Report.xlsx")
    await message.answer_document(doc, caption="📄 Готовий акт інвентаризації з формулами звірки.")


@dp.message(F.text == "👥 Код для персоналу")
async def msg_invite(message: types.Message):
    state = await get_workspace_state(message.from_user.id, message.from_user.full_name)
    code = state["restaurant"]["invite_code"]
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start={code}"
    await message.answer(
        f"🔑 <b>Код закладу:</b> <code>{code}</code>\n\n"
        f"Надішліть це посилання кухарю або бармену, щоб вони підключилися до вашого складу в режимі сліпого переобліку:\n"
        f"{link}"
    )
