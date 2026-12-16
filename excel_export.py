from io import BytesIO
from datetime import datetime
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side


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
