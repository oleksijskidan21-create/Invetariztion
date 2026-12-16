import os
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

from database import get_workspace_state, join_restaurant_by_code, seed_demo_restaurant
from excel_export import build_inventory_xlsx

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://example.com")

bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()


def main_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📋 Відкрити інвентаризацію", web_app=WebAppInfo(url=WEBAPP_URL))],
            [KeyboardButton(text="📊 Звіт за поточний переоблік"), KeyboardButton(text="📥 Завантажити Excel")],
            [KeyboardButton(text="👥 Код для персоналу")],
        ],
        resize_keyboard=True,
    )


@dp.message(Command("start"))
async def cmd_start(message: types.Message, command: CommandObject):
    user_id = message.from_user.id
    full_name = message.from_user.full_name

    # Якщо перейшли за інвайт-кодом: /start REST-12345
    if command.args:
        rest = await join_restaurant_by_code(user_id, full_name, command.args)
        if rest:
                    if rest:
            await message.answer(
                f"""✅ Ви приєдналися до закладу <b>{rest['name']}</b> як працівник!
Натискайте кнопку нижче, щоб почати переоблік.""",
                reply_markup=main_kb(),
            )
            return
            return

        await message.answer(
        """👋 <b>Вітаю у системі ресторанної інвентаризації!</b>

• Проводьте сліпий переоблік по зонах (Кухня, Бар, Склад)
• Налаштовуйте щоденні, тижневі та місячні графіки
• Отримуйте миттєву звірку нестач та Excel-акт в 1 клік

Натисніть <b>«📋 Відкрити інвентаризацію»</b>, щоб відкрити Mini App:""",
        reply_markup=main_kb(),
    )

"
        "• Налаштовуйте щоденні, тижневі та місячні графіки
"
        "• Отримуйте миттєву звірку нестач та Excel-акт в 1 клік

"
        "Натисніть <b>«📋 Відкрити інвентаризацію»</b>, щоб відкрити Mini App:",
        reply_markup=main_kb(),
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
        f"💰 Загальний баланс різниці: <b>{state['total_diff_uah']:+.2f} грн</b>
",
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
    await message.answer("
".join(lines), reply_markup=kb)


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
        f"🔑 <b>Код закладу:</b> <code>{code}</code>

"
        f"Надішліть це посилання кухарю або бармену, щоб вони підключилися до вашого складу в режимі сліпого переобліку:
"
        f"{link}"
    )
