import json
import os
from io import BytesIO
from aiogram import Bot, Dispatcher, F, types
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.filters.command import CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BufferedInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    LabeledPrice,
    ReplyKeyboardMarkup,
    WebAppInfo,
)

from ai_assistant import analyze_photo_inventory, analyze_voice_inventory
from database import (
    USE_PG,
    apply_ai_counts,
    create_venue,
    delete_venue,
    get_inventory_report,
    get_user_venue,
    get_venue_items,
    join_venue_by_code,
    list_user_venues,
    rename_venue,
    set_active_venue,
    upsert_items_bulk,
)
from excel_export import build_inventory_excel, parse_inventory_file

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://invetariztion-production.up.railway.app").strip()

bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher(storage=MemoryStorage())


class VenueStates(StatesGroup):
    waiting_new_venue_name = State()
    waiting_rename_venue = State()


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
                KeyboardButton(text="📤 Імпорт каталогу (Excel/CSV)"),
                KeyboardButton(text="👥 Код для персоналу"),
            ],
            [
                KeyboardButton(text="🏢 Заклади та зони"),
                KeyboardButton(text="ℹ️ Допомога / AI Преміум"),
            ],
        ],
        resize_keyboard=True,
    )


def venue_manage_kb(venues: list[dict], active_id: int, venue_code: str) -> InlineKeyboardMarkup:
    rows = []
    for v in venues:
        mark = "✅ " if v["id"] == active_id else "▫️ "
        role = " (персонал)" if v.get("is_staff") else ""
        rows.append(
            [InlineKeyboardButton(text=f"{mark}{v['title']}{role}", callback_data=f"select_venue:{v['id']}")]
        )
    rows.append([InlineKeyboardButton(text="✏️ Змінити назву поточного закладу", callback_data="rename_venue")])
    rows.append([InlineKeyboardButton(text="🗑 Видалити поточний заклад", callback_data=f"delete_venue:{active_id}")])
    rows.append(
        [
            InlineKeyboardButton(
                text="🗂 Зони, персонал і графік у Mini App",
                web_app=WebAppInfo(url=f"{WEBAPP_URL}?code={venue_code}"),
            )
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(text="➕ Ресторан / Кафе", callback_data="new_venue:Ресторан"),
            InlineKeyboardButton(text="➕ Склад / Магазин", callback_data="new_venue:Склад"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


HELP_TEXT = (
    "ℹ️ <b>Ревізор Pro / Revizor Kitchen — опис можливостей</b>\n\n"
    "1️⃣ <b>Імпорт 200–500 позицій з Excel / CSV:</b> натисніть <i>«📤 Імпорт каталогу (Excel/CSV)»</i> і надішліть вивантаження з Poster / iiko / 1C.\n"
    "2️⃣ <b>Інвентаризація та зони зберігання:</b> у Mini App можна додавати/видаляти товари, редагувати цехи й холодильники та обнуляти залишки.\n"
    "3️⃣ <b>Графік персоналу:</b> у Mini App відкрийте вкладку <i>«Графік»</i>, додайте співробітників (наприклад, Марина — кухар) і відмітьте в календарі робочі дні та вихідні.\n"
    "4️⃣ <b>👑 AI Преміум (голос і фото списку):</b>\n"
    "• Надішліть <b>голосове повідомлення</b> у чат: <i>«Лосось 4.2 кг, вершки 6 літрів»</i> — AI сам рознесе цифри по позиціях.\n"
    "• Надішліть <b>фото рукописного списку</b> чи накладної — система розпізнає товари та запише фактичні залишки."
)


@dp.message(CommandStart())
async def cmd_start(message: types.Message, command: CommandObject, state: FSMContext) -> None:
    await state.clear()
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
                "Відкрийте Mini App або надиктуйте залишки голосовим повідомленням!",
                reply_markup=main_kb(venue["venue_code"]),
            )
            return

    venue = await get_user_venue(message.from_user.id)
    db_status = "PostgreSQL (постійна хмарна БД)" if USE_PG else "SQLite (локальна БД)"
    await message.answer(
        f"👋 Вітаємо у <b>Ревізор Pro / Revizor Kitchen</b>!\n\n"
        f"🏢 Активний заклад: <b>{venue['title']}</b>\n"
        f"🔑 Код для персоналу: <code>{venue['venue_code']}</code>\n"
        f"🗄 База даних: <b>{db_status}</b>\n\n"
        "Відкрийте <b>Mini App</b> для переобліку, графіка персоналу та налаштування зон, або надішліть Excel/голос/фото прямо сюди:",
        reply_markup=main_kb(venue["venue_code"]),
    )


@dp.message(Command("help"))
@dp.message(F.text == "ℹ️ Допомога / AI Преміум")
async def msg_help(message: types.Message) -> None:
    await message.answer(HELP_TEXT)


@dp.message(F.text == "🏢 Заклади та зони")
async def msg_venues(message: types.Message, state: FSMContext) -> None:
    await state.clear()
    active = await get_user_venue(message.from_user.id)
    venues = await list_user_venues(message.from_user.id)
    await message.answer(
        f"🏢 <b>Керування закладами та зонами</b>\n"
        f"Активний: <b>{active['title']}</b>\n\n"
        "Оберіть заклад, перейменуйте поточний, видаліть його або відкрийте Mini App для керування цехами та доступом:",
        reply_markup=venue_manage_kb(venues, active["id"], active["venue_code"]),
    )


@dp.callback_query(F.data.startswith("select_venue:"))
async def cb_select_venue(callback: types.CallbackQuery) -> None:
    venue_id = int(callback.data.split(":", 1)[1])
    venue = await set_active_venue(callback.from_user.id, venue_id)
    if not venue:
        await callback.answer("Заклад не знайдено", show_alert=True)
        return
    venues = await list_user_venues(callback.from_user.id)
    await callback.message.edit_text(
        f"✅ Активний заклад: <b>{venue['title']}</b>\n🔑 Код: <code>{venue['venue_code']}</code>",
        reply_markup=venue_manage_kb(venues, venue["id"], venue["venue_code"]),
    )
    await callback.message.answer(
        f"Меню оновлено для <b>{venue['title']}</b>:",
        reply_markup=main_kb(venue["venue_code"]),
    )
    await callback.answer("Обрано")


@dp.callback_query(F.data == "rename_venue")
async def cb_rename_venue(callback: types.CallbackQuery, state: FSMContext) -> None:
    venue = await get_user_venue(callback.from_user.id)
    if venue["owner_id"] != callback.from_user.id:
        await callback.answer("Перейменовувати може лише власник закладу.", show_alert=True)
        return
    await state.set_state(VenueStates.waiting_rename_venue)
    await callback.message.answer(f"✏️ Поточна назва: <b>{venue['title']}</b>\nВведіть нову назву закладу:")
    await callback.answer()


@dp.message(VenueStates.waiting_rename_venue)
async def process_rename_venue(message: types.Message, state: FSMContext) -> None:
    new_title = (message.text or "").strip()
    if len(new_title) < 2:
        await message.answer("⚠️ Назва закоротка. Введіть хоча б 2 символи:")
        return
    venue = await get_user_venue(message.from_user.id)
    updated = await rename_venue(venue["id"], new_title)
    await state.clear()
    await message.answer(
        f"✅ Назву змінено на <b>{updated['title']}</b>!",
        reply_markup=main_kb(updated["venue_code"]),
    )


@dp.callback_query(F.data.startswith("delete_venue:"))
async def cb_delete_venue(callback: types.CallbackQuery) -> None:
    venue_id = int(callback.data.split(":", 1)[1])
    venue = await get_user_venue(callback.from_user.id)
    if venue and venue["id"] == venue_id and venue["owner_id"] != callback.from_user.id:
        await callback.answer("Видаляти заклад може лише власник.", show_alert=True)
        return

    await delete_venue(venue_id)
    venues = await list_user_venues(callback.from_user.id)
    if venues:
        new_active = await set_active_venue(callback.from_user.id, venues[0]["id"])
        await callback.message.edit_text(
            f"🗑 Заклад видалено.\n\n🏢 Активний тепер: <b>{new_active['title']}</b>",
            reply_markup=venue_manage_kb(venues, new_active["id"], new_active["venue_code"]),
        )
        await callback.message.answer(
            f"Меню оновлено для <b>{new_active['title']}</b>:",
            reply_markup=main_kb(new_active["venue_code"]),
        )
    else:
        await callback.message.edit_text(
            "🗑 Заклад видалено. У вас більше немає активних закладів.\n"
            "Створіть новий у меню нижче або через Mini App.",
        )
    await callback.answer("Заклад видалено")


@dp.callback_query(F.data.startswith("new_venue:"))
async def cb_new_venue(callback: types.CallbackQuery, state: FSMContext) -> None:
    vtype = callback.data.split(":", 1)[1]
    await state.update_data(new_venue_type=vtype)
    await state.set_state(VenueStates.waiting_new_venue_name)
    await callback.message.answer(f"➕ Створення нового об'єкта ({vtype}). Введіть назву:")
    await callback.answer()


@dp.message(VenueStates.waiting_new_venue_name)
async def process_new_venue_name(message: types.Message, state: FSMContext) -> None:
    title = (message.text or "").strip()
    if len(title) < 2:
        await message.answer("⚠️ Введіть хоча б 2 символи:")
        return
    data = await state.get_data()
    vtype = data.get("new_venue_type", "Ресторан")
    venue = await create_venue(message.from_user.id, title, vtype)
    await state.clear()
    await message.answer(
        f"✅ Створено заклад <b>{venue['title']}</b>!\n🔑 Код: <code>{venue['venue_code']}</code>",
        reply_markup=main_kb(venue["venue_code"]),
    )


@dp.callback_query(F.data.in_({"buy_pro_month", "buy_pro_year"}))
async def cb_buy_pro(callback: types.CallbackQuery) -> None:
    venue = await get_user_venue(callback.from_user.id)
    is_year = callback.data == "buy_pro_year"
    stars = 1800 if is_year else 500
    days = 365 if is_year else 30
    title = "Ревізор PRO — 1 рік" if is_year else "Ревізор PRO — 1 місяць"
    payload = json.dumps({"venue_id": venue["id"], "days": days})

    invoice_link = await bot.create_invoice_link(
        title=title,
        description="Преміум-доступ для закладу: штрих-коди, голос, ліміти, експорт",
        payload=payload,
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label=title, amount=stars)],
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=f"⭐ Оплатити {stars} Stars", url=invoice_link)]]
    )
    await callback.message.answer(
        f"💎 <b>{title}</b> для закладу <b>{venue['title']}</b>\nНатисніть кнопку нижче для оплати:",
        reply_markup=kb,
    )
    await callback.answer()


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
        "Надішліть це посилання кухарю або бармену для сліпого переобліку:\n"
        f"{link}"
    )


@dp.message(F.text == "📥 Завантажити Excel")
async def msg_export_excel(message: types.Message) -> None:
    venue = await get_user_venue(message.from_user.id)
    items = await get_venue_items(venue["id"])
    xlsx_bytes = build_inventory_excel(venue["title"], items)
    doc = BufferedInputFile(xlsx_bytes, filename="inventory_report.xlsx")
    await message.answer_document(doc, caption=f"📊 Звіт переобліку — {venue['title']}")


@dp.message(F.text == "📤 Імпорт каталогу (Excel/CSV)")
async def msg_import_hint(message: types.Message) -> None:
    venue = await get_user_venue(message.from_user.id)
    items = await get_venue_items(venue["id"])
    template_bytes = build_inventory_excel(venue["title"], items)
    doc = BufferedInputFile(template_bytes, filename="catalog_template.xlsx")
    await message.answer_document(
        doc,
        caption=(
            "📥 <b>Масовий імпорт товарів та залишків (200–500+ позицій)</b>\n\n"
            "1. Завантажте цей шаблон або вивантажте залишки з Poster / iiko / 1C.\n"
            "2. Надішліть файл <code>.xlsx</code> або <code>.csv</code> прямо сюди в чат (або у Mini App).\n\n"
            "Система автоматично оновить ціни, зони та облікові залишки!"
        ),
    )


@dp.message(F.document)
async def handle_file_upload(message: types.Message) -> None:
    doc = message.document
    fname = (doc.file_name or "").lower()
    if not (fname.endswith(".xlsx") or fname.endswith(".csv")):
        await message.answer("⚠️ Підтримуються файли <code>.xlsx</code> та <code>.csv</code>.")
        return

    buf = BytesIO()
    await bot.download(doc, destination=buf)
    parsed = parse_inventory_file(buf.getvalue(), fname)
    if not parsed:
        await message.answer("⚠️ Не вдалося знайти рядки товарів у файлі.")
        return

    venue = await get_user_venue(message.from_user.id)
    updated = await upsert_items_bulk(venue["id"], parsed)
    await message.answer(f"✅ Імпорт завершено! Оновлено/додано позицій: <b>{updated}</b>.")


@dp.message(F.voice | F.audio)
async def handle_voice_inventory(message: types.Message) -> None:
    status_msg = await message.answer("🎙 Розпізнаю голосовий переоблік через AI...")
    file_obj = message.voice or message.audio
    buf = BytesIO()
    await bot.download(file_obj, destination=buf)

    transcript, recognized = await analyze_voice_inventory(buf.getvalue())
    if not recognized:
        await status_msg.edit_text(
            "⚠️ Не вдалося розпізнати товари та цифри. Перевірте ключі <code>GROQ_API_KEY</code> / <code>GEMINI_API_KEY</code> "
            "або скажіть чіткіше, наприклад: <i>«Лосось 4.2 кг, вершки 6 літрів»</i>."
        )
        return

    venue = await get_user_venue(message.from_user.id)
    who = message.from_user.full_name or "Голос AI"
    applied = await apply_ai_counts(venue["id"], recognized, counted_by=who)

    lines = [f"👑 <b>AI Голосовий ввід ({venue['title']})</b>"]
    if transcript:
        lines.append(f"🗣 <i>«{transcript}»</i>")
    for a in applied:
        tag = " (нова позиція)" if a["created"] else ""
        lines.append(f"• <b>{a['name']}</b>: {a['qty']} {a['unit']}{tag}")
    await status_msg.edit_text("\n".join(lines))


@dp.message(F.photo)
async def handle_photo_inventory(message: types.Message) -> None:
    status_msg = await message.answer("📸 Аналізую фото списку через AI Vision...")
    photo = message.photo[-1]
    buf = BytesIO()
    await bot.download(photo, destination=buf)

    recognized = await analyze_photo_inventory(buf.getvalue(), mime_type="image/jpeg")
    if not recognized:
        await status_msg.edit_text(
            "⚠️ Не вдалося розпізнати список на фото. Перевірте ключ <code>GEMINI_API_KEY</code> "
            "та переконайтеся, що текст на фото чіткий."
        )
        return

    venue = await get_user_venue(message.from_user.id)
    who = message.from_user.full_name or "Фото AI"
    applied = await apply_ai_counts(venue["id"], recognized, counted_by=who)

    lines = [f"👑 <b>AI Підрахунок по фото ({venue['title']})</b>"]
    for a in applied:
        tag = " (нова позиція)" if a["created"] else ""
        lines.append(f"• <b>{a['name']}</b>: {a['qty']} {a['unit']}{tag}")
    await status_msg.edit_text("\n".join(lines))
