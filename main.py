import asyncio
import os
from contextlib import asynccontextmanager
from typing import Optional

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

load_dotenv()

from bot import bot, dp
from database import (
    get_inventory_report,
    get_user_venue,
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

FALLBACK_HTML = """<!DOCTYPE html>
<html lang="uk">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Ревізор Pro — Інвентаризація</title>
  <script src="https://telegram.org/js/telegram-web-app.js"></script>
  <style>
    body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #11161d; color: #f3f6fa; padding: 14px; }
    .header { background: #1b222c; padding: 14px; border-radius: 14px; margin-bottom: 12px; }
    .header h2 { margin: 0 0 4px; font-size: 18px; }
    .sub { color: #9aa7b8; font-size: 13px; }
    .item { background: #1b222c; border-radius: 12px; padding: 12px; margin-bottom: 10px; display: flex; justify-content: space-between; align-items: center; gap: 10px; }
    .item-title { font-weight: 700; font-size: 15px; }
    .item-meta { font-size: 12px; color: #9aa7b8; margin-top: 3px; }
    .controls { display: flex; align-items: center; gap: 6px; }
    input { width: 78px; padding: 8px; border-radius: 8px; border: 1px solid #334155; background: #0f141a; color: #fff; font-size: 14px; text-align: right; }
    button { padding: 8px 12px; border-radius: 8px; border: none; background: #22c55e; color: #052e16; font-weight: 700; cursor: pointer; }
  </style>
</head>
<body>
  <div class="header">
    <h2 id="venueTitle">Завантаження...</h2>
    <div class="sub" id="progressInfo">Переоблік складу та кухні</div>
  </div>
  <div id="itemsList"></div>
  <script>
    const tg = window.Telegram?.WebApp;
    if (tg) { tg.ready(); tg.expand(); }
    const params = new URLSearchParams(window.location.search);
    const userId = tg?.initDataUnsafe?.user?.id || 1001;
    const code = params.get("code") || "";

    async function loadInventory() {
      const res = await fetch(`/api/inventory?user_id=${userId}&code=${encodeURIComponent(code)}`);
      const data = await res.json();
      document.getElementById("venueTitle").textContent = data.venue.title;
      document.getElementById("progressInfo").textContent =
        `Пораховано: ${data.counted_count} з ${data.total_count}` +
        (data.blind_mode ? " • Сліпий режим" : ` • Баланс: ${data.total_diff_money} грн`);

      const list = document.getElementById("itemsList");
      list.innerHTML = "";
      data.items.forEach(item => {
        const div = document.createElement("div");
        div.className = "item";
        const expectedText = data.blind_mode ? "" : `Облік: ${item.expected_qty} ${item.unit} • `;
        div.innerHTML = `
          <div>
            <div class="item-title">${item.name}</div>
            <div class="item-meta">${expectedText}Од.: ${item.unit}</div>
          </div>
          <div class="controls">
            <input type="number" step="0.01" id="qty_${item.id}" value="${item.counted_qty ?? ""}" placeholder="Факт" />
            <button onclick="saveCount(${item.id})">OK</button>
          </div>
        `;
        list.appendChild(div);
      });
    }

    async function saveCount(itemId) {
      const val = parseFloat(document.getElementById(`qty_${itemId}`).value);
      if (isNaN(val)) return;
      await fetch("/api/count", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ item_id: itemId, counted_qty: val })
      });
      loadInventory();
    }

    loadInventory();
  </script>
</body>
</html>"""


class CountRequest(BaseModel):
    item_id: int
    counted_qty: float
    counted_by: str = "Персонал"


@app.get("/")
async def index():
    if os.path.exists("static/index.html"):
        return FileResponse("static/index.html")
    if os.path.exists("index.html"):
        return FileResponse("index.html")
    return HTMLResponse(FALLBACK_HTML)


@app.get("/api/inventory")
async def api_inventory(user_id: int = 1001, code: Optional[str] = None):
    venue = None
    if code:
        venue = await join_venue_by_code(user_id, "MiniApp User", code)
    if not venue:
        venue = await get_user_venue(user_id)
    report = await get_inventory_report(venue["id"])
    return {"venue": venue, "blind_mode": bool(code and venue["owner_id"] != user_id), **report}


@app.post("/api/count")
async def api_count(req: CountRequest):
    await save_item_count(req.item_id, req.counted_qty, req.counted_by)
    return {"status": "ok"}


if __name__ == "__main__":
    port = int(os.getenv("PORT", "8000"))
    uvicorn.run("main:app", host="0.0.0.0", port=port)
