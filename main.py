import asyncio
import os
from contextlib import asynccontextmanager
from typing import Optional

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

load_dotenv()

from bot import bot, dp
from database import (
    add_product,
    archive_product,
    bulk_upsert_products,
    get_workspace_state,
    init_db,
    save_count,
    save_schedule,
    start_new_session,
    update_product,
)
from excel_export import build_import_template_xlsx, build_inventory_xlsx, parse_uploaded_catalog
from scheduler import setup_scheduler


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    scheduler = setup_scheduler(bot)
    polling_task = asyncio.create_task(dp.start_polling(bot))
    yield
    polling_task.cancel()
    scheduler.shutdown(wait=False)
    await bot.session.close()


app = FastAPI(title="Restaurant Inventory Mini App", lifespan=lifespan)
os.makedirs("static", exist_ok=True)
app.mount("/static", StaticFiles(directory="static"), name="static")


class SaveCountReq(BaseModel):
    user_id: int
    actor_name: str = "Працівник"
    product_id: int
    actual_qty: float
    formula_note: str = ""


class ProductReq(BaseModel):
    user_id: int
    actor_name: str = "Власник"
    product_id: Optional[int] = None
    name: str
    zone: str
    unit: str
    expected_qty: float
    unit_price: float


class ArchiveReq(BaseModel):
    user_id: int
    actor_name: str = "Власник"
    product_id: int


class ScheduleReq(BaseModel):
    user_id: int
    actor_name: str = "Власник"
    schedule_id: Optional[int] = None
    title: str
    zone_filter: str = "ALL"
    frequency: str = "weekly"
    day_label: str
    time_hhmm: str = "22:00"
    is_active: int = 1


class SessionReq(BaseModel):
    user_id: int
    actor_name: str = "Власник"
    title: str


@app.get("/")
async def index():
    if os.path.exists("static/index.html"):
        return FileResponse("static/index.html")
    if os.path.exists("index.html"):
        return FileResponse("index.html")
    return {"error": "index.html not found in repository"}


@app.get("/api/state")
async def api_state(user_id: int = 1001, full_name: str = "Власник"):
    return await get_workspace_state(user_id, full_name)


@app.post("/api/count")
async def api_count(req: SaveCountReq):
    await save_count(req.user_id, req.actor_name, req.product_id, req.actual_qty, req.formula_note)
    return {"status": "ok"}


@app.post("/api/products")
async def api_product(req: ProductReq):
    if req.product_id:
        await update_product(req.user_id, req.actor_name, req.product_id, req.name, req.zone, req.unit, req.expected_qty, req.unit_price)
    else:
        await add_product(req.user_id, req.actor_name, req.name, req.zone, req.unit, req.expected_qty, req.unit_price)
    return {"status": "ok"}


@app.post("/api/products/import")
async def api_import_products(
    user_id: int = Form(1001),
    actor_name: str = Form("Власник"),
    replace_mode: bool = Form(False),
    file: UploadFile = File(...),
):
    content = await file.read()
    rows = parse_uploaded_catalog(file.filename or "catalog.xlsx", content)
    if not rows:
        raise HTTPException(status_code=400, detail="Не вдалося розпізнати позиції у файлі")
    res = await bulk_upsert_products(user_id, actor_name, rows, replace_mode=replace_mode)
    return {"status": "ok", **res}


@app.get("/api/products/template")
async def api_download_template():
    buf = build_import_template_xlsx()
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=Shablon_Katalog_RestoStock.xlsx"},
    )


@app.post("/api/products/archive")
async def api_archive(req: ArchiveReq):
    await archive_product(req.user_id, req.actor_name, req.product_id)
    return {"status": "ok"}


@app.post("/api/schedules")
async def api_schedule(req: ScheduleReq):
    await save_schedule(
        req.user_id,
        req.actor_name,
        req.schedule_id,
        req.title,
        req.zone_filter,
        req.frequency,
        req.day_label,
        req.time_hhmm,
        req.is_active,
    )
    return {"status": "ok"}


@app.post("/api/sessions/new")
async def api_new_session(req: SessionReq):
    await start_new_session(req.user_id, req.actor_name, req.title)
    return {"status": "ok"}


@app.get("/api/export/xlsx")
async def api_export_xlsx(user_id: int = 1001, full_name: str = "Власник"):
    state = await get_workspace_state(user_id, full_name)
    buf = build_inventory_xlsx(state)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=Inventory_Report.xlsx"},
    )


if __name__ == "__main__":
    port = int(os.getenv("PORT", "8000"))
    uvicorn.run("main:app", host="0.0.0.0", port=port)
