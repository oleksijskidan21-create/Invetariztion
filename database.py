import json
import os
import random
import string
from datetime import datetime, timezone
import aiosqlite
import asyncpg

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

SQLITE_PATH = "revizor_kitchen.db"
USE_PG = bool(DATABASE_URL)
_pg_pool: asyncpg.Pool | None = None


def _gen_venue_code() -> str:
    digits = "".join(random.choices(string.digits, k=10))
    return f"REST-{digits}"


def _convert_sql(sql: str) -> str:
    if not USE_PG:
        return sql
    out = []
    idx = 1
    for ch in sql:
        if ch == "?":
            out.append(f"${idx}")
            idx += 1
        else:
            out.append(ch)
    return "".join(out)


async def _get_pool() -> asyncpg.Pool:
    global _pg_pool
    if _pg_pool is None:
        _pg_pool = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=5)
    return _pg_pool


async def execute(sql: str, params: tuple = ()) -> None:
    if USE_PG:
        pool = await _get_pool()
        async with pool.acquire() as conn:
            await conn.execute(_convert_sql(sql), *params)
    else:
        async with aiosqlite.connect(SQLITE_PATH) as db:
            await db.execute(sql, params)
            await db.commit()


async def execute_insert(sql: str, params: tuple = ()) -> int:
    if USE_PG:
        pool = await _get_pool()
        async with pool.acquire() as conn:
            q = _convert_sql(sql)
            if "RETURNING" not in q.upper():
                q = q.rstrip().rstrip(";") + " RETURNING id"
            val = await conn.fetchval(q, *params)
            return int(val)
    else:
        async with aiosqlite.connect(SQLITE_PATH) as db:
            cur = await db.execute(sql, params)
            await db.commit()
            return int(cur.lastrowid)


async def fetch_one(sql: str, params: tuple = ()) -> dict | None:
    if USE_PG:
        pool = await _get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(_convert_sql(sql), *params)
            return dict(row) if row else None
    else:
        async with aiosqlite.connect(SQLITE_PATH) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(sql, params)
            row = await cur.fetchone()
            return dict(row) if row else None


async def fetch_all(sql: str, params: tuple = ()) -> list[dict]:
    if USE_PG:
        pool = await _get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(_convert_sql(sql), *params)
            return [dict(r) for r in rows]
    else:
        async with aiosqlite.connect(SQLITE_PATH) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(sql, params)
            rows = await cur.fetchall()
            return [dict(r) for r in rows]


async def init_db() -> None:
    if USE_PG:
        stmts = [
            """CREATE TABLE IF NOT EXISTS venues (
                id SERIAL PRIMARY KEY,
                owner_id BIGINT NOT NULL,
                title TEXT NOT NULL,
                venue_type TEXT DEFAULT 'Ресторан',
                venue_code TEXT UNIQUE NOT NULL,
                is_premium INTEGER DEFAULT 0,
                pro_until TEXT DEFAULT NULL,
                created_at TEXT NOT NULL
            )""",
            """CREATE TABLE IF NOT EXISTS user_active_venue (
                user_id BIGINT PRIMARY KEY,
                venue_id INTEGER NOT NULL,
                is_staff INTEGER DEFAULT 0
            )""",
            """CREATE TABLE IF NOT EXISTS staff_access (
                user_id BIGINT NOT NULL,
                venue_id INTEGER NOT NULL,
                full_name TEXT DEFAULT '',
                role TEXT DEFAULT 'Персонал',
                joined_at TEXT NOT NULL,
                PRIMARY KEY (user_id, venue_id)
            )""",
            """CREATE TABLE IF NOT EXISTS zones (
                id SERIAL PRIMARY KEY,
                venue_id INTEGER NOT NULL,
                name TEXT NOT NULL
            )""",
            """CREATE TABLE IF NOT EXISTS items (
                id SERIAL PRIMARY KEY,
                venue_id INTEGER NOT NULL,
                zone_name TEXT DEFAULT 'Основний склад',
                sku TEXT DEFAULT '',
                barcode TEXT DEFAULT '',
                name TEXT NOT NULL,
                unit TEXT DEFAULT 'кг',
                price DOUBLE PRECISION DEFAULT 0,
                expected_qty DOUBLE PRECISION DEFAULT 0,
                counted_qty DOUBLE PRECISION DEFAULT NULL,
                counted_by TEXT DEFAULT '',
                tare_weight DOUBLE PRECISION DEFAULT 0,
                full_weight DOUBLE PRECISION DEFAULT 0
            )""",
            """CREATE TABLE IF NOT EXISTS inventory_sessions (
                id SERIAL PRIMARY KEY,
                venue_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                closed_at TEXT NOT NULL,
                total_count INTEGER DEFAULT 0,
                counted_count INTEGER DEFAULT 0,
                total_diff_money DOUBLE PRECISION DEFAULT 0,
                snapshot_json TEXT DEFAULT '[]'
            )""",
            """CREATE TABLE IF NOT EXISTS staff_members (
                id SERIAL PRIMARY KEY,
                venue_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                position TEXT DEFAULT 'Кухар'
            )""",
            """CREATE TABLE IF NOT EXISTS staff_shifts (
                id SERIAL PRIMARY KEY,
                venue_id INTEGER NOT NULL,
                staff_id INTEGER NOT NULL,
                work_date TEXT NOT NULL,
                status TEXT DEFAULT 'work',
                UNIQUE (staff_id, work_date)
            )""",
            "ALTER TABLE items ADD COLUMN IF NOT EXISTS barcode TEXT DEFAULT ''",
            "ALTER TABLE items ADD COLUMN IF NOT EXISTS tare_weight DOUBLE PRECISION DEFAULT 0",
            "ALTER TABLE items ADD COLUMN IF NOT EXISTS full_weight DOUBLE PRECISION DEFAULT 0",
            "ALTER TABLE venues ADD COLUMN IF NOT EXISTS pro_until TEXT DEFAULT NULL",
        ]
        for s in stmts:
            await execute(s)
    else:
        async with aiosqlite.connect(SQLITE_PATH) as db:
            await db.executescript(
                """
                CREATE TABLE IF NOT EXISTS venues (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    owner_id INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    venue_type TEXT DEFAULT 'Ресторан',
                    venue_code TEXT UNIQUE NOT NULL,
                    is_premium INTEGER DEFAULT 0,
                    pro_until TEXT DEFAULT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS user_active_venue (
                    user_id INTEGER PRIMARY KEY,
                    venue_id INTEGER NOT NULL,
                    is_staff INTEGER DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS staff_access (
                    user_id INTEGER NOT NULL,
                    venue_id INTEGER NOT NULL,
                    full_name TEXT DEFAULT '',
                    role TEXT DEFAULT 'Персонал',
                    joined_at TEXT NOT NULL,
                    PRIMARY KEY (user_id, venue_id)
                );
                CREATE TABLE IF NOT EXISTS zones (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    venue_id INTEGER NOT NULL,
                    name TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    venue_id INTEGER NOT NULL,
                    zone_name TEXT DEFAULT 'Основний склад',
                    sku TEXT DEFAULT '',
                    barcode TEXT DEFAULT '',
                    name TEXT NOT NULL,
                    unit TEXT DEFAULT 'кг',
                    price REAL DEFAULT 0,
                    expected_qty REAL DEFAULT 0,
                    counted_qty REAL DEFAULT NULL,
                    counted_by TEXT DEFAULT '',
                    tare_weight REAL DEFAULT 0,
                    full_weight REAL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS inventory_sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    venue_id INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    closed_at TEXT NOT NULL,
                    total_count INTEGER DEFAULT 0,
                    counted_count INTEGER DEFAULT 0,
                    total_diff_money REAL DEFAULT 0,
                    snapshot_json TEXT DEFAULT '[]'
                );
                CREATE TABLE IF NOT EXISTS staff_members (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    venue_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    position TEXT DEFAULT 'Кухар'
                );
                CREATE TABLE IF NOT EXISTS staff_shifts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    venue_id INTEGER NOT NULL,
                    staff_id INTEGER NOT NULL,
                    work_date TEXT NOT NULL,
                    status TEXT DEFAULT 'work',
                    UNIQUE (staff_id, work_date)
                );
                """
            )
            cur = await db.execute("PRAGMA table_info(items)")
            cols = {row[1] for row in await cur.fetchall()}
            if "barcode" not in cols:
                await db.execute("ALTER TABLE items ADD COLUMN barcode TEXT DEFAULT ''")
            if "tare_weight" not in cols:
                await db.execute("ALTER TABLE items ADD COLUMN tare_weight REAL DEFAULT 0")
            if "full_weight" not in cols:
                await db.execute("ALTER TABLE items ADD COLUMN full_weight REAL DEFAULT 0")
            cur_v = await db.execute("PRAGMA table_info(venues)")
            cols_v = {row[1] for row in await cur_v.fetchall()}
            if "pro_until" not in cols_v:
                await db.execute("ALTER TABLE venues ADD COLUMN pro_until TEXT DEFAULT NULL")
            await db.commit()


async def create_venue(owner_id: int, title: str, venue_type: str = "Ресторан") -> dict:
    now = datetime.now(timezone.utc).isoformat()
    code = _gen_venue_code()
    venue_id = await execute_insert(
        "INSERT INTO venues (owner_id, title, venue_type, venue_code, is_premium, created_at) VALUES (?, ?, ?, ?, 0, ?)",
        (owner_id, title.strip(), venue_type.strip(), code, now),
    )
    for z in ["Кухня / Холодильник", "Бар", "Сухий склад"]:
        await execute("INSERT INTO zones (venue_id, name) VALUES (?, ?)", (venue_id, z))

    await set_active_venue(owner_id, venue_id)
    return await fetch_one("SELECT * FROM venues WHERE id = ?", (venue_id,))


async def get_or_create_venue(owner_id: int, default_title: str = "Мій заклад") -> dict:
    row = await fetch_one("SELECT * FROM venues WHERE owner_id = ? ORDER BY id ASC LIMIT 1", (owner_id,))
    if row:
        return row
    return await create_venue(owner_id, default_title, "Ресторан")


async def list_user_venues(user_id: int) -> list[dict]:
    return await fetch_all(
        """
        SELECT DISTINCT v.*,
               CASE WHEN v.owner_id = ? THEN 0 ELSE 1 END AS is_staff
        FROM venues v
        LEFT JOIN staff_access s ON s.venue_id = v.id
        WHERE v.owner_id = ? OR s.user_id = ?
        ORDER BY v.id ASC
        """,
        (user_id, user_id, user_id),
    )


async def set_active_venue(user_id: int, venue_id: int) -> dict | None:
    venue = await fetch_one("SELECT * FROM venues WHERE id = ?", (venue_id,))
    if not venue:
        return None
    is_staff = 0 if venue["owner_id"] == user_id else 1
    existing = await fetch_one("SELECT user_id FROM user_active_venue WHERE user_id = ?", (user_id,))
    if existing:
        await execute(
            "UPDATE user_active_venue SET venue_id = ?, is_staff = ? WHERE user_id = ?",
            (venue_id, is_staff, user_id),
        )
    else:
        await execute(
            "INSERT INTO user_active_venue (user_id, venue_id, is_staff) VALUES (?, ?, ?)",
            (user_id, venue_id, is_staff),
        )
    return venue


async def rename_venue(venue_id: int, new_title: str) -> dict | None:
    await execute("UPDATE venues SET title = ? WHERE id = ?", (new_title.strip(), venue_id))
    return await fetch_one("SELECT * FROM venues WHERE id = ?", (venue_id,))


async def delete_venue(venue_id: int) -> None:
    """Повністю видаляє заклад і всі пов'язані з ним дані з БД."""
    await execute("DELETE FROM user_active_venue WHERE venue_id = ?", (venue_id,))
    await execute("DELETE FROM staff_access WHERE venue_id = ?", (venue_id,))
    await execute("DELETE FROM zones WHERE venue_id = ?", (venue_id,))
    await execute("DELETE FROM items WHERE venue_id = ?", (venue_id,))
    await execute("DELETE FROM inventory_sessions WHERE venue_id = ?", (venue_id,))
    await execute("DELETE FROM staff_shifts WHERE venue_id = ?", (venue_id,))
    await execute("DELETE FROM staff_members WHERE venue_id = ?", (venue_id,))
    await execute("DELETE FROM venues WHERE id = ?", (venue_id,))


async def set_venue_pro_until(venue_id: int, pro_until: str | None) -> None:
    """Зберігає дату закінчення PRO-підписки прямо в таблицю venues."""
    await execute(
        "UPDATE venues SET pro_until = ?, is_premium = ? WHERE id = ?",
        (pro_until, 1 if pro_until else 0, venue_id),
    )


async def get_venue_pro_until(venue_id: int) -> str | None:
    """Читає дату закінчення PRO-підписки з таблиці venues."""
    row = await fetch_one("SELECT pro_until FROM venues WHERE id = ?", (venue_id,))
    return row.get("pro_until") if row else None


async def join_venue_by_code(user_id: int, full_name: str, venue_code: str) -> dict | None:
    venue = await fetch_one("SELECT * FROM venues WHERE venue_code = ?", (venue_code.strip(),))
    if not venue:
        return None
    now = datetime.now(timezone.utc).isoformat()
    exists = await fetch_one(
        "SELECT user_id FROM staff_access WHERE user_id = ? AND venue_id = ?",
        (user_id, venue["id"]),
    )
    if exists:
        await execute(
            "UPDATE staff_access SET full_name = ? WHERE user_id = ? AND venue_id = ?",
            (full_name, user_id, venue["id"]),
        )
    else:
        await execute(
            "INSERT INTO staff_access (user_id, venue_id, full_name, role, joined_at) VALUES (?, ?, ?, 'Персонал', ?)",
            (user_id, venue["id"], full_name, now),
        )
    await set_active_venue(user_id, venue["id"])
    return venue


async def get_user_venue(user_id: int) -> dict | None:
    row = await fetch_one(
        """
        SELECT v.* FROM venues v
        JOIN user_active_venue a ON a.venue_id = v.id
        WHERE a.user_id = ?
        """,
        (user_id,),
    )
    if row:
        return row
    venues = await list_user_venues(user_id)
    if venues:
        await set_active_venue(user_id, venues[0]["id"])
        return venues[0]
    venue = await get_or_create_venue(user_id)
    await set_active_venue(user_id, venue["id"])
    return venue


async def get_venue_zones(venue_id: int) -> list[dict]:
    zones = await fetch_all("SELECT * FROM zones WHERE venue_id = ? ORDER BY id ASC", (venue_id,))
    if not zones:
        for z in ["Кухня / Холодильник", "Бар", "Сухий склад"]:
            await execute("INSERT INTO zones (venue_id, name) VALUES (?, ?)", (venue_id, z))
        zones = await fetch_all("SELECT * FROM zones WHERE venue_id = ? ORDER BY id ASC", (venue_id,))
    return zones


async def add_venue_zone(venue_id: int, name: str) -> None:
    clean = name.strip()
    if not clean:
        return
    exists = await fetch_one("SELECT id FROM zones WHERE venue_id = ? AND name = ?", (venue_id, clean))
    if not exists:
        await execute("INSERT INTO zones (venue_id, name) VALUES (?, ?)", (venue_id, clean))


async def delete_venue_zone(venue_id: int, zone_id: int) -> None:
    await execute("DELETE FROM zones WHERE venue_id = ? AND id = ?", (venue_id, zone_id))


async def get_venue_staff_access(venue_id: int) -> list[dict]:
    return await fetch_all("SELECT * FROM staff_access WHERE venue_id = ? ORDER BY joined_at ASC", (venue_id,))


async def remove_staff_access(venue_id: int, user_id: int) -> None:
    await execute("DELETE FROM staff_access WHERE venue_id = ? AND user_id = ?", (venue_id, user_id))


async def get_venue_items(venue_id: int) -> list[dict]:
    return await fetch_all("SELECT * FROM items WHERE venue_id = ? ORDER BY zone_name ASC, id ASC", (venue_id,))


async def add_or_update_item(
    venue_id: int,
    name: str,
    unit: str = "кг",
    price: float = 0,
    expected_qty: float = 0,
    zone_name: str = "Кухня / Холодильник",
    sku: str = "",
    barcode: str = "",
    tare_weight: float = 0,
    full_weight: float = 0,
) -> int:
    clean_name = name.strip()
    existing = await fetch_one(
        "SELECT id FROM items WHERE venue_id = ? AND LOWER(name) = LOWER(?)",
        (venue_id, clean_name),
    )
    if existing:
        await execute(
            """UPDATE items SET zone_name = ?, sku = ?, barcode = ?, unit = ?, price = ?,
               expected_qty = ?, tare_weight = ?, full_weight = ? WHERE id = ?""",
            (zone_name, sku, barcode.strip(), unit, price, expected_qty, tare_weight, full_weight, existing["id"]),
        )
        return existing["id"]
    return await execute_insert(
        """INSERT INTO items (venue_id, zone_name, sku, barcode, name, unit, price, expected_qty, tare_weight, full_weight)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (venue_id, zone_name, sku, barcode.strip(), clean_name, unit, price, expected_qty, tare_weight, full_weight),
    )


async def update_item_meta(
    item_id: int,
    barcode: str = "",
    tare_weight: float = 0,
    full_weight: float = 0,
) -> None:
    await execute(
        "UPDATE items SET barcode = ?, tare_weight = ?, full_weight = ? WHERE id = ?",
        (barcode.strip(), tare_weight, full_weight, item_id),
    )


async def delete_item(venue_id: int, item_id: int) -> None:
    await execute("DELETE FROM items WHERE venue_id = ? AND id = ?", (venue_id, item_id))


async def clear_item_count(item_id: int) -> None:
    await execute("UPDATE items SET counted_qty = NULL, counted_by = '' WHERE id = ?", (item_id,))


async def reset_all_counts(venue_id: int) -> None:
    await execute("UPDATE items SET counted_qty = NULL, counted_by = '' WHERE venue_id = ?", (venue_id,))


async def save_item_count(
    item_id: int,
    counted_qty: float,
    counted_by: str = "Персонал",
    mode: str = "replace",
) -> float:
    final_qty = round(float(counted_qty), 3)
    if mode == "add":
        row = await fetch_one("SELECT counted_qty FROM items WHERE id = ?", (item_id,))
        prev = float(row["counted_qty"]) if (row and row["counted_qty"] is not None) else 0.0
        final_qty = round(prev + final_qty, 3)
    await execute(
        "UPDATE items SET counted_qty = ?, counted_by = ? WHERE id = ?",
        (final_qty, counted_by, item_id),
    )
    return final_qty


async def upsert_items_bulk(venue_id: int, rows: list[dict]) -> int:
    count = 0
    for r in rows:
        name = str(r.get("name", "")).strip()
        if not name:
            continue
        unit = str(r.get("unit", "кг")).strip() or "кг"
        price = float(r.get("price", 0) or 0)
        expected_qty = float(r.get("expected_qty", 0) or 0)
        sku = str(r.get("sku", "")).strip()
        barcode = str(r.get("barcode", "")).strip()
        tare_weight = float(r.get("tare_weight", 0) or 0)
        full_weight = float(r.get("full_weight", 0) or 0)
        zone_name = str(r.get("zone_name", "Кухня / Холодильник")).strip() or "Кухня / Холодильник"
        await add_or_update_item(
            venue_id, name, unit, price, expected_qty, zone_name, sku, barcode, tare_weight, full_weight
        )
        count += 1
    return count


async def apply_ai_counts(venue_id: int, recognized: list[dict], counted_by: str = "AI Асистент") -> list[dict]:
    items = await get_venue_items(venue_id)
    applied = []
    for entry in recognized:
        q_name = str(entry.get("name", "")).strip().lower()
        qty = entry.get("qty")
        unit = str(entry.get("unit", "кг")).strip() or "кг"
        if not q_name or qty is None:
            continue
        qty_val = float(qty)

        matched = None
        for it in items:
            it_name = it["name"].lower()
            if q_name == it_name or q_name in it_name or it_name in q_name:
                matched = it
                break

        if matched:
            await save_item_count(matched["id"], qty_val, counted_by, mode="replace")
            applied.append({"name": matched["name"], "qty": qty_val, "unit": matched["unit"], "created": False})
        else:
            new_id = await add_or_update_item(venue_id, entry["name"].strip(), unit, 0.0, 0.0)
            await save_item_count(new_id, qty_val, counted_by, mode="replace")
            applied.append({"name": entry["name"].strip(), "qty": qty_val, "unit": unit, "created": True})
    return applied


async def get_inventory_report(venue_id: int) -> dict:
    items = await get_venue_items(venue_id)
    total_count = len(items)
    counted_items = [i for i in items if i["counted_qty"] is not None]
    total_diff_money = 0.0
    shortages = []

    for i in counted_items:
        diff_qty = round(float(i["counted_qty"]) - float(i["expected_qty"]), 3)
        diff_money = round(diff_qty * float(i["price"]), 2)
        total_diff_money += diff_money
        if diff_qty < 0:
            shortages.append(
                {
                    "name": i["name"],
                    "unit": i["unit"],
                    "diff_qty": diff_qty,
                    "diff_money": diff_money,
                }
            )

    shortages.sort(key=lambda x: x["diff_money"])
    return {
        "total_count": total_count,
        "counted_count": len(counted_items),
        "total_diff_money": round(total_diff_money, 2),
        "shortages": shortages,
        "items": items,
    }


async def archive_current_session(venue_id: int, title: str = "", reset_counts: bool = True) -> dict:
    report = await get_inventory_report(venue_id)
    now = datetime.now(timezone.utc).isoformat()
    sess_title = title.strip() or f"Ревізія {datetime.now().strftime('%d.%m.%Y %H:%M')}"
    snapshot = [
        {
            "name": it["name"],
            "zone_name": it["zone_name"],
            "unit": it["unit"],
            "price": it["price"],
            "expected_qty": it["expected_qty"],
            "counted_qty": it["counted_qty"],
            "counted_by": it.get("counted_by", ""),
        }
        for it in report["items"]
        if it["counted_qty"] is not None
    ]
    sess_id = await execute_insert(
        """INSERT INTO inventory_sessions
           (venue_id, title, closed_at, total_count, counted_count, total_diff_money, snapshot_json)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            venue_id,
            sess_title,
            now,
            report["total_count"],
            report["counted_count"],
            report["total_diff_money"],
            json.dumps(snapshot, ensure_ascii=False),
        ),
    )
    if reset_counts:
        await reset_all_counts(venue_id)
    return await fetch_one("SELECT * FROM inventory_sessions WHERE id = ?", (sess_id,))


async def list_archived_sessions(venue_id: int) -> list[dict]:
    return await fetch_all(
        """SELECT id, venue_id, title, closed_at, total_count, counted_count, total_diff_money
           FROM inventory_sessions WHERE venue_id = ? ORDER BY id DESC LIMIT 30""",
        (venue_id,),
    )


async def get_archived_session(venue_id: int, session_id: int) -> dict | None:
    row = await fetch_one(
        "SELECT * FROM inventory_sessions WHERE venue_id = ? AND id = ?",
        (venue_id, session_id),
    )
    if not row:
        return None
    try:
        row["snapshot"] = json.loads(row.get("snapshot_json") or "[]")
    except Exception:
        row["snapshot"] = []
    return row


async def get_staff_members(venue_id: int) -> list[dict]:
    return await fetch_all("SELECT * FROM staff_members WHERE venue_id = ? ORDER BY id ASC", (venue_id,))


async def add_staff_member(venue_id: int, name: str, position: str = "Кухар") -> int:
    return await execute_insert(
        "INSERT INTO staff_members (venue_id, name, position) VALUES (?, ?, ?)",
        (venue_id, name.strip(), position.strip() or "Кухар"),
    )


async def delete_staff_member(venue_id: int, staff_id: int) -> None:
    await execute("DELETE FROM staff_shifts WHERE venue_id = ? AND staff_id = ?", (venue_id, staff_id))
    await execute("DELETE FROM staff_members WHERE venue_id = ? AND id = ?", (venue_id, staff_id))


async def get_staff_shifts(venue_id: int, month_prefix: str) -> list[dict]:
    return await fetch_all(
        "SELECT * FROM staff_shifts WHERE venue_id = ? AND work_date LIKE ?",
        (venue_id, f"{month_prefix}%"),
    )


async def set_staff_shift(venue_id: int, staff_id: int, work_date: str, status: str) -> None:
    if status == "clear":
        await execute(
            "DELETE FROM staff_shifts WHERE venue_id = ? AND staff_id = ? AND work_date = ?",
            (venue_id, staff_id, work_date),
        )
        return
    existing = await fetch_one(
        "SELECT id FROM staff_shifts WHERE staff_id = ? AND work_date = ?",
        (staff_id, work_date),
    )
    if existing:
        await execute(
            "UPDATE staff_shifts SET status = ? WHERE id = ?",
            (status, existing["id"]),
        )
    else:
        await execute(
            "INSERT INTO staff_shifts (venue_id, staff_id, work_date, status) VALUES (?, ?, ?, ?)",
            (venue_id, staff_id, work_date, status),
        )


async def get_export_rows(venue_id: int) -> list[dict]:
    items = await get_venue_items(venue_id)
    rows = []
    for it in items:
        expected = float(it.get("expected_qty") or 0)
        counted_raw = it.get("counted_qty")
        counted = float(counted_raw) if counted_raw is not None else 0.0
        diff_qty = round(counted - expected, 3) if counted_raw is not None else 0.0
        price = float(it.get("price") or 0)
        diff_money = round(diff_qty * price, 2) if counted_raw is not None else 0.0
        rows.append({
            "zone_name": it.get("zone_name") or "",
            "name": it.get("name") or "",
            "sku": it.get("sku") or "",
            "barcode": it.get("barcode") or "",
            "unit": it.get("unit") or "кг",
            "expected_qty": expected,
            "counted_qty": "" if counted_raw is None else counted,
            "diff_qty": "" if counted_raw is None else diff_qty,
            "price": price,
            "diff_money": "" if counted_raw is None else diff_money,
            "counted_by": it.get("counted_by") or "",
        })
    return rows
