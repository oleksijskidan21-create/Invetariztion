import csv
from io import BytesIO, StringIO
import openpyxl
from openpyxl.styles import Font


def build_inventory_excel(venue_title: str, items: list[dict]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Переоблік"

    headers = ["Зона", "Артикул", "Назва товару", "Од.", "Ціна (грн)", "Облік", "Факт", "Різниця", "Сума різниці (грн)"]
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
                item.get("zone_name", "Кухня / Холодильник"),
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


def _parse_rows_list(raw_rows: list[list]) -> list[dict]:
    parsed = []
    for idx, row in enumerate(raw_rows, start=1):
        if not row or all(c is None or str(c).strip() == "" for c in row):
            continue
        first = str(row[0] or "").strip().lower()
        if idx == 1 and any(k in first for k in ["назва", "артикул", "зона", "name", "sku", "товар"]):
            continue

        # Формат 1 (наш шаблон 6+ колонок): Зона | Артикул | Назва | Од. | Ціна | Облік
        if len(row) >= 6 and row[2]:
            parsed.append(
                {
                    "zone_name": str(row[0] or "Кухня / Холодильник").strip(),
                    "sku": str(row[1] or "").strip(),
                    "name": str(row[2]).strip(),
                    "unit": str(row[3] or "кг").strip(),
                    "price": _to_float(row[4]),
                    "expected_qty": _to_float(row[5]),
                }
            )
        # Формат 2 (Poster / iiko 5 колонок): Артикул | Назва | Од. | Ціна | Облік
        elif len(row) >= 5 and row[1]:
            parsed.append(
                {
                    "zone_name": "Кухня / Холодильник",
                    "sku": str(row[0] or "").strip(),
                    "name": str(row[1]).strip(),
                    "unit": str(row[2] or "кг").strip(),
                    "price": _to_float(row[3]),
                    "expected_qty": _to_float(row[4]),
                }
            )
        # Формат 3 (простий прайс 2–4 колонки): Назва | Од. | Ціна | Облік
        elif len(row) >= 2 and row[0]:
            parsed.append(
                {
                    "zone_name": "Кухня / Холодильник",
                    "sku": "",
                    "name": str(row[0]).strip(),
                    "unit": str(row[1] or "кг").strip(),
                    "price": _to_float(row[2]) if len(row) > 2 else 0.0,
                    "expected_qty": _to_float(row[3]) if len(row) > 3 else 0.0,
                }
            )
    return parsed


def _to_float(val) -> float:
    if val is None:
        return 0.0
    s = str(val).replace(",", ".").replace(" ", "").strip()
    try:
        return float(s)
    except ValueError:
        return 0.0


def parse_inventory_file(file_bytes: bytes, filename: str) -> list[dict]:
    fname = (filename or "").lower()
    if fname.endswith(".csv"):
        for enc in ("utf-8-sig", "cp1251", "latin-1"):
            try:
                text = file_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            text = file_bytes.decode("utf-8", errors="ignore")

        sample = text[:2048]
        delimiter = ";" if sample.count(";") > sample.count(",") else ","
        reader = csv.reader(StringIO(text), delimiter=delimiter)
        return _parse_rows_list(list(reader))

    wb = openpyxl.load_workbook(BytesIO(file_bytes), data_only=True)
    ws = wb.active
    return _parse_rows_list([list(r) for r in ws.iter_rows(values_only=True)])
