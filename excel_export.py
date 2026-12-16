from io import BytesIO
import openpyxl
from openpyxl.styles import Font


def build_inventory_excel(venue_title: str, items: list[dict]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Переоблік"

    headers = ["Артикул", "Назва товару", "Од.", "Ціна (грн)", "Облік", "Факт", "Різниця", "Сума різниці (грн)"]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)

    for item in items:
        expected = float(item.get("expected_qty") or 0)
        counted = item.get("counted_qty")
        price = float(item.get("price") or 0)
        if counted is not None:
            diff_qty = round(float(counted) - expected, 3)
            diff_money = round(diff_qty * price, 2)
        else:
            diff_qty = ""
            diff_money = ""

        ws.append(
            [
                item.get("sku", ""),
                item.get("name", ""),
                item.get("unit", "кг"),
                price,
                expected,
                counted if counted is not None else "",
                diff_qty,
                diff_money,
            ]
        )

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def parse_inventory_excel(file_bytes: bytes) -> list[dict]:
    wb = openpyxl.load_workbook(BytesIO(file_bytes), data_only=True)
    ws = wb.active
    rows = []
    for idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
        if idx == 1 or not row:
            continue
        if len(row) >= 5 and row[1]:
            rows.append(
                {
                    "sku": str(row[0] or "").strip(),
                    "name": str(row[1]).strip(),
                    "unit": str(row[2] or "кг").strip(),
                    "price": float(row[3] or 0),
                    "expected_qty": float(row[4] or 0),
                }
            )
        elif len(row) >= 2 and row[0]:
            rows.append(
                {
                    "sku": "",
                    "name": str(row[0]).strip(),
                    "unit": str(row[1] or "кг").strip(),
                    "price": float(row[2] or 0) if len(row) > 2 else 0,
                    "expected_qty": float(row[3] or 0) if len(row) > 3 else 0,
                }
            )
    return rows
