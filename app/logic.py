"""Cálculos y utilidades: dinero, saldos, presupuesto, reglas, importación."""
import calendar, csv, hashlib, io, re, unicodedata
from collections import defaultdict
from datetime import date, datetime, timedelta
from sqlalchemy import select, func, or_
from .db import (Account, Envelope, Category, CategoryGroup, BudgetAmount, Transaction, Rule, Setting)

MESES = ["", "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto",
         "Septiembre", "Octubre", "Noviembre", "Diciembre"]
SYMBOL = {"DOP": "RD$", "USD": "US$"}


# ---------------- dinero ----------------
def to_cents(text) -> int:
    """Convierte '1,234.56', '-1234,56', 'RD$ 1,234' o un número a centavos."""
    if text is None:
        return 0
    if isinstance(text, (int, float)):
        return int(round(float(text) * 100))
    s = re.sub(r"[^\d,.()\-]", "", str(text).replace("\xa0", ""))
    if not s or not re.search(r"\d", s):
        return 0
    neg = s.startswith("-") or (s.startswith("(") and s.endswith(")"))
    s = s.strip("-()")
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        s = s.replace(",", ".") if len(parts[-1]) in (1, 2) and len(parts) == 2 else s.replace(",", "")
    v = int(round(float(s) * 100))
    return -v if neg else v


def parse_rate(text, default=None):
    """Tasa de cambio tolerante: '62.35', '62,35', ' 62.3506 ', 'RD$62.35' -> 62.35. Si no se entiende, default."""
    s = re.sub(r"[^\d,.]", "", str(text or ""))
    if not s:
        return default
    if "," in s and "." in s:
        s = s.replace(",", "") if s.rfind(".") > s.rfind(",") else s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", ".")
    if s.count(".") > 1:  # '62.35.' o '62..35'
        head, _, tail = s.rpartition(".")
        s = head.replace(".", "") + "." + tail if tail else head.replace(".", "", head.count(".") - 1)
    try:
        v = float(s.strip("."))
        return v if v > 0 else default
    except ValueError:
        return default


def money(cents, currency="DOP", sign=False, symbol=True) -> str:
    cents = cents or 0
    v = abs(cents) / 100
    txt = f"{v:,.2f}"
    pre = (SYMBOL.get(currency, currency) + " ") if symbol else ""
    if cents < 0:
        return f"-{pre}{txt}"
    return f"{'+' if sign and cents > 0 else ''}{pre}{txt}"


def num_input(cents) -> str:
    """Valor para casillas de monto: 50,000.00"""
    return f"{(cents or 0) / 100:,.2f}"


def plain(cents) -> str:
    return f"{(cents or 0) / 100:.2f}"


# ---------------- fechas ----------------
def month_bounds(ym: str):
    y, m = map(int, ym.split("-"))
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def shift_month(ym: str, n: int) -> str:
    y, m = map(int, ym.split("-"))
    m += n
    while m > 12:
        m -= 12; y += 1
    while m < 1:
        m += 12; y -= 1
    return f"{y:04d}-{m:02d}"


def months_between(a: str, b: str) -> list[str]:
    out, m = [], a
    while m <= b:
        out.append(m); m = shift_month(m, 1)
    return out


def first_data_month(db) -> str | None:
    """Mes del primer movimiento registrado (o None si no hay)."""
    d = db.scalar(select(func.min(Transaction.date)))
    return d.strftime("%Y-%m") if d else None


def opening_month(db) -> str:
    """Mes de inicio de la app: el del saldo inicial más antiguo."""
    d = db.scalar(select(func.min(Account.opening_date)).where(Account.archived.is_(False)))
    return d.strftime("%Y-%m") if d else current_month()


SYSTEM_PREFIX = "Pagos antes de la app"


def is_system(a) -> bool:
    """Cuentas internas (pagos a tarjetas hechos con dinero de antes de usar la app): no se muestran."""
    return a.name.startswith(SYSTEM_PREFIX)


def start_month(db) -> str:
    """Primer mes con movimientos: el día siguiente al saldo inicial (31/12/2026 -> 2027-01)."""
    d = db.scalar(select(func.min(Account.opening_date)).where(Account.archived.is_(False)))
    return (d + timedelta(days=1)).strftime("%Y-%m") if d else current_month()


def month_label(ym: str) -> str:
    y, m = map(int, ym.split("-"))
    return f"{MESES[m]} {y}"


def current_month() -> str:
    return date.today().strftime("%Y-%m")


def get_setting(db, key, default=""):
    s = db.get(Setting, key)
    return s.value if s else default


def set_setting(db, key, value):
    s = db.get(Setting, key)
    if s:
        s.value = str(value)
    else:
        db.add(Setting(key=key, value=str(value)))


# ---------------- saldos ----------------
def account_balances(db, upto: date | None = None) -> dict[int, int]:
    bal = {a.id: a.opening_balance for a in db.scalars(select(Account))}
    q1 = select(Transaction.account_id, func.sum(Transaction.amount)).group_by(Transaction.account_id)
    q2 = (select(Transaction.to_account_id, func.sum(Transaction.to_amount))
          .where(Transaction.to_account_id.is_not(None)).group_by(Transaction.to_account_id))
    if upto:
        q1 = q1.where(Transaction.date <= upto)
        q2 = q2.where(Transaction.date <= upto)
    for aid, s in db.execute(q1):
        bal[aid] = bal.get(aid, 0) + (s or 0)
    for aid, s in db.execute(q2):
        bal[aid] = bal.get(aid, 0) + (s or 0)
    return bal


def envelope_balances(db, upto: date | None = None) -> dict[int, int]:
    bal = {e.id: e.opening_balance for e in db.scalars(select(Envelope))}
    q1 = (select(Transaction.envelope_id, func.sum(Transaction.amount))
          .where(Transaction.envelope_id.is_not(None)).group_by(Transaction.envelope_id))
    q2 = (select(Transaction.to_envelope_id, func.sum(Transaction.to_amount))
          .where(Transaction.to_envelope_id.is_not(None)).group_by(Transaction.to_envelope_id))
    if upto:
        q1 = q1.where(Transaction.date <= upto)
        q2 = q2.where(Transaction.date <= upto)
    for eid, s in db.execute(q1):
        bal[eid] = bal.get(eid, 0) + (s or 0)
    for eid, s in db.execute(q2):
        bal[eid] = bal.get(eid, 0) + (s or 0)
    return bal


def monthly_account_summary(db, account: Account, months: list[str]):
    """Por mes: salidas, entradas y saldo acumulado al cierre (como la hoja Resumen por cuentas)."""
    rows = []
    for ym in months:
        start, end = month_bounds(ym)
        out_ = inn = 0
        for t in db.scalars(select(Transaction).where(
                or_(Transaction.account_id == account.id, Transaction.to_account_id == account.id),
                Transaction.date >= start, Transaction.date <= end)):
            if t.account_id == account.id:
                if t.amount < 0: out_ += t.amount
                else: inn += t.amount
            if t.to_account_id == account.id:
                inn += t.to_amount or 0
        bal = account_balances(db, end).get(account.id, 0)
        rows.append({"month": ym, "out": out_, "in": inn, "balance": bal})
    return rows


# ---------------- presupuesto ----------------
def budget_amounts_for(db, ym: str) -> dict[int, int]:
    res = {c.id: c.default_budget for c in db.scalars(select(Category))}
    for b in db.scalars(select(BudgetAmount).where(BudgetAmount.month == ym)):
        res[b.category_id] = b.amount
    return res


def actual_by_category(db, start: date, end: date) -> dict[int, int]:
    """Gastado por subcategoría (positivo = gasto). Igual que el 'Ejecutado' del Excel:
    cuenta cualquier movimiento con categoría, visto desde la cuenta de origen."""
    res = defaultdict(int)
    rate = usd_rate(db)
    q = (select(Transaction.category_id, Account.currency, func.sum(Transaction.amount))
         .join(Account, Account.id == Transaction.account_id)
         .where(Transaction.category_id.is_not(None), Transaction.date >= start, Transaction.date <= end)
         .group_by(Transaction.category_id, Account.currency))
    for cid, cur, s in db.execute(q):
        # los movimientos en US$ se convierten a RD$ con la tasa configurada
        res[cid] += int(round(-(s or 0) * (rate if cur == "USD" else 1)))
    return res


def usd_rate(db) -> float:
    try:
        return parse_rate(get_setting(db, "usd_rate", "60"), 60.0)
    except ValueError:
        return 60.0


def budget_view(db, ym: str):
    start, end = month_bounds(ym)
    planned = budget_amounts_for(db, ym)
    actual = actual_by_category(db, start, end)
    # acumulado del año (enero -> mes elegido) y promedio mensual de lo gastado
    year_start = ym[:4] + "-01"
    first = max(year_start, start_month(db))
    if first > ym:
        first = ym
    ytd_months = months_between(first, ym)
    ytd_plan = defaultdict(int)
    for m in months_between(year_start, ym):
        for cid, v in budget_amounts_for(db, m).items():
            ytd_plan[cid] += v
    ytd_act = actual_by_category(db, month_bounds(ytd_months[0])[0], end)
    n = max(1, len(ytd_months))
    groups = []
    tot = defaultdict(int)
    for g in db.scalars(select(CategoryGroup).where(CategoryGroup.income.is_(False))
                        .order_by(CategoryGroup.sort, CategoryGroup.name)):
        cats = []
        gt = defaultdict(int)
        for c in g.categories:
            p, a = planned.get(c.id, 0), actual.get(c.id, 0)
            yp, avg = ytd_plan.get(c.id, 0), int(round(ytd_act.get(c.id, 0) / n))
            if c.archived and not p and not a and not avg:
                continue
            cats.append({"cat": c, "planned": p, "actual": a, "diff": p - a, "ytd_plan": yp, "avg": avg,
                         "pct": min(150, int(a * 100 / p)) if p else (100 if a > 0 else 0)})
            for k, v in (("planned", p), ("actual", a), ("ytd_plan", yp), ("avg", avg)):
                gt[k] += v
        if not cats:
            continue
        groups.append({"group": g, "cats": cats, **gt, "diff": gt["planned"] - gt["actual"],
                       "pct": min(150, int(gt["actual"] * 100 / gt["planned"])) if gt["planned"] else (100 if gt["actual"] > 0 else 0)})
        for k in ("planned", "actual", "ytd_plan", "avg"):
            tot[k] += gt[k]
    return {"groups": groups, **{k: tot[k] for k in ("planned", "actual", "ytd_plan", "avg")},
            "diff": tot["planned"] - tot["actual"], "months": n, "first": ytd_months[0],
            "pct": min(150, int(tot["actual"] * 100 / tot["planned"])) if tot["planned"] else 0}


def average_by_group(db, ym: str, max_months=12):
    """Promedio mensual gastado por grupo, desde el inicio (máx. 12 meses) hasta ym, vs presupuesto del mes."""
    first = max(start_month(db), shift_month(ym, -(max_months - 1)))
    if first > ym:
        first = ym
    months = months_between(first, ym)
    act = actual_by_category(db, month_bounds(months[0])[0], month_bounds(ym)[1])
    plan = budget_amounts_for(db, ym)
    out = []
    for g in db.scalars(select(CategoryGroup).where(CategoryGroup.income.is_(False))
                        .order_by(CategoryGroup.sort, CategoryGroup.name)):
        a = int(round(sum(act.get(c.id, 0) for c in g.categories) / len(months)))
        p = sum(plan.get(c.id, 0) for c in g.categories)
        if a or p:
            out.append({"group": g, "avg": a, "planned": p,
                        "pct": min(150, int(a * 100 / p)) if p else (100 if a > 0 else 0)})
    return out, len(months)


def rules_json(db) -> list:
    return [{"k": norm(r.keyword), "c": r.category_id, "kw": r.keyword} for r in active_rules(db)]


def history_json(db, limit=800) -> list:
    """Lo que ya registraste: descripción -> categoría más usada (para sugerir sin regla)."""
    counts = defaultdict(lambda: defaultdict(int))
    label = {}
    q = (select(Transaction.description, Transaction.payee, Transaction.category_id)
         .where(Transaction.category_id.is_not(None), Transaction.kind != "transferencia")
         .order_by(Transaction.id.desc()).limit(4000))
    for desc, payee, cid in db.execute(q):
        key = norm(payee or desc)
        if len(key) >= 3:
            counts[key][cid] += 1
            label.setdefault(key, payee or desc)
    out = [{"k": k, "c": max(v, key=v.get), "kw": label[k]} for k, v in counts.items()]
    return out[:limit]


def flat_categories(db) -> list:
    cats = db.scalars(select(Category).where(Category.archived.is_(False)))
    return sorted(cats, key=lambda c: norm(c.name))


# ---------------- reglas ----------------
def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", s.upper()).strip()


def clean_payee(desc: str) -> str:
    s = re.sub(r"\*[A-Za-z0-9]+", "", desc or "")
    s = s.split(",")[0].strip(" -")
    return s[:150]


def _words(s: str) -> list[str]:
    return [w for w in re.split(r"[^A-Z0-9]+", norm(s)) if len(w) >= 3]


def _similar(a: str, b: str) -> bool:
    if a == b:
        return True
    if min(len(a), len(b)) < 4:
        return False
    if a.startswith(b) or b.startswith(a):
        return True
    if min(len(a), len(b)) < 5:
        return False
    import difflib
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.8


def match_score(description: str, keyword: str) -> float:
    """1 = la descripción contiene la palabra clave; 0.9 = escribiste parte de ella (POPEYE ~ POPEYES);
    0.8 = alguna palabra se parece (PEDIDOS YA ~ PEDIDOSYA, errores pequeños). 0 = no coincide."""
    d, k = norm(description), norm(keyword)
    if not d or not k:
        return 0
    if k in d:
        return 1
    if len(d) >= 4 and d in k:
        return 0.9
    if d.replace(" ", "") and k.replace(" ", "") in d.replace(" ", ""):
        return 0.9
    # parecido palabra por palabra: TODAS las palabras de la regla deben aparecer (con errores pequeños)
    kws = [w for w in re.split(r"[^A-Z0-9]+", k) if len(w) >= 3] or [k.replace(" ", "")]
    dws = _words(d)
    if dws and all(any(_similar(dw, kw) for dw in dws) for kw in kws) and any(len(kw) >= 4 for kw in kws):
        return 0.8
    return 0


def find_rule(rules: list[Rule], description: str) -> Rule | None:
    best, best_s = None, 0
    for r in rules:
        if not r.active:
            continue
        sc = match_score(description, r.keyword)
        if sc > best_s:
            best, best_s = r, sc
            if sc == 1:
                break
    return best


def active_rules(db):
    return list(db.scalars(select(Rule).where(Rule.active).order_by(Rule.sort, Rule.id)))


def apply_rules_to(db, txs, only_uncategorized=True) -> int:
    rules = active_rules(db)
    n = 0
    for t in txs:
        if t.kind == "transferencia" or (only_uncategorized and t.category_id):
            continue
        r = find_rule(rules, t.description)
        if r:
            t.category_id = r.category_id
            if r.payee:
                t.payee = r.payee
            n += 1
    return n


# ---------------- importación ----------------
def read_table(filename: str, data: bytes) -> list[list[str]]:
    name = filename.lower()
    if name.endswith((".xlsx", ".xlsm")):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
        ws = wb.worksheets[0]
        out = []
        for row in ws.iter_rows(values_only=True):
            out.append(["" if v is None else (v.strftime("%Y-%m-%d") if isinstance(v, (datetime, date)) else str(v))
                        for v in row])
        return out
    for enc in ("utf-8-sig", "latin-1"):
        try:
            text = data.decode(enc); break
        except UnicodeDecodeError:
            continue
    sample = text[:4000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delim = dialect.delimiter
    except csv.Error:
        delim = ";" if sample.count(";") > sample.count(",") else ","
    return [row for row in csv.reader(io.StringIO(text), delimiter=delim)]


MES_ABR = {"ENE": 1, "FEB": 2, "MAR": 3, "ABR": 4, "MAY": 5, "JUN": 6, "JUL": 7, "AGO": 8, "SEP": 9, "SET": 9,
           "OCT": 10, "NOV": 11, "DIC": 12, "JAN": 1, "APR": 4, "AUG": 8, "DEC": 12}


def parse_spanish_date(s: str) -> date | None:
    """'Mié, Dic 9, 2026' / 'Dic 9, 2026' / '9 Dic 2026' -> date"""
    t = norm(s).replace(",", " ")
    m = re.search(r"([A-Z]{3})[A-Z]*\.?\s+(\d{1,2})\s+(\d{4})", t) or None
    if m and m.group(1) in MES_ABR:
        return date(int(m.group(3)), MES_ABR[m.group(1)], int(m.group(2)))
    m = re.search(r"(\d{1,2})\s+([A-Z]{3})[A-Z]*\.?\s+(\d{4})", t)
    if m and m.group(2) in MES_ABR:
        return date(int(m.group(3)), MES_ABR[m.group(2)], int(m.group(1)))
    return None


def parse_date(s, fmt: str = "%d/%m/%Y") -> date | None:
    if isinstance(s, datetime):
        return s.date()
    if isinstance(s, date):
        return s
    s = (str(s) if s is not None else "").strip()
    if not s:
        return None
    for f in (fmt, "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%m/%d/%Y", "%d/%m/%y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s[:10] if f == "%Y-%m-%d" else s, f).date()
        except ValueError:
            continue
    return parse_spanish_date(s)


def import_key(account_id: int, d: date, amount: int, desc: str, occurrence: int) -> str:
    raw = f"{account_id}|{d.isoformat()}|{amount}|{norm(desc)}|{occurrence}"
    return hashlib.sha1(raw.encode()).hexdigest()


def parse_with_profile(rows, p) -> list[dict]:
    out, seen = [], defaultdict(int)
    for i, row in enumerate(rows[p.skip_rows:], start=p.skip_rows + 1):
        def col(ix):
            return row[ix].strip() if 0 <= ix < len(row) and row[ix] is not None else ""
        d = parse_date(col(p.date_col), p.date_format)
        desc = col(p.desc_col)
        try:
            if p.amount_mode == "split":
                deb, cre = col(p.debit_col), col(p.credit_col)
                if p.decimal_comma:
                    deb, cre = deb.replace(".", "").replace(",", "."), cre.replace(".", "").replace(",", ".")
                amt = to_cents(cre) - abs(to_cents(deb))
            else:
                a = col(p.amount_col)
                if p.decimal_comma:
                    a = a.replace(".", "").replace(",", ".")
                amt = to_cents(a)
        except ValueError:
            amt = None
        if p.invert_sign and amt is not None:
            amt = -amt
        if not d or amt in (None, 0) or not desc:
            continue
        base = (d, amt, norm(desc))
        seen[base] += 1
        out.append({"row": i, "date": d, "description": desc, "amount": amt,
                    "key": import_key(p.account_id, d, amt, desc, seen[base])})
    return out


# ---------------- dashboard ----------------
def _is_savings_group(g) -> bool:
    return "AHORRO" in norm(g.name)


def income_total(db, start: date, end: date) -> int:
    """Ingresos reales: depósitos sin categoría o con categoría de un grupo de ingresos (no reembolsos)."""
    rate = usd_rate(db)
    total = 0.0
    q = (select(Transaction, Account.currency).join(Account, Account.id == Transaction.account_id)
         .where(Transaction.kind == "ingreso", Transaction.date >= start, Transaction.date <= end))
    for t, cur in db.execute(q):
        if t.category is None or t.category.group.income:
            total += t.amount * (rate if cur == "USD" else 1)
    return int(round(total))


def spending_by_group(db, start: date, end: date):
    act = actual_by_category(db, start, end)
    out = []
    for g in db.scalars(select(CategoryGroup).where(CategoryGroup.income.is_(False)).order_by(CategoryGroup.sort)):
        v = sum(act.get(c.id, 0) for c in g.categories)
        out.append({"id": g.id, "name": g.name, "value": v, "savings": _is_savings_group(g)})
    return out


def balances_by_kind(db, upto: date):
    bal = account_balances(db, upto)
    res = defaultdict(lambda: {"DOP": 0, "USD": 0})
    for a in db.scalars(select(Account).where(Account.archived.is_(False))):
        v = bal.get(a.id, 0)
        if a.kind == "nomina":  # cuenta de reparto: no cuenta como dinero propio
            res["payroll"][a.currency] += v
            continue
        res["net"][a.currency] += v
        if a.kind == "ahorro":
            res["savings"][a.currency] += v
        if a.kind == "corriente":
            res["liquid"][a.currency] += v
        if a.kind == "tarjeta":
            res["cards"][a.currency] += v
    return res


def dashboard_data(db, ym: str):
    today_m = current_month()
    projected = ym > today_m
    om = opening_month(db)
    sm = start_month(db)
    ref_m = min(ym, today_m)
    s, e = month_bounds(ym)
    # KPIs (para meses proyectados: saldos de hoy)
    kb = balances_by_kind(db, month_bounds(ref_m)[1] if ref_m < today_m else None)
    planned = budget_amounts_for(db, ym)
    groups = list(db.scalars(select(CategoryGroup).where(CategoryGroup.income.is_(False)).order_by(CategoryGroup.sort)))
    sav_budget = sum(planned.get(c.id, 0) for g in groups if _is_savings_group(g) for c in g.categories)
    bv = budget_view(db, ym)
    if projected:
        from .db import PayrollTemplate, PayrollLine
        inc = sum(l.amount for l in db.scalars(select(PayrollLine).where(PayrollLine.kind == "ingreso")))
        income = inc
    else:
        income = income_total(db, s, e)
    # series históricas (desde el saldo inicial, máx. 24 meses)
    hist = [m for m in months_between(max(om, shift_month(ref_m, -23)), ref_m)]
    nw = {"labels": [], "DOP": [], "USD": [], "liqDOP": [], "liqUSD": []}
    for m in hist:
        b = balances_by_kind(db, month_bounds(m)[1] if m < today_m else None)
        nw["labels"].append(("Inicial" if m == om else MESES[int(m[5:])][:3] + " " + m[2:4]))
        nw["DOP"].append(b["net"]["DOP"]); nw["USD"].append(b["net"]["USD"])
        nw["liqDOP"].append(b["liquid"]["DOP"]); nw["liqUSD"].append(b["liquid"]["USD"])
    # gasto por grupo del mes (sin ahorros)
    if projected:  # gasto proyectado = presupuesto de cada grupo
        by_group = [{"name": g.name, "value": sum(planned.get(c.id, 0) for c in g.categories)}
                    for g in groups if not _is_savings_group(g)]
    else:
        by_group = spending_by_group(db, s, e)
        by_group = [g for g in by_group if not g["savings"]]
    by_group = sorted([g for g in by_group if g["value"] > 0], key=lambda g: -g["value"])
    # progreso del presupuesto por grupo
    progress = [{"name": g["group"].name, "actual": g["actual"], "planned": g["planned"]}
                for g in bv["groups"] if g["planned"] or g["actual"]]
    # últimos 6 meses
    last6 = [m for m in months_between(shift_month(ref_m, -5), ref_m) if m >= sm] or [ref_m]
    trend = {"labels": [], "spent": [], "budget": [], "income": [], "saved": []}
    for m in last6:
        ms, me = month_bounds(m)
        sg = spending_by_group(db, ms, me)
        pl = budget_amounts_for(db, m)
        trend["labels"].append(MESES[int(m[5:])][:3] + " " + m[2:4])
        trend["spent"].append(sum(g["value"] for g in sg if not g["savings"]))
        trend["saved"].append(sum(g["value"] for g in sg if g["savings"]))
        trend["budget"].append(sum(pl.get(c.id, 0) for g in groups if not _is_savings_group(g) for c in g.categories))
        trend["income"].append(income_total(db, ms, me))
    spent_month = 0 if projected else sum(g["value"] for g in spending_by_group(db, s, e) if not g["savings"])
    month_opts = [(m, month_label(m)) for m in reversed(months_between(sm if sm <= today_m else today_m, shift_month(today_m, 6)))]
    return {"ym": ym, "projected": projected, "kb": kb, "sav_budget": sav_budget, "income": income,
            "planned": bv["planned"], "actual": bv["actual"], "remaining": bv["planned"] - bv["actual"],
            "spent_month": spent_month, "nw": nw, "by_group": by_group, "progress": progress, "trend": trend,
            "month_opts": month_opts, "today_m": today_m}


# ---------------- carga masiva (plantilla Excel) ----------------
BULK_HEADERS = {"FECHA": "date", "DESCRIPCION": "desc", "MONTO": "amount", "MONEDA": "currency",
                "CUENTA": "account", "CATEGORIA": "category", "NOTAS": "notes"}


def read_bulk_workbook(data: bytes) -> list[dict]:
    """Lee las hojas con encabezados Fecha / Descripción / Monto / Cuenta (p. ej. 'Para la app' y 'Carga manual').
    Monto: positivo = gasto o pago que sale; negativo = ingreso, pago recibido o devolución (como el estado de la tarjeta)."""
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    out = []
    for ws in wb.worksheets:
        cols, hdr_row = None, None
        for i, row in enumerate(ws.iter_rows(min_row=1, max_row=15, values_only=True), start=1):
            names = [norm(str(v)).split(" (")[0].split(" ")[0] if v is not None else "" for v in row]
            found = {BULK_HEADERS[n]: j for j, n in enumerate(names) if n in BULK_HEADERS}
            if {"date", "desc", "amount", "account"} <= set(found):
                cols, hdr_row = found, i
                break
        if not cols:
            continue
        for rn, row in enumerate(ws.iter_rows(min_row=hdr_row + 1, values_only=True), start=hdr_row + 1):
            get = lambda k: row[cols[k]] if k in cols and cols[k] < len(row) else None
            desc, raw_amt = get("desc"), get("amount")
            if desc in (None, "") and raw_amt in (None, ""):
                continue
            d = parse_date(get("date"))
            try:
                amt = to_cents(raw_amt) if not isinstance(raw_amt, str) else to_cents(re.sub(r"[A-Za-z\s\xa0]", "", raw_amt))
            except ValueError:
                amt = None
            out.append({"sheet": ws.title, "row": rn, "date": d, "description": str(desc or "").strip(),
                        "amount": -amt if amt is not None else None,  # en la app: negativo = sale dinero
                        "account": str(get("account") or "").strip(), "category": str(get("category") or "").strip(),
                        "notes": str(get("notes") or "").strip()})
    return out


WORTH_KINDS = {"net": ("corriente", "ahorro", "tarjeta"), "savings": ("ahorro",), "liquid": ("corriente",)}
WORTH_TITLE = {"net": "Patrimonio neto", "savings": "Ahorros e inversiones", "liquid": "Liquidez"}


def worth_breakdown(db, tipo: str, currency: str, upto: date | None = None):
    """Cuentas que forman un saldo (patrimonio, ahorros o liquidez), agrupadas por tipo."""
    kinds = WORTH_KINDS.get(tipo, WORTH_KINDS["net"])
    bal, ebal = account_balances(db, upto), envelope_balances(db, upto)
    groups, total = [], 0
    labels = {"corriente": "Cuentas", "ahorro": "Ahorros e inversiones", "tarjeta": "Tarjetas de crédito (deuda)"}
    for k in kinds:
        accs = [a for a in db.scalars(select(Account).where(Account.archived.is_(False), Account.kind == k,
                                                            Account.currency == currency).order_by(Account.sort))]
        if not accs:
            continue
        items = [{"a": a, "v": bal.get(a.id, 0), "envs": [(e, ebal.get(e.id, 0)) for e in a.envelopes]} for a in accs]
        sub = sum(i["v"] for i in items)
        total += sub
        groups.append({"label": labels[k], "accs": items, "total": sub})
    payroll = [(a, bal.get(a.id, 0)) for a in db.scalars(select(Account).where(
        Account.archived.is_(False), Account.kind == "nomina", Account.currency == currency))]
    return {"groups": groups, "total": total, "payroll": payroll, "title": WORTH_TITLE.get(tipo, "Patrimonio neto")}


KEEP_UPPER = {"TC", "USD", "DOP", "RD$", "US$", "AR", "CR", "DR", "GESOP", "TV", "CCN", "BHD", "APAP", "ATM", "ID"}
SMALL = {"de", "del", "la", "las", "el", "los", "y", "a", "en", "por", "para", "con"}


def smart_title(s: str) -> str:
    """'PAGO TC AMERICAN EXPRESS - USD' -> 'Pago TC American Express - USD'"""
    if not s or s != s.upper() or not re.search(r"[A-ZÁÉÍÓÚÑ]", s):
        return s
    out = []
    for i, w in enumerate(s.split(" ")):
        core = re.sub(r"[^\wÁÉÍÓÚÑÜ$]", "", w)
        if core.upper() in KEEP_UPPER or re.search(r"\d", core) and not re.match(r"^\d+(ERA|DA|RA|DO|TO|VO|NO)\.?$", core):
            out.append(w)
        elif re.match(r"^\d+(ERA|DA|RA|DO|TO|VO|NO)$", core.upper()):
            out.append(w.lower())  # 1ERA. -> 1era.
        elif i and core.lower() in SMALL:
            out.append(w.lower())
        else:
            low = w.lower()
            m = re.search(r"[a-záéíóúñü]", low)
            out.append(low[:m.start()] + low[m.start()].upper() + low[m.start() + 1:] if m else low)
    return " ".join(out)
