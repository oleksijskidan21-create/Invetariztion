import asyncio
import os
from contextlib import asynccontextmanager
from typing import Optional

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

load_dotenv()

from bot import bot, dp
from database import (
    get_inventory_report,
    get_or_create_venue,
    init_db,
    join_venue_by_code,
    save_item_count,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    polling_task = asyncio.create_task(dp.start_polling(bot))
    yield
    polling_task.cancel()
    await bot.session.close()


app = FastAPI(title="Revizor Kitchen Mini App", lifespan=lifespan)
os.makedirs("static", exist_ok=True)
app.mount("/static", StaticFiles(directory="static"), name="static")


class CountRequest(BaseModel):
    item_id: int
    counted_qty: float
    counted_by: str = "Персонал"


@app.get("/")
async def index():
    return FileResponse("static/index.html")


@app.get("/api/inventory")
async def api_inventory(user_id: int = 1001, code: Optional[str] = None):
    venue = None
    if code:
        venue = await join_venue_by_code(user_id, "MiniApp User", code)
    if not venue:
        venue = await get_or_create_venue(user_id)
    report = await get_inventory_report(venue["id"])
    return {"venue": venue, "blind_mode": bool(code and venue["owner_id"] != user_id), **report}


@app.post("/api/count")
async def api_count(req: CountRequest):
    await save_item_count(req.item_id, req.counted_qty, req.counted_by)
    return {"status": "ok"}


if __name__ == "__main__":
    port = int(os.getenv("PORT", "8000"))
    uvicorn.run("main:app", host="0.0.0.0", port=port)
