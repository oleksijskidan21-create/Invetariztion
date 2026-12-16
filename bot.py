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
    ReplyKeyboardMarkup,
    WebAppInfo,
)

from database import (
    create_venue,
    get_inventory_report,
    get_user_venue,
    get_venue_items,
    join_venue_by_code,
    list_user_venues,
    rename_venue,
    set_active_venue,
    upsert_items_bulk,
)
from excel_export import build_inventory_excel, parse_inventory_excel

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
                KeyboardButton(text="📤 Імпорт каталогу (Excel)"),
                KeyboardButton(text="👥 Код для персоналу"),
            ],
            [
                KeyboardButton(text="🏢 Мої заклади / Зміна назви"),
                KeyboardButton(text="ℹ️ Допомога та опис"),
            ],
        ],
        resize_keyboard=True,
    )


def venue_manage_kb(venues: list[dict], active_id: int) -> InlineKeyboardMarkup:
    rows = []
    for v in venues:
        mark = "✅ " if v["id"] == active_id else "▫️ "
        role = " (персонал)" if v.get("is_staff") else ""
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{mark}{v['title']}{role}",
                    callback_data=f"select_venue:{v['id']}",
                )
            ]
        )
    rows.append([InlineKeyboardButton(text="✏️ Змінити назву поточного закладу", callback_data="rename_venue")])
    rows.append(
        [
            InlineKeyboardButton(text="➕ Ресторан / Кафе", callback_data="new_venue:Ресторан"),
            InlineKeyboardButton(text="➕ Склад / Магазин", callback_data="new_venue:Склад"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


HELP_TEXT = (
    "ℹ️ <b>Ревізор Pro / Revizor Kitchen — опис та інструкція</b>\n\n"
    "Бот допомагає швидко проводити переоблік на кухні, барі, складі чи в магазині без паперових бланків:\n\n"
    "1️⃣ <b>Оберіть або створіть заклад:</b> натисніть <i>«🏢 Мої заклади / Зміна назви»</i>, щоб перемкнутися між точками, "
    "створити новий заклад або перейменувати поточний.\n"
    "2️⃣ <b>Завантажте залишки з Excel:</b> натисніть <i>«📤 Імпорт каталогу (Excel)»</i>, заповніть шаблон "
    "(Артикул, Назва, Од., Ціна, Облік) та надішліть файл <code>.xlsx</code> у чат.\n"
    "3️⃣ <b>Проведіть переоблік у Mini App:</b> натисніть <i>«📋 Відкрити інвентаризацію»</i> та внесіть фактичну кількість.\n"
    "4️⃣ <b>Підключіть персонал (сліпий режим):</b> натисніть <i>«👥 Код для персоналу»</i> і передайте посилання кухарю/бармену — "
    "вони бачитимуть список товарів без облікових залишків і цін.\n"
    "5️⃣ <b>Отримайте звіт:</b> натисніть <i>«📊 Звіт за поточний переоблік»</i> або вивантажте <i>«📥 Завантажити Excel»</i>."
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
                "Натисніть <b>«📋 Відкрити інвентаризацію»</b>, щоб вносити фактичні залишки.",
                reply_markup=main_kb(venue["venue_code"]),
            )
            return

    venue = await get_user_venue(message.from_user.id)
    await message.answer(
        f"👋 Вітаємо у <b>Ревізор Pro / Revizor Kitchen</b>!\n"
        "Це ваш помічник для швидкого переобліку кухні, бару та складу зі звітами в Excel і сліпим режимом для персоналу.\n\n"
        f"🏢 Активний заклад: <b>{venue['title']}</b> ({venue.get('venue_type', 'Ресторан')})\n"
        f"🔑 Код закладу: <code>{venue['venue_code']}</code>\n\n"
        "Оберіть дію в меню нижче (натисніть <b>«🏢 Мої заклади / Зміна назви»</b>, щоб перейменувати або додати точку):",
        reply_markup=main_kb(venue["venue_code"]),
    )


@dp.message(Command("help"))
@dp.message(F.text == "ℹ️ Допомога та опис")
async def msg_help(message: types.Message) -> None:
    await message.answer(HELP_TEXT)


@dp.message(F.text == "🏢 Мої заклади / Зміна назви")
async def msg_venues(message: types.Message, state: FSMContext) -> None:
    await state.clear()
    active = await get_user_venue(message.from_user.id)
    venues = await list_user_venues(message.from_user.id)
    await message.answer(
        f"🏢 <b>Керування закладами</b>\n"
        f"Зараз активний: <b>{active['title']}</b> ({active.get('venue_type', 'Ресторан')})\n\n"
        "Оберіть заклад зі списку нижче, змініть назву поточного або створіть новий:",
        reply_markup=venue_manage_kb(venues, active["id"]),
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
        f"✅ Активний заклад перемкнено на: <b>{venue['title']}</b>\n"
        f"🔑 Код: <code>{venue['venue_code']}</code>",
        reply_markup=venue_manage_kb(venues, venue["id"]),
    )
    await callback.message.answer(
        f"Меню оновлено для закладу <b>{venue['title']}</b>:",
        reply_markup=main_kb(venue["venue_code"]),
    )
    await callback.answer("Заклад обрано")


@dp.callback_query(F.data == "rename_venue")
async def cb_rename_venue(callback: types.CallbackQuery, state: FSMContext) -> None:
    venue = await get_user_venue(callback.from_user.id)
    if venue["owner_id"] != callback.from_user.id:
        await callback.answer("Змінювати назву може лише власник закладу.", show_alert=True)
        return
    await state.set_state(VenueStates.waiting_rename_venue)
    await callback.message.answer(
        f"✏️ Поточна назва: <b>{venue['title']}</b>\n"
        "Надішліть нову назву закладу одним повідомленням:"
    )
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
        f"✅ Назву закладу змінено на <b>{updated['title']}</b>!",
        reply_markup=main_kb(updated["venue_code"]),
    )


@dp.callback_query(F.data.startswith("new_venue:"))
async def cb_new_venue(callback: types.CallbackQuery, state: FSMContext) -> None:
    vtype = callback.data.split(":", 1)[1]
    await state.update_data(new_venue_type=vtype)
    await state.set_state(VenueStates.waiting_new_venue_name)
    await callback.message.answer(
        f"➕ Створення нового об'єкта (тип: <b>{vtype}</b>).\n"
        "Введіть назву нового закладу або складу:"
    )
    await callback.answer()


@dp.message(VenueStates.waiting_new_venue_name)
async def process_new_venue_name(message: types.Message, state: FSMContext) -> None:
    title = (message.text or "").strip()
    if len(title) < 2:
        await message.answer("⚠️ Назва закоротка. Введіть хоча б 2 символи:")
        return
    data = await state.get_data()
    vtype = data.get("new_venue_type", "Ресторан")
    venue = await create_venue(message.from_user.id, title, vtype)
    await state.clear()
    await message.answer(
        f"✅ Створено та активовано новий заклад: <b>{venue['title']}</b> ({vtype})\n"
        f"🔑 Код для персоналу: <code>{venue['venue_code']}</code>",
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
