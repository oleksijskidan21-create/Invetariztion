import csv
from io import BytesIO, StringIO
from datetime import datetime
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side


def build_import_template_xlsx() -> BytesIO:
    """Генерує готовий Excel-шаблон для швидкого завантаження каталогу ресторану."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Каталог_імпорт"

    headers = ["Найменування", "Зона зберігання", "Од. вим.", "Облік (План)", "Ціна за од. (грн)"]
    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")

    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 24

    examples = [
        ["Лосось охолоджений філе", "Холодильник 1", "кг", 8.5, 680],
        ["Вершки кулінарні 33%", "Холодильник 1", "л", 12.0, 145],
        ["Борошно пшеничне в/ґ", "Сухий склад", "кг", 25.0, 24],
        ["Кава зернова Арабіка", "Барна стійка", "кг", 5.5, 790],
        ["Віскі Jameson 0.7л", "Барна стійка", "пляш.", 3.0, 820],
    ]
    for row in examples:
        ws.append(row)

    widths = [32, 22, 12, 16, 18]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _to_float(val) -> float:
    if val is None:
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).replace(",", ".").replace(" ", "").strip()
    try:
        return float(s)
    except ValueError:
        return 0.0


def parse_uploaded_catalog(filename: str, file_bytes: bytes) -> list[dict]:
    """
    Розумний парсер Excel (.xlsx) та CSV: автоматично розпізнає колонки
    навіть із вивантажень Poster / iiko / 1C.
    """
    raw_rows = []
    lower_name = filename.lower()

    if lower_name.endswith(".csv"):
        text = None
        for enc in ("utf-8-sig", "cp1251", "utf-8"):
            try:
                text = file_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            text = file_bytes.decode("utf-8", errors="ignore")
        dialect = csv.Sniffer().sniff(text[:2048], delimiters=";,\t")
        reader = csv.reader(StringIO(text), dialect)
        raw_rows = list(reader)
    else:
        wb = openpyxl.load_workbook(BytesIO(file_bytes), data_only=True)
        ws = wb.active
        raw_rows = [list(r) for r in ws.iter_rows(values_only=True)]

    if not raw_rows:
        return []

    # Шукаємо рядок заголовків (перші 5 рядків)
    col_map = {"name": 0, "zone": 1, "unit": 2, "expected_qty": 3, "unit_price": 4}
    start_row = 0

    for idx, r in enumerate(raw_rows[:5]):
        cells = [str(c).lower().strip() if c is not None else "" for c in r]
        if any(k in " ".join(cells) for k in ("найменування", "назва", "товар", "інгредієнт", "наименование", "name")):
            start_row = idx + 1
            for c_idx, c_text in enumerate(cells):
                if any(w in c_text for w in ("найменування", "назва", "товар", "інгредієнт", "наименование", "name")):
                    col_map["name"] = c_idx
                elif any(w in c_text for w in ("зона", "склад", "цех", "категор", "zone", "category")):
                    col_map["zone"] = c_idx
                elif any(w in c_text for w in ("од", "ед", "unit", "вимір")):
                    col_map["unit"] = c_idx
                elif any(w in c_text for w in ("облік", "план", "залишок", "остаток", "к-ть", "кількість", "qty", "expected")):
                    col_map["expected_qty"] = c_idx
                elif any(w in c_text for w in ("ціна", "цена", "вартість", "собівартість", "price", "cost")):
                    col_map["unit_price"] = c_idx
            break

    parsed = []
    for r in raw_rows[start_row:]:
        if not r or col_map["name"] >= len(r):
            continue
        name = str(r[col_map["name"]] or "").strip()
        if not name or name.lower() in ("разом", "итого", "total", "всього"):
            continue

        zone = str(r[col_map["zone"]] or "").strip() if col_map["zone"] < len(r) else "Загальний склад"
        unit = str(r[col_map["unit"]] or "").strip() if col_map["unit"] < len(r) else "кг"
        expected_qty = _to_float(r[col_map["expected_qty"]]) if col_map["expected_qty"] < len(r) else 0.0
        unit_price = _to_float(r[col_map["unit_price"]]) if col_map["unit_price"] < len(r) else 0.0

        parsed.append({
            "name": name,
            "zone": zone or "Загальний склад",
            "unit": unit or "кг",
            "expected_qty": expected_qty,
            "unit_price": unit_price,
        })

    return parsed


def build_inventory_xlsx(state: dict) -> BytesIO:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Акт інвентаризації"

    rest_name = state["restaurant"]["name"]
    sess_title = state["session"]["title"]
    date_str = datetime.now().strftime("%d.%m.%Y %H:%M")

    ws.merge_cells("A1:H1")
    ws["A1"] = f"{rest_name} — {sess_title} ({date_str})"
    ws["A1"].font = Font(size=14, bold=True, color="1E293B")
    ws["A1"].alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 28

    headers = [
        "№",
        "Найменування товару",
        "Зона зберігання",
        "Од. вим.",
        "Облік (План)",
        "Факт",
        "Різниця (к-ть)",
        "Різниця (грн)",
    ]
    header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")
    thin = Side(style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    ws.append([])
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=3, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border
    ws.row_dimensions[3].height = 24

    red_fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
    green_fill = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")

    for idx, item in enumerate(state["items"], start=1):
        actual = item["actual_qty"] if item["actual_qty"] is not None else 0.0
        row_idx = idx + 3
        ws.append([
            idx,
            item["name"],
            item["zone"],
            item["unit"],
            item["expected_qty"],
            actual,
            f"=F{row_idx}-E{row_idx}",
            f"=G{row_idx}*{item['unit_price']}",
        ])
        for c in range(1, 9):
            cell = ws.cell(row=row_idx, column=c)
            cell.border = border
            if c in (5, 6, 7):
                cell.number_format = "0.00"
            elif c == 8:
                cell.number_format = "#,##0.00"
        diff_val = actual - item["expected_qty"]
        if diff_val < -0.001:
            ws.cell(row=row_idx, column=7).fill = red_fill
            ws.cell(row=row_idx, column=8).fill = red_fill
        elif diff_val > 0.001:
            ws.cell(row=row_idx, column=7).fill = green_fill
            ws.cell(row=row_idx, column=8).fill = green_fill

    last_row = len(state["items"]) + 3
    total_row = last_row + 1
    ws.cell(row=total_row, column=2, value="РАЗОМ РОЗБІЖНІСТЬ (ГРН):").font = Font(bold=True)
    tot_cell = ws.cell(row=total_row, column=8, value=f"=SUM(H4:H{last_row})")
    tot_cell.font = Font(bold=True)
    tot_cell.number_format = "#,##0.00"

    widths = [6, 32, 20, 10, 14, 14, 16, 16]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf
