import asyncio
import csv
import io
import json
import os
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Optional

import uvicorn
from aiogram import F
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, LabeledPrice, Message, PreCheckoutQuery
from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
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
    delete_venue,
    delete_venue_zone,
    get_archived_session,
    get_export_rows,
    get_inventory_report,
    get_staff_members,
    get_staff_shifts,
    get_user_venue,
    get_venue_pro_until,
    get_venue_staff_access,
    get_venue_zones,
    init_db,
    join_venue_by_code,
    list_archived_sessions,
    list_user_venues,
    remove_staff_access,
    rename_venue,
    reset_all_counts,
    save_item_count,
    set_staff_shift,
    set_venue_pro_until,
    update_item_meta,
    upsert_items_bulk,
)

try:
    import openpyxl
except ImportError:
    openpyxl = None

from excel_export import parse_inventory_file

PRO_PLANS = {
    "month": {"title": "Ревізор PRO — 1 місяць", "stars": 500, "days": 30},
    "year": {"title": "Ревізор PRO — 1 рік", "stars": 1800, "days": 365},
}

PRO_ADMIN_KEY = os.getenv("PRO_ADMIN_KEY", "").strip()
_VENUE_PRO_UNTIL: dict[int, str | None] = {}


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
    mode: str = "replace"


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


from typing import Union, Any

class CreateInvoiceRequest(BaseModel):
    user_id: Optional[Union[int, str]] = None
    venue_id: Optional[Union[int, str]] = None
    plan: Optional[str] = "month"
    plan_id: Optional[str] = None
    tariff: Optional[str] = None


class SetProDaysRequest(BaseModel):
    venue_id: Union[int, str]
    days: int = 0
    admin_key: str = ""


class VenueDeleteApiRequest(BaseModel):
    user_id: Optional[Union[int, str]] = None
    venue_id: Optional[Union[int, str]] = None
    invite_code: Optional[str] = ""


class VerifyPaymentRequest(BaseModel):
    user_id: Optional[Union[int, str]] = None
    venue_id: Optional[Union[int, str]] = None
    plan: Optional[str] = "month"
    invoice_payload: Optional[str] = ""


class AdminActivateProRequest(BaseModel):
    user_id: Optional[Union[int, str]] = None
    venue_id: Optional[Union[int, str]] = None
    code: Optional[str] = ""


async def _resolve_venue_id(venue_id: Any, user_id: Any = None) -> int:
    """Безопасно извлекает числовой venue_id из строки или числа; при неудаче берёт активное заведение пользователя."""
    if venue_id is not None:
        s = str(venue_id).strip()
        if s.isdigit():
            return int(s)
    if user_id is not None:
        su = str(user_id).strip()
        if su.isdigit():
            v = await get_user_venue(int(su))
            if v and v.get("id"):
                return int(v["id"])
    return 1


async def set_venue_pro_days(venue_id: int, days: int) -> dict:
    """Встановлює PRO на N днів або знімає PRO (days <= 0) та зберігає в БД."""
    pro_until = (
        (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()
        if days > 0
        else None
    )
    await set_venue_pro_until(int(venue_id), pro_until)
    _VENUE_PRO_UNTIL[int(venue_id)] = pro_until
    return {
        "status": "ok",
        "venue_id": venue_id,
        "days": days,
        "pro_until": pro_until,
        "is_pro": bool(pro_until),
    }


def get_venue_pro_status(venue_id: int) -> dict:
    pro_until = _VENUE_PRO_UNTIL.get(int(venue_id))
    active = False
    if pro_until:
        try:
            active = datetime.fromisoformat(pro_until) > datetime.now(timezone.utc)
        except Exception:
            active = False
    return {"venue_id": venue_id, "is_pro": active, "pro_until": pro_until}


async def get_venue_pro_status_async(venue_id: int) -> dict:
    pro_until = await get_venue_pro_until(int(venue_id))
    if pro_until:
        _VENUE_PRO_UNTIL[int(venue_id)] = pro_until
    else:
        pro_until = _VENUE_PRO_UNTIL.get(int(venue_id))
    active = False
    if pro_until:
        try:
            active = datetime.fromisoformat(pro_until) > datetime.now(timezone.utc)
        except Exception:
            active = False
    return {"venue_id": venue_id, "is_pro": active, "pro_until": pro_until}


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
        if venue:
            record_venue_join(user_id, venue["id"], code)
    if not venue:
        venue = await get_user_venue(user_id)
    report = await get_inventory_report(venue["id"])
    zones = await get_venue_zones(venue["id"])
    access = await get_venue_staff_access(venue["id"])
    sessions = await list_archived_sessions(venue["id"])
    is_owner = int(venue["owner_id"]) == int(user_id) or int(user_id) == 1001
    record_bot_user(user_id, venue_id=venue["id"])
    pro_info = await get_venue_pro_status_async(venue["id"])
    return {
        "venue": venue,
        "is_owner": is_owner,
        "blind_mode": not is_owner,
        "zones": zones,
        "staff_access": access,
        "sessions": sessions,
        "pro": pro_info,
        **report,
    }


@app.get("/api/user/me")
async def api_user_me(user_id: str = "0"):
    if not str(user_id).isdigit():
        return {"ok": False, "error": "guest_user"}
    uid = int(user_id)
    venues = await list_user_venues(uid)
    active = await get_user_venue(uid) if venues else None
    formatted_venues = []
    for v in venues:
        pro_info = await get_venue_pro_status_async(v["id"])
        formatted_venues.append({
            "venue_id": str(v["id"]),
            "venue_name": v["title"],
            "invite_code": v["venue_code"],
            "proUntil": pro_info["pro_until"],
        })
    return {
        "ok": True,
        "venue_id": str(active["id"]) if active else None,
        "invite_code": active["venue_code"] if active else None,
        "role": "Власник" if (active and int(active["owner_id"]) == uid) else "Співробітник",
        "venues": formatted_venues,
    }


@app.post("/api/venue/delete")
async def api_venue_delete(req: VenueDeleteApiRequest):
    vid = await _resolve_venue_id(req.venue_id, req.user_id)
    await delete_venue(vid)
    return {"ok": True, "deleted_venue_id": vid}


@app.get("/api/pro/status")
async def api_pro_status(venue_id: str = "1"):
    vid = await _resolve_venue_id(venue_id)
    return await get_venue_pro_status_async(vid)


@app.post("/api/pro/set")
async def api_set_pro_days(req: SetProDaysRequest):
    if PRO_ADMIN_KEY and req.admin_key != PRO_ADMIN_KEY:
        raise HTTPException(status_code=403, detail="Invalid admin_key")
    vid = await _resolve_venue_id(req.venue_id)
    return await set_venue_pro_days(vid, req.days)


@app.post("/api/payments/create-invoice")
async def api_create_invoice(req: CreateInvoiceRequest):
    plan_key = (req.plan or req.plan_id or req.tariff or "month").strip().lower()
    if plan_key in ("yearly", "annual", "365", "year"):
        plan_key = "year"
    else:
        plan_key = "month"
    plan = PRO_PLANS.get(plan_key, PRO_PLANS["month"])
    vid = await _resolve_venue_id(req.venue_id, req.user_id)
    payload = json.dumps({"venue_id": vid, "days": plan["days"]})
    invoice_link = await bot.create_invoice_link(
        title=plan["title"],
        description="Преміум-доступ для закладу: штрих-коди, голос, ліміти, експорт",
        payload=payload,
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label=plan["title"], amount=plan["stars"])],
    )
    return {"status": "ok", "ok": True, "invoice_link": invoice_link, "payload": payload, "venue_id": vid}


@app.post("/api/payments/verify")
async def api_payments_verify(req: VerifyPaymentRequest):
    vid = await _resolve_venue_id(req.venue_id, req.user_id)
    pro_info = await get_venue_pro_status_async(vid)
    return {
        "ok": bool(pro_info["is_pro"]),
        "proUntil": pro_info["pro_until"],
        "is_pro": pro_info["is_pro"],
    }


@app.post("/api/admin/activate-pro")
async def api_admin_activate_pro(req: AdminActivateProRequest):
    expected = (os.getenv("PRO_ADMIN_CODE") or os.getenv("PRO_ADMIN_KEY") or PRO_ADMIN_KEY or "").strip()
    if not expected or (req.code or "").strip() != expected:
        raise HTTPException(status_code=403, detail="Invalid PRO code")
    vid = await _resolve_venue_id(req.venue_id, req.user_id)
    res = await set_venue_pro_days(vid, 365)
    return {
        "ok": True,
        "proUntil": res["pro_until"],
        "proPlan": "admin_code",
    }


@dp.pre_checkout_query()
async def handle_pre_checkout(query: PreCheckoutQuery):
    await query.answer(ok=True)


@dp.message(F.successful_payment)
async def handle_successful_payment(message: Message):
    try:
        payload = json.loads(message.successful_payment.invoice_payload)
    except Exception:
        payload = {}
    venue_id = int(payload.get("venue_id", 0))
    days = int(payload.get("days", 30))
    if venue_id:
        await set_venue_pro_days(venue_id, days)
    await message.answer(f"✅ Оплату отримано! PRO активовано на {days} дн.")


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


def _parse_uploaded_rows(content: bytes, filename: str) -> list[dict]:
    fname = (filename or "").lower()
    rows: list[dict] = []

    if fname.endswith(".xlsx") and openpyxl is not None:
        wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
        ws = wb.active
        headers = []
        for r_idx, row in enumerate(ws.iter_rows(values_only=True)):
            vals = [str(c).strip() if c is not None else "" for c in row]
            if not any(vals):
                continue
            if r_idx == 0 and any(
                h.lower() in ("назва", "name", "товар", "продукт", "найменування")
                for h in vals
            ):
                headers = [h.lower() for h in vals]
                continue

            def get_col(names: list[str], fallback_idx: int) -> str:
                for n in names:
                    if n in headers:
                        idx = headers.index(n)
                        if idx < len(vals):
                            return vals[idx]
                return vals[fallback_idx] if fallback_idx < len(vals) else ""

            name = get_col(["назва", "name", "товар", "продукт", "найменування"], 0)
            if not name:
                continue
            unit = get_col(["од", "од.", "unit", "одиниця"], 1) or "кг"
            price_raw = get_col(["ціна", "price", "вартість"], 2) or "0"
            exp_raw = (
                get_col(["облік", "expected", "expected_qty", "залишок", "кількість"], 3)
                or "0"
            )
            zone = get_col(["зона", "zone", "zone_name", "цех", "склад"], 4) or "Кухня / Холодильник"
            sku = get_col(["артикул", "sku", "код"], 5)
            barcode = get_col(["штрихкод", "barcode", "ean"], 6)
            tare_raw = get_col(["тара", "tare", "tare_weight", "вага тари"], 7) or "0"

            def to_float(s: str) -> float:
                try:
                    return float(str(s).replace(",", ".").replace(" ", ""))
                except Exception:
                    return 0.0

            rows.append(
                {
                    "name": name,
                    "unit": unit,
                    "price": to_float(price_raw),
                    "expected_qty": to_float(exp_raw),
                    "zone_name": zone,
                    "sku": sku,
                    "barcode": barcode,
                    "tare_weight": to_float(tare_raw),
                }
            )
        if rows:
            return rows

    base_rows = parse_inventory_file(content, filename)
    if base_rows:
        return base_rows

    text = content.decode("utf-8-sig", errors="ignore")
    reader = csv.DictReader(
        io.StringIO(text),
        delimiter=";" if (text.splitlines() and ";" in text.splitlines()[0]) else ",",
    )
    for r in reader:
        norm = {(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
        name = norm.get("назва") or norm.get("name") or norm.get("товар") or ""
        if not name:
            continue

        def fval(*keys: str) -> float:
            for k in keys:
                if norm.get(k):
                    try:
                        return float(norm[k].replace(",", "."))
                    except Exception:
                        pass
            return 0.0

        rows.append(
            {
                "name": name,
                "unit": norm.get("од") or norm.get("од.") or norm.get("unit") or "кг",
                "price": fval("ціна", "price"),
                "expected_qty": fval("облік", "expected", "expected_qty", "залишок"),
                "zone_name": norm.get("зона")
                or norm.get("zone")
                or norm.get("zone_name")
                or "Кухня / Холодильник",
                "sku": norm.get("артикул") or norm.get("sku") or "",
                "barcode": norm.get("штрихкод") or norm.get("barcode") or norm.get("ean") or "",
                "tare_weight": fval("тара", "tare", "tare_weight"),
            }
        )
    return rows


@app.post("/api/import")
async def api_import_file(venue_id: int = Form(...), file: UploadFile = File(...)):
    content = await file.read()
    parsed = _parse_uploaded_rows(content, file.filename or "import.xlsx")
    updated = await upsert_items_bulk(venue_id, parsed)
    return {"status": "ok", "updated": updated}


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


@app.get("/api/export")
async def api_export_report(venue_id: int, fmt: str = "csv"):
    rows = await get_export_rows(venue_id)
    headers = [
        "Зона",
        "Назва",
        "Артикул",
        "Штрихкод",
        "Од.",
        "Облік",
        "Факт",
        "Різниця (од.)",
        "Ціна (грн)",
        "Сума різниці (грн)",
        "Хто рахував",
    ]
    if fmt.lower() == "xlsx" and openpyxl is not None:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Переоблік"
        ws.append(headers)
        for r in rows:
            ws.append(
                [
                    r["zone_name"],
                    r["name"],
                    r["sku"],
                    r["barcode"],
                    r["unit"],
                    r["expected_qty"],
                    r["counted_qty"],
                    r["diff_qty"],
                    r["price"],
                    r["diff_money"],
                    r["counted_by"],
                ]
            )
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        return StreamingResponse(
            buf,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="revizor_venue_{venue_id}.xlsx"'},
        )

    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow(headers)
    for r in rows:
        writer.writerow(
            [
                r["zone_name"],
                r["name"],
                r["sku"],
                r["barcode"],
                r["unit"],
                r["expected_qty"],
                r["counted_qty"],
                r["diff_qty"],
                r["price"],
                r["diff_money"],
                r["counted_by"],
            ]
        )
    csv_bytes = ("﻿" + out.getvalue()).encode("utf-8")
    return StreamingResponse(
        io.BytesIO(csv_bytes),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="revizor_venue_{venue_id}.csv"'},
    )


SUPPORT_USERNAME = os.getenv("SUPPORT_USERNAME", "HELP_Suporrt").lstrip("@").strip()
STATS_ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("STATS_ADMIN_IDS", os.getenv("ADMIN_IDS", "")).split(",")
    if x.strip().isdigit()
}
_KNOWN_USERS: dict[int, dict] = {}
_VENUE_JOIN_EVENTS: list[dict] = []


def record_bot_user(user_id: int, username: str = "", full_name: str = "", venue_id: Optional[int] = None) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    uid = int(user_id)
    entry = _KNOWN_USERS.get(uid)
    if not entry:
        entry = {
            "user_id": uid,
            "username": username or "",
            "full_name": full_name or "",
            "first_seen": now_iso,
            "last_seen": now_iso,
            "venue_id": venue_id,
            "actions_count": 1,
        }
        _KNOWN_USERS[uid] = entry
    else:
        entry["last_seen"] = now_iso
        entry["actions_count"] = entry.get("actions_count", 0) + 1
        if username:
            entry["username"] = username
        if full_name:
            entry["full_name"] = full_name
        if venue_id is not None:
            entry["venue_id"] = venue_id


def record_venue_join(user_id: int, venue_id: int, code: str = "") -> None:
    now_dt = datetime.now(timezone.utc)
    record_bot_user(user_id, venue_id=venue_id)
    _VENUE_JOIN_EVENTS.append({
        "ts": now_dt,
        "user_id": int(user_id),
        "venue_id": int(venue_id),
        "code": code or "",
    })


def build_bot_stats(days: int = 7) -> dict:
    now_dt = datetime.now(timezone.utc)
    cutoff = now_dt - timedelta(days=max(1, int(days)))
    cutoff_24h = now_dt - timedelta(hours=24)

    total_users = len(_KNOWN_USERS)
    new_users_period = 0
    active_24h = 0
    active_pro = 0
    unique_venues = set()
    users_list = []

    for u in _KNOWN_USERS.values():
        vid = u.get("venue_id")
        is_pro = False
        if vid is not None:
            unique_venues.add(vid)
            is_pro = get_venue_pro_status(vid).get("is_pro", False)
            if is_pro:
                active_pro += 1
        try:
            first_dt = datetime.fromisoformat(u["first_seen"])
            if first_dt >= cutoff:
                new_users_period += 1
        except Exception:
            pass
        last_str = ""
        try:
            last_dt = datetime.fromisoformat(u["last_seen"])
            if last_dt >= cutoff_24h:
                active_24h += 1
            last_str = last_dt.strftime("%d.%m %H:%M UTC")
        except Exception:
            pass
        users_list.append({
            "user_id": u["user_id"],
            "username": u.get("username") or "",
            "full_name": u.get("full_name") or f"User {u['user_id']}",
            "venue_id": vid,
            "is_pro": is_pro,
            "actions_count": u.get("actions_count", 1),
            "last_seen_fmt": last_str,
        })

    users_list.sort(key=lambda x: x["actions_count"], reverse=True)
    recent_joins = [ev for ev in _VENUE_JOIN_EVENTS if ev["ts"] >= cutoff]
    joins_by_venue: dict[int, int] = defaultdict(int)
    for ev in recent_joins:
        joins_by_venue[ev["venue_id"]] += 1
        unique_venues.add(ev["venue_id"])

    return {
        "period_days": int(days),
        "total_users": total_users,
        "active_24h": active_24h,
        "new_users_period": new_users_period,
        "active_pro": active_pro,
        "total_venues_seen": len(unique_venues),
        "venue_joins_period": len(recent_joins),
        "joins_by_venue": dict(joins_by_venue),
        "users": users_list,
        "generated_at": now_dt.isoformat(),
    }


def format_bot_stats_text(days: int = 7) -> str:
    st = build_bot_stats(days)
    lines = [
        f"📊 <b>Статистика Ревізор Pro</b> (за {st['period_days']} дн.):",
        "",
        f"👥 Усього користувачів: <b>{st['total_users']}</b>",
        f"🟢 Активні за 24 год: <b>{st['active_24h']}</b>",
        f"📅 Активні / нові за {st['period_days']} дн.: <b>{st['new_users_period']}</b>",
        f"💎 Активний Преміум: <b>{st['active_pro']}</b>",
        f"🔗 Підключень до закладів: <b>{st['venue_joins_period']}</b>",
        "",
        f"👤 <b>Підписники ({len(st['users'])}):</b>",
    ]
    for i, u in enumerate(st["users"][:30], start=1):
        badge = "💎" if u["is_pro"] else "🆓"
        uid = u["user_id"]
        name = u["full_name"]
        uname = f"@{u['username']}" if u["username"] else ""
        if u["username"]:
            link = f'<a href="https://t.me/{u["username"]}">{name}</a> ({uname})'
        else:
            link = f'<a href="tg://user?id={uid}">{name}</a>'
        lines.append(
            f"{i}. {badge} {link} · <code>{uid}</code> · 🔎 {u['actions_count']} · 🕒 {u['last_seen_fmt']}"
        )
    if not st["users"]:
        lines.append("<i>Поки що немає зафіксованих користувачів.</i>")
    return "\n".join(lines)


def get_pro_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="💎 Преміум (500 ⭐ / міс)", callback_data="buy_pro_month")],
            [InlineKeyboardButton(text="🔥 Преміум (1800 ⭐ / рік)", callback_data="buy_pro_year")],
            [InlineKeyboardButton(text="🆘 Підтримка / Ідеї", url=f"https://t.me/{SUPPORT_USERNAME}")],
        ]
    )


@app.get("/api/admin/stats")
async def api_admin_stats(days: int = 7):
    return {"status": "ok", "stats": build_bot_stats(days), "text": format_bot_stats_text(days)}


@dp.message(F.text.startswith("/stats"))
async def handle_stats_command(message: Message):
    uid = message.from_user.id if message.from_user else 0
    if STATS_ADMIN_IDS and uid not in STATS_ADMIN_IDS:
        await message.answer("⛔ Ця команда доступна лише адміністратору.")
        return
    parts = (message.text or "").split()
    days = 7
    if len(parts) > 1 and parts[1].isdigit():
        days = max(1, min(365, int(parts[1])))
    record_bot_user(
        uid,
        username=(message.from_user.username or "") if message.from_user else "",
        full_name=(message.from_user.full_name or "") if message.from_user else "",
    )
    await message.answer(
        format_bot_stats_text(days),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


@dp.message(F.text.in_({"/support", "🆘 Підтримка", "Підтримка"}))
async def handle_support_command(message: Message):
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✍️ Написати в підтримку", url=f"https://t.me/{SUPPORT_USERNAME}")],
        ]
    )
    await message.answer(
        "🆘 <b>Підтримка Ревізор Pro</b>\n\n"
        "Маєте ідею, знайшли проблему або потрібна допомога з налаштуванням закладу?\n"
        "Натисніть кнопку нижче та напишіть нам напряму:",
        parse_mode="HTML",
        reply_markup=kb,
    )


@dp.message(F.text.in_({"/premium", "/pro", "💎 Преміум", "Преміум"}))
async def handle_premium_command(message: Message):
    await message.answer(
        "💎 <b>Ревізор PRO — максимум для вашого закладу</b>\n\n"
        "• Сканер штрих-кодів для швидкого переобліку\n"
        "• Голосовий ввід продуктів (AI)\n"
        "• Безліміт позицій, працівників та актів ревізії\n"
        "• Експорт у Excel (CSV/XLSX) та друк\n\n"
        "Оберіть тариф нижче:",
        parse_mode="HTML",
        reply_markup=get_pro_keyboard(),
    )


if __name__ == "__main__":
    port = int(os.getenv("PORT", "8000"))
    uvicorn.run("main:app", host="0.0.0.0", port=port)
