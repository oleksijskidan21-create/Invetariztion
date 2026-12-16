import aiosqlite
from datetime import datetime, timezone

DB_PATH = "restaurant_inventory.db"


async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript("""
        CREATE TABLE IF NOT EXISTS restaurants (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            invite_code TEXT UNIQUE NOT NULL,
            plan TEXT DEFAULT 'trial',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            restaurant_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            full_name TEXT,
            role TEXT NOT NULL DEFAULT 'staff',
            joined_at TEXT NOT NULL,
            UNIQUE(restaurant_id, user_id)
        );

        CREATE TABLE IF NOT EXISTS zones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            restaurant_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            sort_order INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            restaurant_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            zone_filter TEXT DEFAULT 'ALL',
            frequency TEXT NOT NULL,
            day_label TEXT NOT NULL,
            time_hhmm TEXT DEFAULT '22:00',
            is_active INTEGER DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            restaurant_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            zone TEXT NOT NULL,
            unit TEXT NOT NULL,
            expected_qty REAL NOT NULL DEFAULT 0,
            unit_price REAL NOT NULL DEFAULT 0,
            is_archived INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS inventory_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            restaurant_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            status TEXT DEFAULT 'open',
            started_by INTEGER NOT NULL,
            started_at TEXT NOT NULL,
            closed_at TEXT
        );

        CREATE TABLE IF NOT EXISTS inventory_counts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            actual_qty REAL NOT NULL,
            formula_note TEXT DEFAULT '',
            updated_by_name TEXT,
            updated_at TEXT NOT NULL,
            UNIQUE(session_id, product_id)
        );

        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            restaurant_id INTEGER NOT NULL,
            actor_name TEXT NOT NULL,
            action_text TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """)
        await db.commit()


async def seed_demo_restaurant(user_id: int, full_name: str):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT restaurant_id FROM members WHERE user_id = ? LIMIT 1", (user_id,))
        row = await cur.fetchone()
        if row:
            return row["restaurant_id"]

        now = datetime.now(timezone.utc).isoformat()
        invite_code = f"REST-{user_id}"
        cur = await db.execute(
            "INSERT INTO restaurants (owner_id, name, invite_code, plan, created_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, "Ресторан «Смак & Вогонь»", invite_code, "pro", now),
        )
        rest_id = cur.lastrowid

        await db.execute(
            "INSERT INTO members (restaurant_id, user_id, full_name, role, joined_at) VALUES (?, ?, ?, 'owner', ?)",
            (rest_id, user_id, full_name or "Власник", now),
        )

        zones = ["Холодильник 1", "Сухий склад", "Барна стійка", "М'ясний цех"]
        for idx, z in enumerate(zones):
            await db.execute(
                "INSERT INTO zones (restaurant_id, name, sort_order) VALUES (?, ?, ?)",
                (rest_id, z, idx),
            )

        schedules = [
            ("Бар — щоденне закриття зміни", "Барна стійка", "daily", "Щодня", "23:00", 1),
            ("Кухня — тижневий переоблік", "Холодильник 1", "weekly", "Щонеділі", "21:30", 1),
            ("Загальний склад — місячний акт", "ALL", "monthly", "1-го числа місяця", "10:00", 1),
        ]
        await db.executemany(
            """INSERT INTO schedules (restaurant_id, title, zone_filter, frequency, day_label, time_hhmm, is_active)
            VALUES (?, ?, ?, ?, ?, ?, ?)""",
            [(rest_id, *s) for s in schedules],
        )

        products = [
            ("Лосось охолоджений філе", "Холодильник 1", "кг", 8.5, 680.0),
            ("Вершки кулінарні 33%", "Холодильник 1", "л", 12.0, 145.0),
            ("Сир Моцарела розсільна", "Холодильник 1", "кг", 6.0, 310.0),
            ("Борошно пшеничне в/ґ", "Сухий склад", "кг", 25.0, 24.0),
            ("Олія оливкова Extra Virgin", "Сухий склад", "л", 9.0, 420.0),
            ("Кава зернова Арабіка 100%", "Барна стійка", "кг", 5.5, 790.0),
            ("Сироп Карамель 1л", "Барна стійка", "пляш.", 4.0, 260.0),
            ("Вирізка яловича", "М'ясний цех", "кг", 10.0, 540.0),
        ]
        await db.executemany(
            """INSERT INTO products (restaurant_id, name, zone, unit, expected_qty, unit_price)
            VALUES (?, ?, ?, ?, ?, ?)""",
            [(rest_id, *p) for p in products],
        )

        cur_sess = await db.execute(
            "INSERT INTO inventory_sessions (restaurant_id, title, status, started_by, started_at) VALUES (?, ?, 'open', ?, ?)",
            (rest_id, "Поточний переоблік", user_id, now),
        )
        sess_id = cur_sess.lastrowid

        cur_p = await db.execute("SELECT id FROM products WHERE restaurant_id = ? LIMIT 3", (rest_id,))
        sample_prods = await cur_p.fetchall()
        sample_vals = [
            (sample_prods[0]["id"], 8.1, "9.3 - 1.2 тара"),
            (sample_prods[1]["id"], 12.0, "2 ящ × 6"),
            (sample_prods[2]["id"], 6.4, ""),
        ]
        for pid, qty, note in sample_vals:
            await db.execute(
                """INSERT INTO inventory_counts (session_id, product_id, actual_qty, formula_note, updated_by_name, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)""",
                (sess_id, pid, qty, note, full_name or "Шеф-кухар", now),
            )

        await db.execute(
            "INSERT INTO audit_logs (restaurant_id, actor_name, action_text, created_at) VALUES (?, ?, ?, ?)",
            (rest_id, full_name or "Система", "Створено робочий простір закладу та стартовий каталог", now),
        )
        await db.commit()
        return rest_id


async def join_restaurant_by_code(user_id: int, full_name: str, code: str):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM restaurants WHERE invite_code = ?", (code.strip().upper(),))
        rest = await cur.fetchone()
        if not rest:
            return None
        now = datetime.now(timezone.utc).isoformat()
        await db.execute(
            """INSERT OR IGNORE INTO members (restaurant_id, user_id, full_name, role, joined_at)
            VALUES (?, ?, ?, 'staff', ?)""",
            (rest["id"], user_id, full_name or "Працівник", now),
        )
        await db.execute(
            "INSERT INTO audit_logs (restaurant_id, actor_name, action_text, created_at) VALUES (?, ?, ?, ?)",
            (rest["id"], full_name or "Працівник", "Приєднався до команди закладу", now),
        )
        await db.commit()
        return dict(rest)


async def get_workspace_state(user_id: int, full_name: str = "Користувач"):
    rest_id = await seed_demo_restaurant(user_id, full_name)
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        rest = dict(await (await db.execute("SELECT * FROM restaurants WHERE id = ?", (rest_id,))).fetchone())
        member = dict(
            await (
                await db.execute("SELECT * FROM members WHERE restaurant_id = ? AND user_id = ?", (rest_id, user_id))
            ).fetchone()
        )
        zones = [dict(r) for r in await (await db.execute("SELECT * FROM zones WHERE restaurant_id = ? ORDER BY sort_order", (rest_id,))).fetchall()]
        schedules = [dict(r) for r in await (await db.execute("SELECT * FROM schedules WHERE restaurant_id = ? ORDER BY id", (rest_id,))).fetchall()]
        products = [dict(r) for r in await (await db.execute("SELECT * FROM products WHERE restaurant_id = ? AND is_archived = 0 ORDER BY zone, name", (rest_id,))).fetchall()]

        sess_row = await (
            await db.execute("SELECT * FROM inventory_sessions WHERE restaurant_id = ? AND status = 'open' ORDER BY id DESC LIMIT 1", (rest_id,))
        ).fetchone()
        if not sess_row:
            now = datetime.now(timezone.utc).isoformat()
            cur_s = await db.execute(
                "INSERT INTO inventory_sessions (restaurant_id, title, status, started_by, started_at) VALUES (?, ?, 'open', ?, ?)",
                (rest_id, "Поточний переоблік", user_id, now),
            )
            await db.commit()
            sess_row = await (await db.execute("SELECT * FROM inventory_sessions WHERE id = ?", (cur_s.lastrowid,))).fetchone()
        session = dict(sess_row)

        counts_rows = await (
            await db.execute("SELECT * FROM inventory_counts WHERE session_id = ?", (session["id"],))
        ).fetchall()
        counts_map = {r["product_id"]: dict(r) for r in counts_rows}

        logs = [
            dict(r)
            for r in await (
                await db.execute("SELECT * FROM audit_logs WHERE restaurant_id = ? ORDER BY id DESC LIMIT 20", (rest_id,))
            ).fetchall()
        ]

    items = []
    total_diff_uah = 0.0
    for p in products:
        cnt = counts_map.get(p["id"])
        actual = cnt["actual_qty"] if cnt else None
        diff_qty = round((actual - p["expected_qty"]), 3) if actual is not None else 0.0
        diff_uah = round(diff_qty * p["unit_price"], 2) if actual is not None else 0.0
        if actual is not None:
            total_diff_uah += diff_uah
        items.append({
            **p,
            "actual_qty": actual,
            "formula_note": cnt["formula_note"] if cnt else "",
            "updated_by_name": cnt["updated_by_name"] if cnt else "",
            "diff_qty": diff_qty,
            "diff_uah": diff_uah,
        })

    return {
        "restaurant": rest,
        "member": member,
        "zones": zones,
        "schedules": schedules,
        "session": session,
        "items": items,
        "total_diff_uah": round(total_diff_uah, 2),
        "logs": logs,
    }


async def save_count(user_id: int, actor_name: str, product_id: int, actual_qty: float, formula_note: str = ""):
    state = await get_workspace_state(user_id, actor_name)
    rest_id = state["restaurant"]["id"]
    sess_id = state["session"]["id"]
    now = datetime.now(timezone.utc).isoformat()

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        prod = await (await db.execute("SELECT name, unit FROM products WHERE id = ?", (product_id,))).fetchone()
        await db.execute(
            """INSERT INTO inventory_counts (session_id, product_id, actual_qty, formula_note, updated_by_name, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id, product_id) DO UPDATE SET
              actual_qty = excluded.actual_qty,
              formula_note = excluded.formula_note,
              updated_by_name = excluded.updated_by_name,
              updated_at = excluded.updated_at""",
            (sess_id, product_id, actual_qty, formula_note, actor_name, now),
        )
        if prod:
            await db.execute(
                "INSERT INTO audit_logs (restaurant_id, actor_name, action_text, created_at) VALUES (?, ?, ?, ?)",
                (rest_id, actor_name, f"Оновлено «{prod['name']}»: {actual_qty} {prod['unit']}", now),
            )
        await db.commit()


async def add_product(user_id: int, actor_name: str, name: str, zone: str, unit: str, expected_qty: float, unit_price: float):
    state = await get_workspace_state(user_id, actor_name)
    rest_id = state["restaurant"]["id"]
    now = datetime.now(timezone.utc).isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO products (restaurant_id, name, zone, unit, expected_qty, unit_price) VALUES (?, ?, ?, ?, ?, ?)",
            (rest_id, name.strip(), zone.strip(), unit.strip(), expected_qty, unit_price),
        )
        await db.execute(
            "INSERT INTO audit_logs (restaurant_id, actor_name, action_text, created_at) VALUES (?, ?, ?, ?)",
            (rest_id, actor_name, f"Додано позицію «{name}» ({zone})", now),
        )
        await db.commit()


async def bulk_upsert_products(user_id: int, actor_name: str, rows: list[dict], replace_mode: bool = False):
    """
    Масовий імпорт/оновлення позицій каталогу з Excel/CSV.
    rows: [{"name": str, "zone": str, "unit": str, "expected_qty": float, "unit_price": float}, ...]
    """
    state = await get_workspace_state(user_id, actor_name)
    rest_id = state["restaurant"]["id"]
    now = datetime.now(timezone.utc).isoformat()
    added = 0
    updated = 0

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        if replace_mode:
            await db.execute("UPDATE products SET is_archived = 1 WHERE restaurant_id = ?", (rest_id,))

        existing_zones = {
            r["name"].lower(): r["name"]
            for r in await (await db.execute("SELECT name FROM zones WHERE restaurant_id = ?", (rest_id,))).fetchall()
        }
        next_sort = len(existing_zones)

        for r in rows:
            name = str(r.get("name", "")).strip()
            if not name:
                continue
            zone_raw = str(r.get("zone", "")).strip() or "Загальний склад"
            unit = str(r.get("unit", "")).strip() or "кг"
            expected_qty = float(r.get("expected_qty", 0) or 0)
            unit_price = float(r.get("unit_price", 0) or 0)

            # Додаємо нову зону зберігання, якщо її ще немає в закладі
            if zone_raw.lower() not in existing_zones:
                await db.execute(
                    "INSERT INTO zones (restaurant_id, name, sort_order) VALUES (?, ?, ?)",
                    (rest_id, zone_raw, next_sort),
                )
                existing_zones[zone_raw.lower()] = zone_raw
                next_sort += 1
            zone_clean = existing_zones[zone_raw.lower()]

            cur = await db.execute(
                "SELECT id FROM products WHERE restaurant_id = ? AND LOWER(name) = LOWER(?) AND is_archived = 0 LIMIT 1",
                (rest_id, name),
            )
            found = await cur.fetchone()
            if found:
                await db.execute(
                    """UPDATE products SET zone = ?, unit = ?, expected_qty = ?, unit_price = ?
                    WHERE id = ?""",
                    (zone_clean, unit, expected_qty, unit_price, found["id"]),
                )
                updated += 1
            else:
                await db.execute(
                    """INSERT INTO products (restaurant_id, name, zone, unit, expected_qty, unit_price)
                    VALUES (?, ?, ?, ?, ?, ?)""",
                    (rest_id, name, zone_clean, unit, expected_qty, unit_price),
                )
                added += 1

        await db.execute(
            "INSERT INTO audit_logs (restaurant_id, actor_name, action_text, created_at) VALUES (?, ?, ?, ?)",
            (rest_id, actor_name, f"Імпорт із Excel: додано {added}, оновлено {updated} позицій", now),
        )
        await db.commit()

    return {"added": added, "updated": updated}


async def update_product(user_id: int, actor_name: str, product_id: int, name: str, zone: str, unit: str, expected_qty: float, unit_price: float):
    state = await get_workspace_state(user_id, actor_name)
    rest_id = state["restaurant"]["id"]
    now = datetime.now(timezone.utc).isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """UPDATE products SET name = ?, zone = ?, unit = ?, expected_qty = ?, unit_price = ?
            WHERE id = ? AND restaurant_id = ?""",
            (name.strip(), zone.strip(), unit.strip(), expected_qty, unit_price, product_id, rest_id),
        )
        await db.execute(
            "INSERT INTO audit_logs (restaurant_id, actor_name, action_text, created_at) VALUES (?, ?, ?, ?)",
            (rest_id, actor_name, f"Відредаговано «{name}» (норма: {expected_qty} {unit})", now),
        )
        await db.commit()


async def archive_product(user_id: int, actor_name: str, product_id: int):
    state = await get_workspace_state(user_id, actor_name)
    rest_id = state["restaurant"]["id"]
    now = datetime.now(timezone.utc).isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE products SET is_archived = 1 WHERE id = ? AND restaurant_id = ?", (product_id, rest_id))
        await db.execute(
            "INSERT INTO audit_logs (restaurant_id, actor_name, action_text, created_at) VALUES (?, ?, ?, ?)",
            (rest_id, actor_name, f"Архівовано товар ID #{product_id}", now),
        )
        await db.commit()


async def save_schedule(user_id: int, actor_name: str, schedule_id: int | None, title: str, zone_filter: str, frequency: str, day_label: str, time_hhmm: str, is_active: int):
    state = await get_workspace_state(user_id, actor_name)
    rest_id = state["restaurant"]["id"]
    now = datetime.now(timezone.utc).isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        if schedule_id:
            await db.execute(
                """UPDATE schedules SET title = ?, zone_filter = ?, frequency = ?, day_label = ?, time_hhmm = ?, is_active = ?
                WHERE id = ? AND restaurant_id = ?""",
                (title, zone_filter, frequency, day_label, time_hhmm, is_active, schedule_id, rest_id),
            )
        else:
            await db.execute(
                """INSERT INTO schedules (restaurant_id, title, zone_filter, frequency, day_label, time_hhmm, is_active)
                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (rest_id, title, zone_filter, frequency, day_label, time_hhmm, is_active),
            )
        await db.execute(
            "INSERT INTO audit_logs (restaurant_id, actor_name, action_text, created_at) VALUES (?, ?, ?, ?)",
            (rest_id, actor_name, f"Оновлено графік «{title}» ({day_label} о {time_hhmm})", now),
        )
        await db.commit()


async def start_new_session(user_id: int, actor_name: str, title: str):
    state = await get_workspace_state(user_id, actor_name)
    rest_id = state["restaurant"]["id"]
    now = datetime.now(timezone.utc).isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE inventory_sessions SET status = 'closed', closed_at = ? WHERE restaurant_id = ? AND status = 'open'",
            (now, rest_id),
        )
        await db.execute(
            "INSERT INTO inventory_sessions (restaurant_id, title, status, started_by, started_at) VALUES (?, ?, 'open', ?, ?)",
            (rest_id, title.strip() or "Новий переоблік", user_id, now),
        )
        await db.execute(
            "INSERT INTO audit_logs (restaurant_id, actor_name, action_text, created_at) VALUES (?, ?, ?, ?)",
            (rest_id, actor_name, f"Запущено нову сесію: «{title}»", now),
        )
        await db.commit()
