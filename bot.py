import asyncio
import logging
import os
from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.utils.keyboard import InlineKeyboardBuilder
from dotenv import load_dotenv
import yt_dlp

load_dotenv()
TOKEN = os.getenv("BOT_TOKEN")

logging.basicConfig(level=logging.INFO)
bot = Bot(token=TOKEN)
dp = Dispatcher(storage=MemoryStorage())


class DownloadStates(StatesGroup):
    waiting_for_format = State()


def download_video(url: str) -> str:
    ydl_opts = {
        "format": "best[filesize<50M]/best",
        "outtmpl": "downloads/%(id)s.%(ext)s",
        "cookiefile": "cookies.txt" if os.path.exists("cookies.txt") else None,
        "noplaylist": True,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        return ydl.prepare_filename(info)


def download_audio(url: str) -> str:
    ydl_opts = {
        "format": "bestaudio/best",
        "outtmpl": "downloads/%(id)s.%(ext)s",
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ],
        "cookiefile": "cookies.txt" if os.path.exists("cookies.txt") else None,
        "noplaylist": True,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        filename = ydl.prepare_filename(info)
        base, _ = os.path.splitext(filename)
        return base + ".mp3"


@dp.message(Command("start"))
async def start_handler(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Привіт! Надішли посилання на відео з будь-якого сайту, і я запропоную завантажити відео або відокремити аудіо (MP3)."
    )


@dp.message()
async def handle_url(message: types.Message, state: FSMContext):
    url = (message.text or "").strip()
    if not url.startswith("http"):
        await message.answer("Надішли коректне посилання, що починається з http:// або https://.")
        return

    await state.update_data(video_url=url)
    await state.set_state(DownloadStates.waiting_for_format)

    builder = InlineKeyboardBuilder()
    builder.button(text="Завантажити відео", callback_data="dl_video")
    builder.button(text="Відокремити аудіо (MP3)", callback_data="dl_audio")
    builder.adjust(1)

    await message.answer(
        "Посилання збережено. Обери дію:",
        reply_markup=builder.as_markup(),
    )


@dp.callback_query(DownloadStates.waiting_for_format, F.data.in_(["dl_video", "dl_audio"]))
async def process_download(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    url = data.get("video_url")

    if not url:
        await callback.message.edit_text("Посилання не знайдено. Надішли його ще раз.")
        await state.clear()
        return

    is_audio = callback.data == "dl_audio"
    await callback.message.edit_text(
        "Конвертую та завантажую аудіо..." if is_audio else "Завантажую відео..."
    )

    try:
        os.makedirs("downloads", exist_ok=True)
        if is_audio:
            filename = await asyncio.to_thread(download_audio, url)
            await callback.message.answer_audio(types.FSInputFile(filename))
        else:
            filename = await asyncio.to_thread(download_video, url)
            await callback.message.answer_video(types.FSInputFile(filename))

        if os.path.exists(filename):
            os.remove(filename)

        await callback.message.delete()
    except Exception as e:
        logging.error(f"Помилка завантаження: {e}")
        await callback.message.edit_text(
            "Не вдалося скачати файл. Перевір посилання або спробуй інше."
        )
    finally:
        await state.clear()


async def main():
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
