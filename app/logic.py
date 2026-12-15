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
    s = str(text).strip().replace("RD$", "").replace("US$", "").replace("$", "").replace(" ", "")
    if not s:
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
        return float(get_setting(db, "usd_rate", "60") or 60)
    except ValueError:
        return 60.0


def budget_view(db, ym: str):
    start, end = month_bounds(ym)
    planned = budget_amounts_for(db, ym)
    actual = actual_by_category(db, start, end)
    groups = []
    tot_p = tot_a = 0
    for g in db.scalars(select(CategoryGroup).where(CategoryGroup.income.is_(False))
                        .order_by(CategoryGroup.sort, CategoryGroup.name)):
        cats = []
        gp = ga = 0
        for c in g.categories:
            p, a = planned.get(c.id, 0), actual.get(c.id, 0)
            if c.archived and not p and not a:
                continue
            cats.append({"cat": c, "planned": p, "actual": a, "diff": p - a,
                         "pct": min(150, int(a * 100 / p)) if p else (100 if a > 0 else 0)})
            gp += p; ga += a
        if not cats:
            continue
        groups.append({"group": g, "cats": cats, "planned": gp, "actual": ga, "diff": gp - ga,
                       "pct": min(150, int(ga * 100 / gp)) if gp else (100 if ga > 0 else 0)})
        tot_p += gp; tot_a += ga
    return {"groups": groups, "planned": tot_p, "actual": tot_a, "diff": tot_p - tot_a,
            "pct": min(150, int(tot_a * 100 / tot_p)) if tot_p else 0}


# ---------------- reglas ----------------
def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", s.upper()).strip()


def clean_payee(desc: str) -> str:
    s = re.sub(r"\*[A-Za-z0-9]+", "", desc or "")
    s = s.split(",")[0].strip(" -")
    return s[:150]


def find_rule(rules: list[Rule], description: str) -> Rule | None:
    d = norm(description)
    for r in rules:
        if r.active and norm(r.keyword) in d:
            return r
    return None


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


def parse_date(s: str, fmt: str) -> date | None:
    s = (s or "").strip()
    if not s:
        return None
    for f in (fmt, "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%m/%d/%Y", "%d/%m/%y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s[:10] if f == "%Y-%m-%d" else s, f).date()
        except ValueError:
            continue
    return None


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
