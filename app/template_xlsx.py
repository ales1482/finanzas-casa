"""Plantilla de Excel para la carga masiva de movimientos."""
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.utils import get_column_letter

GREEN = "2F5D50"
HEAD = PatternFill("solid", fgColor=GREEN)
SOFT = PatternFill("solid", fgColor="E3EFE9")
INPUT = PatternFill("solid", fgColor="FFF8DC")
WHITE_B = Font(bold=True, color="FFFFFF")
THIN = Border(bottom=Side(style="thin", color="E8E7E3"))
HEADERS = ["Fecha", "Descripción", "Monto (+ gasto / − pago o ingreso)", "Moneda", "Cuenta", "Categoría (opcional)", "Notas"]
WIDTHS = [13, 46, 22, 9, 30, 30, 26]
MONEY = '#,##0.00;[Red]-#,##0.00'


def _header(ws, row):
    for i, (h, w) in enumerate(zip(HEADERS, WIDTHS), start=1):
        c = ws.cell(row, i, h)
        c.fill, c.font = HEAD, WHITE_B
        c.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.row_dimensions[row].height = 32
    ws.freeze_panes = ws.cell(row + 1, 1)


def _lists(wb, accounts, categories):
    ws = wb.create_sheet("Listas")
    ws["A1"], ws["B1"] = "Cuentas", "Categorías"
    for i, a in enumerate(accounts, start=2):
        ws.cell(i, 1, a)
    for i, c in enumerate(categories, start=2):
        ws.cell(i, 2, c)
    ws.sheet_state = "hidden"
    return f"=Listas!$A$2:$A${len(accounts) + 1}", f"=Listas!$B$2:$B${len(categories) + 1}"


def _validations(ws, first, last, acc_ref, cat_ref, acc_col="E", cat_col="F", date_col="A"):
    dv_a = DataValidation(type="list", formula1=acc_ref, allow_blank=True, showErrorMessage=True,
                          errorTitle="Cuenta", error="Elige una cuenta de la lista.")
    dv_c = DataValidation(type="list", formula1=cat_ref, allow_blank=True, showErrorMessage=True,
                          errorTitle="Categoría", error="Elige una categoría de la lista o déjala vacía.")
    ws.add_data_validation(dv_a); ws.add_data_validation(dv_c)
    dv_a.add(f"{acc_col}{first}:{acc_col}{last}")
    dv_c.add(f"{cat_col}{first}:{cat_col}{last}")
    if date_col:
        dv_d = DataValidation(type="date", operator="greaterThan", formula1="DATE(2020,1,1)", allow_blank=True,
                              showErrorMessage=True, errorTitle="Fecha", error="Escribe una fecha válida, ej. 15/01/2027.")
        ws.add_data_validation(dv_d)
        dv_d.add(f"{date_col}{first}:{date_col}{last}")


def add_manual_sheet(wb, acc_ref, cat_ref, rows=500, index=None):
    ws = wb.create_sheet("Carga manual", index)
    ws["A1"] = "Carga manual de movimientos"
    ws["A1"].font = Font(bold=True, size=14, color=GREEN)
    ws["A2"] = ("Una fila por movimiento. Monto en positivo si sale dinero (gasto o pago), en negativo si entra "
                "(ingreso, devolución, pago recibido en la tarjeta). Las cuentas en US$ van en dólares.")
    ws["A2"].font = Font(italic=True, color="6B6B6B")
    _header(ws, 4)
    for r in range(5, 5 + rows):
        ws.cell(r, 1).number_format = "dd/mm/yyyy"
        ws.cell(r, 3).number_format = MONEY
        for c in (1, 2, 3, 5, 6, 7):
            ws.cell(r, c).fill = INPUT if c in (1, 2, 3, 5) else PatternFill()
    _validations(ws, 5, 4 + rows, acc_ref, cat_ref)
    return ws


def add_bank_sheets(wb, acc_ref, cat_ref, mapping, rows=1500, fixed="Fixed data", fixed_first=4):
    """Hoja 'Para la app' que toma lo que ya limpió la macro en 'Fixed data' y le pone fecha real y cuenta."""
    cs = wb.create_sheet("Cuentas", 0)
    cs["A1"] = "¿A qué cuenta de la app corresponde cada etiqueta de la columna E de «Fixed data»?"
    cs["A1"].font = Font(bold=True, size=12, color=GREEN)
    cs["A3"], cs["B3"] = "Etiqueta (columna E)", "Cuenta en la app"
    for c in ("A3", "B3"):
        cs[c].fill, cs[c].font = HEAD, WHITE_B
    cs.column_dimensions["A"].width, cs.column_dimensions["B"].width = 26, 34
    for i, (lab, acc) in enumerate(mapping, start=4):
        cs.cell(i, 1, lab); cs.cell(i, 2, acc)
    for i in range(4, 41):
        cs.cell(i, 1).fill = INPUT; cs.cell(i, 2).fill = INPUT
    dv = DataValidation(type="list", formula1=acc_ref, allow_blank=True)
    cs.add_data_validation(dv); dv.add("B4:B40")
    cs["D3"] = "No importa mayúsculas ni espacios. Si una fila no tiene etiqueta, se usa la cuenta por defecto de la hoja «Para la app»."
    cs["D3"].alignment = Alignment(wrap_text=True, vertical="top"); cs.column_dimensions["D"].width = 50

    ws = wb.create_sheet("Para la app", 0)
    ws["A1"] = "Movimientos listos para subir a la app"
    ws["A1"].font = Font(bold=True, size=14, color=GREEN)
    ws["A2"], ws["C2"], ws["D2"] = "Sin etiqueta usar → RD$:", "", "US$:"
    ws["A2"].font = ws["D2"].font = Font(bold=True)
    ws["A2"].alignment = Alignment(horizontal="right")
    ws.merge_cells("A2:B2")
    ws["C2"], ws["E2"] = mapping[0][1] if mapping else "", mapping[1][1] if len(mapping) > 1 else ""
    ws["C2"].fill = ws["E2"].fill = INPUT
    dv2 = DataValidation(type="list", formula1=acc_ref, allow_blank=True)
    ws.add_data_validation(dv2); dv2.add("C2"); dv2.add("E2")
    _header(ws, 4)
    F = f"'{fixed}'!"
    months = '{"Ene","Feb","Mar","Abr","May","Jun","Jul","Ago","Sep","Oct","Nov","Dic"}'
    for i in range(rows):
        r, m = 5 + i, fixed_first + i
        a, b = f"{F}$A{m}", f"{F}$B{m}"
        rest = f'TRIM(MID({a},FIND(",",{a})+1,99))'
        parsed = (f'DATE(VALUE(RIGHT(TRIM({a}),4)),MATCH(LEFT({rest},3),{months},0),'
                  f'VALUE(MID({rest},5,FIND(",",{rest})-5)))')
        ws.cell(r, 1, f'=IF({b}="","",IF(ISNUMBER({a}),{a},IFERROR({parsed},"revisar fecha")))').number_format = "dd/mm/yyyy"
        ws.cell(r, 2, f'=IF({b}="","",{b})')
        ws.cell(r, 3, f'=IF({b}="","",{F}$C{m})').number_format = MONEY
        ws.cell(r, 4, f'=IF({b}="","",UPPER(TRIM({F}$D{m})))')
        ws.cell(r, 5, f'=IF({b}="","",IFERROR(VLOOKUP(UPPER(TRIM({F}$E{m})),Cuentas!$A$4:$B$40,2,FALSE),'
                      f'IF(D{r}="USD",$E$2,$C$2)))')
    _validations(ws, 5, 4 + rows, acc_ref, cat_ref, acc_col="Z", date_col=None)  # cuenta viene de fórmula
    return ws


def add_instructions(wb, bank: bool):
    ws = wb.create_sheet("Instrucciones", 0)
    ws.column_dimensions["A"].width = 110
    lines = [("Carga masiva de movimientos · Finanzas de la Casa", Font(bold=True, size=15, color=GREEN))]
    if bank:
        lines += [
            ("", None), ("A) Movimientos de la tarjeta copiados de la página del banco", Font(bold=True, size=12)),
            ("1. Copia los movimientos de la web del banco y pégalos en la hoja «raw data» desde la fila 2 (con encabezado).", None),
            ("2. Ejecuta la macro LimpiarTransacciones (Vista › Macros). Los movimientos nuevos pasan a «Fixed data».", None),
            ("3. En «Fixed data», escribe en la columna E de qué tarjeta son (ej. Amex DOP, Visa USD), como ya lo haces.", None),
            ("4. La hoja «Para la app» se llena sola: convierte la fecha y asigna la cuenta según la hoja «Cuentas».", None),
            ("   Si quieres, elige la categoría en la columna F; si la dejas vacía, la app la sugiere con tus reglas.", None),
        ]
    lines += [
        ("", None), (("B" if bank else "A") + ") Movimientos escritos a mano (efectivo, otras cuentas…)", Font(bold=True, size=12)),
        ("Usa la hoja «Carga manual»: una fila por movimiento, eligiendo la cuenta y (opcional) la categoría de las listas.", None),
        ("", None), ("Cómo va el monto", Font(bold=True, size=12)),
        ("• Positivo = sale dinero: compra, gasto, pago.   • Negativo = entra dinero: ingreso, devolución, pago recibido en la tarjeta.", None),
        ("• Es igual a como lo muestra el estado de la tarjeta. Las cuentas y tarjetas en US$ van en dólares.", None),
        ("", None), ("Subir a la app", Font(bold=True, size=12)),
        ("1. Guarda el archivo (Ctrl+S). Si lo abriste en otra app que no sea Excel, ábrelo y guárdalo en Excel antes de subirlo.", None),
        ("2. En la app: Importar › Carga masiva desde Excel › elige este archivo.", None),
        ("3. Revisa la vista previa: los duplicados y los movimientos anteriores al saldo inicial salen desmarcados.", None),
        ("   Puedes subir el mismo archivo varias veces: lo que ya está en la app no se duplica.", None),
    ]
    for i, (t, f) in enumerate(lines, start=1):
        c = ws.cell(i, 1, t)
        if f:
            c.font = f
        c.alignment = Alignment(wrap_text=True)
    return ws


def names_from_db(db):
    from sqlalchemy import select
    from .db import Account
    from .logic import flat_categories
    accs = []
    for a in db.scalars(select(Account).where(Account.archived.is_(False)).order_by(Account.sort, Account.name)):
        if a.kind == "nomina":
            continue
        if a.envelopes:
            accs += [f"{a.name} · {e.name}" for e in a.envelopes]
        else:
            accs.append(a.name)
    return accs, [c.name for c in flat_categories(db)]


def build_template(db, path):
    accs, cats = names_from_db(db)
    wb = Workbook()
    wb.remove(wb.active)
    acc_ref, cat_ref = _lists(wb, accs, cats)
    add_manual_sheet(wb, acc_ref, cat_ref)
    add_instructions(wb, bank=False)
    wb.active = 0
    wb.save(path)
    return path
