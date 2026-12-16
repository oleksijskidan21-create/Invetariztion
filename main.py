import asyncio
import os
from contextlib import asynccontextmanager
from typing import Optional

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

load_dotenv()

from ai_assistant import analyze_photo_inventory, analyze_voice_inventory
from bot import bot, dp
from database import (
    add_or_update_item,
    add_staff_member,
    add_venue_zone,
    apply_ai_counts,
    archive_current_session,
    clear_item_count,
    delete_item,
    delete_staff_member,
    delete_venue_zone,
    get_archived_session,
    get_inventory_report,
    get_staff_members,
    get_staff_shifts,
    get_user_venue,
    get_venue_staff_access,
    get_venue_zones,
    init_db,
    join_venue_by_code,
    list_archived_sessions,
    remove_staff_access,
    rename_venue,
    reset_all_counts,
    save_item_count,
    set_staff_shift,
    update_item_meta,
    upsert_items_bulk,
)
from excel_export import parse_inventory_file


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
    mode: str = "replace"  # "replace" або "add"


class ItemCreateRequest(BaseModel):
    venue_id: int
    name: str
    unit: str = "кг"
    price: float = 0
    expected_qty: float = 0
    zone_name: str = "Кухня / Холодильник"
    sku: str = ""
    barcode: str = ""
    tare_weight: float = 0
    full_weight: float = 0


class ItemMetaRequest(BaseModel):
    item_id: int
    barcode: str = ""
    tare_weight: float = 0
    full_weight: float = 0


class ItemDeleteRequest(BaseModel):
    venue_id: int
    item_id: int


class ZoneRequest(BaseModel):
    venue_id: int
    name: str = ""
    zone_id: int = 0


class RenameRequest(BaseModel):
    venue_id: int
    title: str


class ArchiveCreateRequest(BaseModel):
    venue_id: int
    title: str = ""
    reset_counts: bool = True


class StaffMemberRequest(BaseModel):
    venue_id: int
    name: str = ""
    position: str = "Кухар"
    staff_id: int = 0


class ShiftRequest(BaseModel):
    venue_id: int
    staff_id: int
    work_date: str
    status: str


class StaffAccessRemoveRequest(BaseModel):
    venue_id: int
    user_id: int


@app.get("/")
async def index():
    if os.path.exists("static/index.html"):
        return FileResponse("static/index.html")
    if os.path.exists("index.html"):
        return FileResponse("index.html")
    return HTMLResponse("<h1>index.html not found</h1>")


@app.get("/api/inventory")
async def api_inventory(user_id: int = 1001, code: Optional[str] = None):
    venue = None
    if code:
        venue = await join_venue_by_code(user_id, "MiniApp User", code)
    if not venue:
        venue = await get_user_venue(user_id)
    report = await get_inventory_report(venue["id"])
    zones = await get_venue_zones(venue["id"])
    access = await get_venue_staff_access(venue["id"])
    sessions = await list_archived_sessions(venue["id"])
    is_owner = int(venue["owner_id"]) == int(user_id) or int(user_id) == 1001
    return {
        "venue": venue,
        "is_owner": is_owner,
        "blind_mode": not is_owner,
        "zones": zones,
        "staff_access": access,
        "sessions": sessions,
        **report,
    }


@app.post("/api/count")
async def api_count(req: CountRequest):
    final_qty = await save_item_count(req.item_id, req.counted_qty, req.counted_by, req.mode)
    return {"status": "ok", "counted_qty": final_qty}


@app.post("/api/count/clear")
async def api_clear_count(item_id: int):
    await clear_item_count(item_id)
    return {"status": "ok"}


@app.post("/api/count/reset_all")
async def api_reset_all(venue_id: int):
    await reset_all_counts(venue_id)
    return {"status": "ok"}


@app.post("/api/items")
async def api_add_item(req: ItemCreateRequest):
    item_id = await add_or_update_item(
        req.venue_id,
        req.name,
        req.unit,
        req.price,
        req.expected_qty,
        req.zone_name,
        req.sku,
        req.barcode,
        req.tare_weight,
        req.full_weight,
    )
    return {"status": "ok", "id": item_id}


@app.post("/api/items/meta")
async def api_update_item_meta(req: ItemMetaRequest):
    await update_item_meta(req.item_id, req.barcode, req.tare_weight, req.full_weight)
    return {"status": "ok"}


@app.post("/api/items/delete")
async def api_delete_item(req: ItemDeleteRequest):
    await delete_item(req.venue_id, req.item_id)
    return {"status": "ok"}


@app.post("/api/import")
async def api_import_file(venue_id: int = Form(...), file: UploadFile = File(...)):
    content = await file.read()
    parsed = parse_inventory_file(content, file.filename or "import.xlsx")
    updated = await upsert_items_bulk(venue_id, parsed)
    return {"status": "ok", "updated": updated}


# --- АРХІВ ПЕРЕОБЛІКІВ ---
@app.post("/api/sessions/archive")
async def api_archive_session(req: ArchiveCreateRequest):
    sess = await archive_current_session(req.venue_id, req.title, req.reset_counts)
    return {"status": "ok", "session": sess}


@app.get("/api/sessions/{session_id}")
async def api_get_session(session_id: int, venue_id: int):
    sess = await get_archived_session(venue_id, session_id)
    return {"status": "ok", "session": sess}


@app.post("/api/zones/add")
async def api_add_zone(req: ZoneRequest):
    await add_venue_zone(req.venue_id, req.name)
    return {"status": "ok"}


@app.post("/api/zones/delete")
async def api_del_zone(req: ZoneRequest):
    await delete_venue_zone(req.venue_id, req.zone_id)
    return {"status": "ok"}


@app.post("/api/venue/rename")
async def api_rename_venue(req: RenameRequest):
    await rename_venue(req.venue_id, req.title)
    return {"status": "ok"}


@app.post("/api/access/remove")
async def api_remove_access(req: StaffAccessRemoveRequest):
    await remove_staff_access(req.venue_id, req.user_id)
    return {"status": "ok"}


# --- AI ПРЕМІУМ З MINI APP ---
@app.post("/api/ai/photo")
async def api_ai_photo(venue_id: int = Form(...), file: UploadFile = File(...)):
    content = await file.read()
    recognized = await analyze_photo_inventory(content, file.content_type or "image/jpeg")
    applied = await apply_ai_counts(venue_id, recognized, counted_by="Фото AI (Mini App)")
    return {"status": "ok", "applied": applied}


@app.post("/api/ai/voice")
async def api_ai_voice(venue_id: int = Form(...), file: UploadFile = File(...)):
    content = await file.read()
    transcript, recognized = await analyze_voice_inventory(content, file.filename or "voice.webm")
    applied = await apply_ai_counts(venue_id, recognized, counted_by="Голос AI (Mini App)")
    return {"status": "ok", "transcript": transcript, "applied": applied}


# --- ГРАФІК СПІВРОБІТНИКІВ ---
@app.get("/api/schedule")
async def api_get_schedule(venue_id: int, month: str):
    staff = await get_staff_members(venue_id)
    shifts = await get_staff_shifts(venue_id, month)
    return {"staff": staff, "shifts": shifts}


@app.post("/api/schedule/staff/add")
async def api_add_staff(req: StaffMemberRequest):
    sid = await add_staff_member(req.venue_id, req.name, req.position)
    return {"status": "ok", "id": sid}


@app.post("/api/schedule/staff/delete")
async def api_del_staff(req: StaffMemberRequest):
    await delete_staff_member(req.venue_id, req.staff_id)
    return {"status": "ok"}


@app.post("/api/schedule/shift")
async def api_set_shift(req: ShiftRequest):
    await set_staff_shift(req.venue_id, req.staff_id, req.work_date, req.status)
    return {"status": "ok"}


if __name__ == "__main__":
    port = int(os.getenv("PORT", "8000"))
    uvicorn.run("main:app", host="0.0.0.0", port=port)
