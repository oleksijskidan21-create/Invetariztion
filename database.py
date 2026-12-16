import random
import string
from datetime import datetime, timezone
import aiosqlite

DB_PATH = "revizor_kitchen.db"


def _gen_venue_code() -> str:
    digits = "".join(random.choices(string.digits, k=10))
    return f"REST-{digits}"


def _seed_items_for(venue_id: int) -> list[tuple]:
    return [
        (venue_id, "FISH-01", "Лосось охолоджений філе", "кг", 680.0, 2.50, 2.10, "Кухар"),
        (venue_id, "MEAT-01", "Яловичина вирізка", "кг", 420.0, 4.00, 4.00, "Кухар"),
        (venue_id, "DAIRY-01", "Сир Моцарела", "кг", 260.0, 3.00, 3.00, "Кухар"),
        (venue_id, "VEG-01", "Томати рожеві", "кг", 95.0, 5.00, None, ""),
        (venue_id, "OIL-01", "Олія оливкова Extra Virgin", "л", 390.0, 3.00, None, ""),
        (venue_id, "BAR-01", "Кава зернова Arabica", "кг", 640.0, 4.00, None, ""),
        (venue_id, "BAR-02", "Молоко 2.5%", "л", 42.0, 12.00, None, ""),
        (venue_id, "GROC-01", "Борошно пшеничне в/ґ", "кг", 24.0, 10.00, None, ""),
    ]


async def init_db() -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript(
            """
            CREATE TABLE IF NOT EXISTS venues (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                venue_type TEXT DEFAULT 'Ресторан',
                venue_code TEXT UNIQUE NOT NULL,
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
                joined_at TEXT NOT NULL,
                PRIMARY KEY (user_id, venue_id)
            );

            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                venue_id INTEGER NOT NULL,
                sku TEXT DEFAULT '',
                name TEXT NOT NULL,
                unit TEXT DEFAULT 'кг',
                price REAL DEFAULT 0,
                expected_qty REAL DEFAULT 0,
                counted_qty REAL DEFAULT NULL,
                counted_by TEXT DEFAULT ''
            );
            """
        )
        # Міграція колонки venue_type для існуючих баз
        cur = await db.execute("PRAGMA table_info(venues)")
        cols = [r[1] for r in await cur.fetchall()]
        if "venue_type" not in cols:
            await db.execute("ALTER TABLE venues ADD COLUMN venue_type TEXT DEFAULT 'Ресторан'")
        await db.commit()


async def create_venue(owner_id: int, title: str, venue_type: str = "Ресторан") -> dict:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        now = datetime.now(timezone.utc).isoformat()
        code = _gen_venue_code()
        cur = await db.execute(
            "INSERT INTO venues (owner_id, title, venue_type, venue_code, created_at) VALUES (?, ?, ?, ?, ?)",
            (owner_id, title.strip(), venue_type.strip(), code, now),
        )
        venue_id = cur.lastrowid
        await db.executemany(
            """
            INSERT INTO items (venue_id, sku, name, unit, price, expected_qty, counted_qty, counted_by)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            _seed_items_for(venue_id),
        )
        await db.execute(
            """
            INSERT INTO user_active_venue (user_id, venue_id, is_staff)
            VALUES (?, ?, 0)
            ON CONFLICT(user_id) DO UPDATE SET venue_id=excluded.venue_id, is_staff=0
            """,
            (owner_id, venue_id),
        )
        await db.commit()
        cur = await db.execute("SELECT * FROM venues WHERE id = ?", (venue_id,))
        return dict(await cur.fetchone())


async def get_or_create_venue(owner_id: int, default_title: str = "Ресторан «Смак & Вогонь»") -> dict:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM venues WHERE owner_id = ? ORDER BY id ASC LIMIT 1", (owner_id,))
        row = await cur.fetchone()
        if row:
            return dict(row)
    return await create_venue(owner_id, default_title, "Ресторан")


async def list_user_venues(user_id: int) -> list[dict]:
    await get_or_create_venue(user_id)
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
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
        return [dict(r) for r in await cur.fetchall()]


async def set_active_venue(user_id: int, venue_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM venues WHERE id = ?", (venue_id,))
        venue = await cur.fetchone()
        if not venue:
            return None
        is_staff = 0 if venue["owner_id"] == user_id else 1
        await db.execute(
            """
            INSERT INTO user_active_venue (user_id, venue_id, is_staff)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET venue_id=excluded.venue_id, is_staff=excluded.is_staff
            """,
            (user_id, venue_id, is_staff),
        )
        await db.commit()
        return dict(venue)


async def rename_venue(venue_id: int, new_title: str) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("UPDATE venues SET title = ? WHERE id = ?", (new_title.strip(), venue_id))
        await db.commit()
        cur = await db.execute("SELECT * FROM venues WHERE id = ?", (venue_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def join_venue_by_code(user_id: int, full_name: str, venue_code: str) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM venues WHERE venue_code = ?", (venue_code.strip(),))
        venue = await cur.fetchone()
        if not venue:
            return None
        now = datetime.now(timezone.utc).isoformat()
        await db.execute(
            """
            INSERT INTO staff_access (user_id, venue_id, full_name, joined_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id, venue_id) DO UPDATE SET full_name=excluded.full_name
            """,
            (user_id, venue["id"], full_name, now),
        )
        is_staff = 0 if venue["owner_id"] == user_id else 1
        await db.execute(
            """
            INSERT INTO user_active_venue (user_id, venue_id, is_staff)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET venue_id=excluded.venue_id, is_staff=excluded.is_staff
            """,
            (user_id, venue["id"], is_staff),
        )
        await db.commit()
        return dict(venue)


async def get_user_venue(user_id: int) -> dict:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            """
            SELECT v.* FROM venues v
            JOIN user_active_venue a ON a.venue_id = v.id
            WHERE a.user_id = ?
            """,
            (user_id,),
        )
        row = await cur.fetchone()
        if row:
            return dict(row)
    venue = await get_or_create_venue(user_id)
    await set_active_venue(user_id, venue["id"])
    return venue


async def get_venue_items(venue_id: int) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM items WHERE venue_id = ? ORDER BY id ASC", (venue_id,))
        return [dict(r) for r in await cur.fetchall()]


async def save_item_count(item_id: int, counted_qty: float, counted_by: str = "Персонал") -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE items SET counted_qty = ?, counted_by = ? WHERE id = ?",
            (counted_qty, counted_by, item_id),
        )
        await db.commit()


async def upsert_items_bulk(venue_id: int, rows: list[dict]) -> int:
    count = 0
    async with aiosqlite.connect(DB_PATH) as db:
        for r in rows:
            name = str(r.get("name", "")).strip()
            if not name:
                continue
            unit = str(r.get("unit", "кг")).strip() or "кг"
            price = float(r.get("price", 0) or 0)
            expected_qty = float(r.get("expected_qty", 0) or 0)
            sku = str(r.get("sku", "")).strip()

            cur = await db.execute(
                "SELECT id FROM items WHERE venue_id = ? AND name = ?",
                (venue_id, name),
            )
            existing = await cur.fetchone()
            if existing:
                await db.execute(
                    "UPDATE items SET sku = ?, unit = ?, price = ?, expected_qty = ? WHERE id = ?",
                    (sku, unit, price, expected_qty, existing[0]),
                )
            else:
                await db.execute(
                    """
                    INSERT INTO items (venue_id, sku, name, unit, price, expected_qty)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (venue_id, sku, name, unit, price, expected_qty),
                )
            count += 1
        await db.commit()
    return count


async def get_inventory_report(venue_id: int) -> dict:
    items = await get_venue_items(venue_id)
    total_count = len(items)
    counted_items = [i for i in items if i["counted_qty"] is not None]
    total_diff_money = 0.0
    shortages = []

    for i in counted_items:
        diff_qty = round(i["counted_qty"] - i["expected_qty"], 3)
        diff_money = round(diff_qty * i["price"], 2)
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
