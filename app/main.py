import re
import hashlib, json, os, secrets, shutil, uuid, csv, io
from datetime import date, datetime, timedelta
from fastapi import FastAPI, Request, Form, UploadFile, File, Depends, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse, StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from sqlalchemy import select, func, or_, delete
from sqlalchemy.orm import Session

from .db import (SessionLocal, init_db, DATA_DIR, DB_PATH, User, Account, Envelope, CategoryGroup, Category,
                 BudgetAmount, Transaction, Rule, ImportProfile, PayrollTemplate, PayrollLine, PayrollDraft,
                 StatementCard)
from . import logic as L
from .seed import load_seed

BASE = os.path.dirname(__file__)
init_db()


def _titlecase_templates():
    db = SessionLocal()
    try:
        for line in db.scalars(select(PayrollLine)):
            nt = L.smart_title(line.description)
            if nt != line.description:
                line.description = nt
        db.commit()
    finally:
        db.close()


_titlecase_templates()


def _secret():
    p = os.path.join(DATA_DIR, ".secret")
    if not os.path.exists(p):
        with open(p, "w") as f:
            f.write(secrets.token_hex(32))
    return open(p).read().strip()


app = FastAPI(title="Finanzas de la Casa")
app.mount("/static", StaticFiles(directory=os.path.join(BASE, "static")), name="static")
T = Jinja2Templates(directory=os.path.join(BASE, "templates"))
T.env.filters["money"] = L.money
T.env.filters["plain"] = L.num_input
T.env.globals["month_label"] = L.month_label
T.env.globals["MESES"] = L.MESES


def asset(path: str) -> str:
    """URL de un archivo estático con su fecha de modificación: al actualizar la app,
    el navegador descarga la versión nueva en vez de usar la vieja guardada en caché."""
    try:
        v = int(os.path.getmtime(os.path.join(BASE, "static", path)))
    except OSError:
        v = 0
    return f"/static/{path}?v={v}"


T.env.globals["asset"] = asset


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ---------------- autenticación ----------------
def hash_pw(pw: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(8)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 200_000).hex()
    return f"{salt}${h}"


def check_pw(pw: str, stored: str) -> bool:
    salt = stored.split("$")[0]
    return secrets.compare_digest(hash_pw(pw, salt), stored)


PUBLIC = ("/login", "/setup", "/static", "/manifest.webmanifest", "/sw.js")


@app.middleware("http")
async def auth_guard(request: Request, call_next):
    path = request.url.path
    if not path.startswith(PUBLIC):
        db = SessionLocal()
        try:
            no_users = db.scalar(select(func.count(User.id))) == 0
        finally:
            db.close()
        if no_users:
            return RedirectResponse("/setup", 303)
        if not request.session.get("user"):
            return RedirectResponse("/login", 303)
    return await call_next(request)


@app.exception_handler(Exception)
async def friendly_error(request: Request, exc: Exception):
    import logging, traceback
    logging.getLogger("finanzas").error("Error en %s %s\n%s", request.method, request.url.path, traceback.format_exc())
    detail = f"{type(exc).__name__}: {exc}"
    html = f"""<!doctype html><meta name=viewport content="width=device-width,initial-scale=1">
<link rel=stylesheet href="/static/style.css"><main style="max-width:560px;margin:10vh auto;padding:16px">
<div class=card><h1 style="font-size:20px">Algo salió mal</h1>
<p>No se guardó nada de esta operación. Si estabas en una quincena, tu avance sigue guardado.</p>
<p class="small muted">Detalle para soporte:</p><pre style="white-space:pre-wrap;font-size:12px;background:#f1f0ec;padding:10px;border-radius:8px">{detail[:500]}</pre>
<a class="btn primary" href="javascript:history.back()">Volver</a> <a class="btn" href="/">Inicio</a></div></main>"""
    return HTMLResponse(html, status_code=500)


# se agrega después para que envuelva al guardián (la sesión debe existir antes)
app.add_middleware(SessionMiddleware, secret_key=_secret(), max_age=60 * 60 * 24 * 60, same_site="lax")


def render(request, name, db=None, **ctx):
    ctx.setdefault("user", request.session.get("user"))
    ctx.setdefault("flash", request.session.pop("flash", None))
    ctx["path"] = request.url.path
    return T.TemplateResponse(request, name, ctx)


def flash(request, msg):
    request.session["flash"] = msg


def go(url):
    return RedirectResponse(url, 303)


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(os.path.join(BASE, "static", "manifest.webmanifest"), media_type="application/manifest+json")


@app.get("/sw.js")
def sw():
    return FileResponse(os.path.join(BASE, "static", "sw.js"), media_type="application/javascript")


@app.get("/setup", response_class=HTMLResponse)
def setup_form(request: Request, db: Session = Depends(get_db)):
    if db.scalar(select(func.count(User.id))):
        return go("/login")
    return render(request, "setup.html")


@app.post("/setup")
async def setup_post(request: Request, db: Session = Depends(get_db),
                     u1: str = Form(...), n1: str = Form(...), p1: str = Form(...),
                     u2: str = Form(""), n2: str = Form(""), p2: str = Form(""),
                     seed: UploadFile | None = File(None)):
    if db.scalar(select(func.count(User.id))):
        return go("/login")
    if len(p1) < 6 or (u2 and len(p2) < 6):
        return render(request, "setup.html", error="Las contraseñas deben tener al menos 6 caracteres.")
    db.add(User(username=u1.strip().lower(), display_name=n1.strip(), password_hash=hash_pw(p1)))
    if u2.strip():
        db.add(User(username=u2.strip().lower(), display_name=n2.strip() or u2, password_hash=hash_pw(p2)))
    db.commit()
    msg = "Usuarios creados."
    if seed is not None and seed.filename:
        data = json.loads((await seed.read()).decode("utf-8"))
        stats = load_seed(db, data)
        msg += f" Datos cargados: {stats}."
    flash(request, msg + " Ya puedes iniciar sesión.")
    return go("/login")


@app.get("/login", response_class=HTMLResponse)
def login_form(request: Request):
    return render(request, "login.html")


@app.post("/login")
def login(request: Request, db: Session = Depends(get_db), username: str = Form(...), password: str = Form(...)):
    u = db.scalar(select(User).where(User.username == username.strip().lower()))
    if not u or not check_pw(password, u.password_hash):
        return render(request, "login.html", error="Usuario o contraseña incorrectos.")
    request.session["user"] = {"id": u.id, "name": u.display_name, "username": u.username}
    return go("/")


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return go("/login")


# ---------------- helpers de catálogos ----------------
def catalogs(db):
    accounts = list(db.scalars(select(Account).where(Account.archived.is_(False)).order_by(Account.sort, Account.name)))
    groups = list(db.scalars(select(CategoryGroup).order_by(CategoryGroup.sort, CategoryGroup.name)))
    envelopes = list(db.scalars(select(Envelope).order_by(Envelope.account_id, Envelope.sort)))
    bal = L.account_balances(db)
    return {"accounts": accounts, "groups": groups, "envelopes": envelopes,
            "cats_flat": L.flat_categories(db), "rules_json": json.dumps(L.rules_json(db)),
            "history_json": json.dumps(L.history_json(db)),
            "envelopes_json": json.dumps({a.id: [{"id": e.id, "name": e.name} for e in envelopes if e.account_id == a.id]
                                          for a in accounts}),
            "currency_json": json.dumps({a.id: a.currency for a in accounts}),
            "cardbal_json": json.dumps({a.id: {"b": bal.get(a.id, 0), "c": a.currency}
                                        for a in accounts if a.kind == "tarjeta"})}


KIND_LABEL = {"corriente": "Cuentas", "nomina": "Nómina", "ahorro": "Ahorros", "tarjeta": "Tarjetas de crédito"}


# ---------------- inicio ----------------
@app.get("/", response_class=HTMLResponse)
def home(request: Request, db: Session = Depends(get_db)):
    bal = L.account_balances(db)
    ebal = L.envelope_balances(db)
    accounts = list(db.scalars(select(Account).where(Account.archived.is_(False)).order_by(Account.sort, Account.name)))
    sections = []
    for kind in ("corriente", "ahorro", "nomina", "tarjeta"):
        accs = [a for a in accounts if a.kind == kind]
        if not accs:
            continue
        tot = {}
        for a in accs:
            tot[a.currency] = tot.get(a.currency, 0) + bal.get(a.id, 0)
        sections.append({"label": KIND_LABEL[kind], "kind": kind, "accounts": accs, "totals": tot})
    net = {"DOP": 0, "USD": 0}
    for a in accounts:
        if a.kind != "nomina":  # la nómina es de reparto: no es patrimonio
            net[a.currency] = net.get(a.currency, 0) + bal.get(a.id, 0)
    ym = request.query_params.get("mes") or L.current_month()
    bv = L.budget_view(db, ym)
    avg_groups, avg_n = L.average_by_group(db, ym)
    recent = list(db.scalars(select(Transaction).order_by(Transaction.date.desc(), Transaction.id.desc()).limit(10)))
    # gasto de los últimos 6 meses (para el gráfico)
    trend = []
    for i in range(5, -1, -1):
        m = L.shift_month(ym, -i)
        s, e = L.month_bounds(m)
        a = L.actual_by_category(db, s, e)
        trend.append({"m": m, "label": L.MESES[int(m[5:])][:3], "v": sum(v for v in a.values() if v > 0),
                      "p": sum(L.budget_amounts_for(db, m).values())})
    mx = max([t["v"] for t in trend] + [t["p"] for t in trend] + [1])
    uncategorized = db.scalar(select(func.count(Transaction.id)).where(
        Transaction.category_id.is_(None), Transaction.kind != "transferencia"))
    return render(request, "home.html", sections=sections, bal=bal, ebal=ebal, net=net, bv=bv, ym=ym,
                  avg_groups=avg_groups, avg_n=avg_n,
                  recent=recent, trend=trend, mx=mx, uncategorized=uncategorized)


# ---------------- dashboard ----------------
@app.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, db: Session = Depends(get_db), mes: str = ""):
    ym = mes or L.current_month()
    d = L.dashboard_data(db, ym)
    return render(request, "dashboard.html", d=d, data_json=json.dumps(
        {"nw": d["nw"], "by_group": d["by_group"], "progress": d["progress"], "trend": d["trend"]}))


@app.get("/patrimonio", response_class=HTMLResponse)
def worth_page(request: Request, db: Session = Depends(get_db), tipo: str = "net", moneda: str = "DOP", mes: str = ""):
    upto = L.month_bounds(mes)[1] if mes and mes < L.current_month() else None
    b = L.worth_breakdown(db, tipo, moneda, upto)
    return render(request, "worth.html", b=b, tipo=tipo, moneda=moneda, mes=mes, upto=upto)


# ---------------- movimientos ----------------
def _int(v, default=0):
    """Filtros de la URL: vacío o texto raro = sin filtro (no error)."""
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


@app.get("/movimientos", response_class=HTMLResponse)
def tx_list(request: Request, db: Session = Depends(get_db), mes: str = "", cuenta: str = "", categoria: str = "",
            grupo: str = "", q: str = "", sin_categoria: str = "", pagina: str = "1"):
    cuenta, categoria, grupo = _int(cuenta), _int(categoria), _int(grupo)
    sin_categoria, pagina = _int(sin_categoria), max(1, _int(pagina, 1))
    mes = mes or L.current_month()
    stmt = select(Transaction)
    if mes != "todos":
        s, e = L.month_bounds(mes)
        stmt = stmt.where(Transaction.date >= s, Transaction.date <= e)
    if cuenta:
        stmt = stmt.where(or_(Transaction.account_id == cuenta, Transaction.to_account_id == cuenta))
    if categoria:
        stmt = stmt.where(Transaction.category_id == categoria)
    if grupo:
        stmt = stmt.join(Category, Category.id == Transaction.category_id).where(Category.group_id == grupo)
    if sin_categoria:
        stmt = stmt.where(Transaction.category_id.is_(None), Transaction.kind != "transferencia")
    if q:
        stmt = stmt.where(or_(Transaction.description.ilike(f"%{q}%"), Transaction.payee.ilike(f"%{q}%"),
                              Transaction.notes.ilike(f"%{q}%")))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    per = 100
    txs = list(db.scalars(stmt.order_by(Transaction.date.desc(), Transaction.id.desc()).offset((pagina - 1) * per).limit(per)))
    days = []
    for t in txs:
        if not days or days[-1]["date"] != t.date:
            days.append({"date": t.date, "txs": []})
        days[-1]["txs"].append(t)
    return render(request, "transactions.html", days=days, mes=mes, cuenta=cuenta, categoria=categoria, grupo=grupo,
                  q=q, sin_categoria=sin_categoria, pagina=pagina, pages=max(1, (total + per - 1) // per), total=total,
                  prev=L.shift_month(mes, -1) if mes != "todos" else None,
                  next=L.shift_month(mes, 1) if mes != "todos" else None, **catalogs(db))


def tx_from_form(t: Transaction, db, f):
    kind = f.get("kind", "gasto")
    amt = abs(L.to_cents(f.get("amount")))
    xrate = L.parse_rate(f.get("xrate"), L.usd_rate(db))
    if not amt and kind == "transferencia" and f.get("to_amount") and f.get("to_account_id"):
        # solo escribió lo que llega: el monto de origen sale de la tasa
        src, dst = db.get(Account, int(f["account_id"])), db.get(Account, int(f["to_account_id"]))
        ta = abs(L.to_cents(f.get("to_amount")))
        if src.currency != dst.currency and ta:
            amt = int(round(ta * xrate)) if dst.currency == "USD" else int(round(ta / xrate))
    if not amt:
        raise ValueError("Escribe un monto.")
    t.kind = kind
    t.date = date.fromisoformat(f.get("date"))
    t.description = (f.get("description") or "").strip() or "Sin descripción"
    t.payee = (f.get("payee") or "").strip() or L.clean_payee(t.description)
    t.account_id = int(f.get("account_id"))
    t.envelope_id = int(f["envelope_id"]) if f.get("envelope_id") else None
    t.category_id = int(f["category_id"]) if f.get("category_id") else None
    t.notes = f.get("notes", "")
    if kind == "gasto":
        t.amount = -amt
        t.to_account_id = t.to_amount = t.to_envelope_id = None
    elif kind == "ingreso":
        t.amount = amt
        t.to_account_id = t.to_amount = t.to_envelope_id = None
    else:
        if not f.get("to_account_id"):
            raise ValueError("Elige la cuenta destino.")
        t.to_account_id = int(f["to_account_id"])
        t.to_envelope_id = int(f["to_envelope_id"]) if f.get("to_envelope_id") else None
        if t.to_account_id == t.account_id and t.to_envelope_id == t.envelope_id:
            raise ValueError("El origen y el destino son iguales.")
        t.amount = -amt
        src, dst = db.get(Account, t.account_id), db.get(Account, t.to_account_id)
        if src.currency != dst.currency:
            ta = abs(L.to_cents(f.get("to_amount")))
            if not ta:
                ta = int(round(amt / xrate)) if dst.currency == "USD" else int(round(amt * xrate))
            t.to_amount = ta
        else:
            t.to_amount = amt
    if kind != "transferencia" and not t.category_id:
        r = L.find_rule(L.active_rules(db), t.description)
        if r:
            t.category_id = r.category_id
            if r.payee:
                t.payee = r.payee
    return t


@app.get("/movimientos/nuevo", response_class=HTMLResponse)
def tx_new(request: Request, db: Session = Depends(get_db), kind: str = "gasto", cuenta: str = ""):
    cuenta = _int(cuenta)
    t = Transaction(kind=kind, date=date.today(), description="", amount=0, account_id=cuenta or None)
    return render(request, "tx_form.html", t=t, new=True, rate=L.usd_rate(db), **catalogs(db))


@app.post("/movimientos/nuevo")
async def tx_create(request: Request, db: Session = Depends(get_db)):
    f = dict(await request.form(max_fields=100000))
    t = Transaction(created_by=request.session["user"]["name"])
    try:
        tx_from_form(t, db, f)
    except (ValueError, TypeError) as e:
        t2 = Transaction(kind=f.get("kind", "gasto"), date=date.today(), description=f.get("description", ""), amount=0)
        return render(request, "tx_form.html", t=t2, new=True, error=str(e), **catalogs(db))
    db.add(t); db.commit()
    flash(request, "Movimiento guardado.")
    if f.get("otro"):
        return go(f"/movimientos/nuevo?kind={t.kind}&cuenta={t.account_id}")
    return go(f.get("back") or "/movimientos?mes=" + t.date.strftime("%Y-%m"))


@app.get("/movimientos/{tid}", response_class=HTMLResponse)
def tx_edit(request: Request, tid: int, db: Session = Depends(get_db)):
    t = db.get(Transaction, tid) or (_ for _ in ()).throw(HTTPException(404))
    return render(request, "tx_form.html", t=t, new=False, back=request.headers.get("referer", ""), rate=L.usd_rate(db), **catalogs(db))


@app.post("/movimientos/{tid}")
async def tx_update(request: Request, tid: int, db: Session = Depends(get_db)):
    t = db.get(Transaction, tid)
    f = dict(await request.form(max_fields=100000))
    if f.get("borrar"):
        db.delete(t); db.commit()
        flash(request, "Movimiento borrado.")
        return go(f.get("back") or "/movimientos")
    try:
        tx_from_form(t, db, f)
    except (ValueError, TypeError) as e:
        db.rollback()
        return render(request, "tx_form.html", t=db.get(Transaction, tid), new=False, error=str(e), **catalogs(db))
    db.commit()
    flash(request, "Cambios guardados.")
    return go(f.get("back") or "/movimientos?mes=" + t.date.strftime("%Y-%m"))


@app.post("/movimientos/categoria/{tid}")
def tx_set_category(tid: int, db: Session = Depends(get_db), category_id: str = Form("")):
    t = db.get(Transaction, tid)
    t.category_id = int(category_id) if category_id else None
    db.commit()
    return JSONResponse({"ok": True})


# ---------------- cuentas ----------------
SHARED = "Compartida"


def _owners(db):
    return [u.display_name for u in db.scalars(select(User).order_by(User.id))]


def account_owner(a, owners, by_name=None):
    """Titular de la cuenta: el elegido; si no, el de su gemela en pesos (TC X USD → TC X);
    si no, se deduce del nombre (TC Carmen → Carmen, TC Ale → Alejandro)."""
    if a.owner:
        return a.owner
    if by_name and a.name.upper().endswith(" USD"):
        twin = by_name.get(a.name[:-4].strip())
        if twin and twin.owner:
            return twin.owner
    words = set(re.split(r"[^A-Z0-9]+", L.norm(a.name)))
    for o in owners:
        no = L.norm(o)
        if no in words or (len(no) >= 3 and any(len(w) >= 3 and no.startswith(w) for w in words if w not in ("TC", "USD", "DOP"))):
            return o
    return ""
@app.get("/cuentas", response_class=HTMLResponse)
def accounts_page(request: Request, db: Session = Depends(get_db), mes: str = ""):
    ym = mes or L.current_month()
    om = L.opening_month(db)
    months = [m for m in (L.shift_month(ym, -i) for i in range(11, -1, -1)) if m >= om] or [ym]
    accounts = [a for a in db.scalars(select(Account).order_by(Account.archived, Account.sort, Account.name)) if not L.is_system(a)]
    ends = {m: L.account_balances(db, L.month_bounds(m)[1]) for m in months}
    rows = []
    owners = _owners(db)
    for kind in ("corriente", "ahorro", "nomina", "tarjeta"):
        accs = [a for a in accounts if a.kind == kind]
        if not accs:
            continue
        row = {"label": KIND_LABEL[kind], "accounts": accs}
        if kind == "tarjeta":  # subdividir por titular
            by_name = {a.name: a for a in accs}
            subs = []
            for o in owners + [SHARED, ""]:
                g = [a for a in accs if (account_owner(a, owners, by_name) or "") == o]
                if g:
                    subs.append({"label": f"Tarjetas de {o}" if o and o != SHARED else ("Compartidas" if o else "Otras tarjetas"), "accounts": g})
            row["subs"] = subs
        rows.append(row)
    return render(request, "accounts.html", rows=rows, months=months, ends=ends, ym=ym, om=om,
                  bal=L.account_balances(db), ebal=L.envelope_balances(db))


@app.get("/cuentas/nueva", response_class=HTMLResponse)
def account_new(request: Request, db: Session = Depends(get_db)):
    return render(request, "account_form.html", owners=_owners(db), a=Account(kind="corriente", currency="DOP", opening_balance=0,
                                                         opening_date=date.today()), new=True)


@app.get("/cuentas/{aid}/editar", response_class=HTMLResponse)
def account_edit(request: Request, aid: int, db: Session = Depends(get_db)):
    return render(request, "account_form.html", owners=_owners(db), a=db.get(Account, aid), new=False)


@app.post("/cuentas/guardar")
async def account_save(request: Request, db: Session = Depends(get_db)):
    f = await request.form(max_fields=100000)
    a = db.get(Account, int(f["id"])) if f.get("id") else Account()
    a.name = f["name"].strip()
    a.kind = f["kind"]
    a.currency = f["currency"]
    a.opening_balance = L.to_cents(f.get("opening_balance"))
    a.opening_date = date.fromisoformat(f.get("opening_date") or "2025-12-31")
    a.archived = bool(f.get("archived"))
    a.sort = int(f.get("sort") or 0)
    a.owner = (f.get("owner") or "").strip() or None
    if not a.id:
        db.add(a)
    db.flush()
    # sobres
    for k, v in f.items():
        if k.startswith("env_name_"):
            eid = int(k[9:])
            e = db.get(Envelope, eid)
            if f.get(f"env_del_{eid}"):
                used = db.scalar(select(func.count(Transaction.id)).where(
                    or_(Transaction.envelope_id == eid, Transaction.to_envelope_id == eid)))
                if used:
                    flash(request, f"El sobre {e.name} tiene movimientos; no se puede borrar.")
                else:
                    db.delete(e)
                continue
            e.name = v.strip()
            e.opening_balance = L.to_cents(f.get(f"env_open_{eid}"))
            e.goal = L.to_cents(f.get(f"env_goal_{eid}"))
    if f.get("new_env_name", "").strip():
        db.add(Envelope(account_id=a.id, name=f["new_env_name"].strip(),
                        opening_balance=L.to_cents(f.get("new_env_open")), goal=L.to_cents(f.get("new_env_goal"))))
    db.commit()
    flash(request, "Cuenta guardada.")
    return go(f"/cuentas/{a.id}")


@app.get("/cuentas/{aid}", response_class=HTMLResponse)
def account_detail(request: Request, aid: int, db: Session = Depends(get_db), mes: str = ""):
    a = db.get(Account, aid)
    ym = mes or L.current_month()
    aom = a.opening_date.strftime("%Y-%m")
    months = [m for m in (L.shift_month(ym, -i) for i in range(11, -1, -1)) if m >= aom] or [ym]
    summary = L.monthly_account_summary(db, a, months)
    s, e = L.month_bounds(ym)
    txs = list(db.scalars(select(Transaction).where(
        or_(Transaction.account_id == aid, Transaction.to_account_id == aid),
        Transaction.date >= s, Transaction.date <= e).order_by(Transaction.date.desc(), Transaction.id.desc())))
    return render(request, "account_detail.html", a=a, summary=summary, txs=txs, ym=ym, aom=aom,
                  bal=L.account_balances(db).get(aid, 0), ebal=L.envelope_balances(db),
                  prev=L.shift_month(ym, -1), next=L.shift_month(ym, 1))


@app.get("/saldos-iniciales", response_class=HTMLResponse)
def opening_page(request: Request, db: Session = Depends(get_db)):
    accounts = list(db.scalars(select(Account).where(Account.archived.is_(False)).order_by(Account.sort, Account.name)))
    loose = {a.id: a.opening_balance - sum(e.opening_balance for e in a.envelopes) for a in accounts if a.envelopes}
    from collections import Counter
    odate = Counter(a.opening_date for a in accounts).most_common(1)[0][0] if accounts else date(2026, 12, 31)
    return render(request, "opening.html", accounts=accounts, loose=loose, odate=odate)


@app.post("/saldos-iniciales")
async def opening_save(request: Request, db: Session = Depends(get_db)):
    f = await request.form(max_fields=100000)
    od = date.fromisoformat(f.get("opening_date") or "2026-12-31")
    for a in db.scalars(select(Account).where(Account.archived.is_(False))):
        own = f.get(f"date_{a.id}")
        a.opening_date = date.fromisoformat(own) if own else od
        if a.envelopes:
            tot = L.to_cents(f.get(f"loose_{a.id}"))
            for e in a.envelopes:
                e.opening_balance = L.to_cents(f.get(f"env_{e.id}"))
                tot += e.opening_balance
            a.opening_balance = tot
        elif f"acc_{a.id}" in f:
            a.opening_balance = L.to_cents(f.get(f"acc_{a.id}"))
    db.commit()
    flash(request, "Saldos iniciales guardados.")
    return go("/cuentas")


# ---------------- presupuesto ----------------
@app.get("/presupuesto", response_class=HTMLResponse)
def budget_page(request: Request, db: Session = Depends(get_db), mes: str = ""):
    ym = mes or L.current_month()
    bv = L.budget_view(db, ym)
    return render(request, "budget.html", bv=bv, ym=ym, prev=L.shift_month(ym, -1), next=L.shift_month(ym, 1),
                  rate=L.usd_rate(db))


@app.post("/presupuesto/monto")
def budget_set(db: Session = Depends(get_db), category_id: int = Form(...), mes: str = Form(...),
               amount: str = Form(...), alcance: str = Form("mes")):
    cents = abs(L.to_cents(amount))
    c = db.get(Category, category_id)
    if alcance == "siempre":
        # los meses anteriores conservan el monto que tenían
        first = db.scalar(select(func.min(Transaction.date)))
        m = first.strftime("%Y-%m") if first else mes
        have = set(db.scalars(select(BudgetAmount.month).where(BudgetAmount.category_id == category_id)))
        while m < mes:
            if m not in have:
                db.add(BudgetAmount(category_id=category_id, month=m, amount=c.default_budget))
            m = L.shift_month(m, 1)
        c.default_budget = cents
        # desde este mes en adelante: usar el nuevo monto
        db.execute(delete(BudgetAmount).where(BudgetAmount.category_id == category_id, BudgetAmount.month >= mes))
    else:
        b = db.scalar(select(BudgetAmount).where(BudgetAmount.category_id == category_id, BudgetAmount.month == mes))
        if b:
            b.amount = cents
        else:
            db.add(BudgetAmount(category_id=category_id, month=mes, amount=cents))
    db.commit()
    return go(f"/presupuesto?mes={mes}#c{category_id}")


# ---------------- categorías ----------------
@app.get("/categorias", response_class=HTMLResponse)
def categories_page(request: Request, db: Session = Depends(get_db)):
    counts = dict(db.execute(select(Transaction.category_id, func.count(Transaction.id)).group_by(Transaction.category_id)).all())
    return render(request, "categories.html", counts=counts, **catalogs(db))


@app.post("/categorias/guardar")
async def categories_save(request: Request, db: Session = Depends(get_db)):
    f = await request.form(max_fields=100000)
    action = f.get("action")
    if action == "nuevo_grupo" and f.get("name", "").strip():
        db.add(CategoryGroup(name=f["name"].strip(), sort=int(f.get("sort") or 99), color=f.get("color") or "#6366f1",
                             income=bool(f.get("income"))))
    elif action == "nueva_cat" and f.get("name", "").strip():
        db.add(Category(group_id=int(f["group_id"]), name=f["name"].strip(),
                        default_budget=abs(L.to_cents(f.get("default_budget"))), sort=99))
    elif action == "editar_grupo":
        g = db.get(CategoryGroup, int(f["id"]))
        g.name, g.sort, g.color = f["name"].strip(), int(f.get("sort") or 0), f.get("color") or g.color
        g.income = bool(f.get("income"))
    elif action == "editar_cat":
        c = db.get(Category, int(f["id"]))
        c.name = f["name"].strip()
        c.group_id = int(f["group_id"])
        c.archived = bool(f.get("archived"))
    elif action == "borrar_cat":
        c = db.get(Category, int(f["id"]))
        n = db.scalar(select(func.count(Transaction.id)).where(Transaction.category_id == c.id))
        if n:
            c.archived = True
            flash(request, f"«{c.name}» tiene {n} movimientos: la archivé en vez de borrarla.")
        else:
            db.execute(delete(Rule).where(Rule.category_id == c.id))
            db.execute(delete(BudgetAmount).where(BudgetAmount.category_id == c.id))
            db.delete(c)
    db.commit()
    return go("/categorias")


# ---------------- reglas ----------------
@app.get("/reglas", response_class=HTMLResponse)
def rules_page(request: Request, db: Session = Depends(get_db)):
    rules = list(db.scalars(select(Rule).order_by(Rule.sort, Rule.id)))
    pending = db.scalar(select(func.count(Transaction.id)).where(Transaction.category_id.is_(None),
                                                                  Transaction.kind != "transferencia"))
    return render(request, "rules.html", rules=rules, pending=pending, **catalogs(db))


@app.post("/reglas/guardar")
async def rules_save(request: Request, db: Session = Depends(get_db)):
    f = await request.form(max_fields=100000)
    action = f.get("action")
    if action == "nueva" and f.get("keyword", "").strip() and f.get("category_id"):
        db.add(Rule(keyword=f["keyword"].strip(), category_id=int(f["category_id"]), payee=f.get("payee", "").strip(),
                    sort=int(f.get("sort") or 50)))
        flash(request, "Regla creada.")
    elif action == "borrar":
        db.delete(db.get(Rule, int(f["id"])))
    elif action == "toggle":
        r = db.get(Rule, int(f["id"])); r.active = not r.active
    elif action == "aplicar":
        txs = db.scalars(select(Transaction).where(Transaction.category_id.is_(None), Transaction.kind != "transferencia"))
        n = L.apply_rules_to(db, txs)
        flash(request, f"Se categorizaron {n} movimientos.")
    db.commit()
    return go("/reglas")


# ---------------- importar ----------------
TMP = os.path.join(DATA_DIR, "tmp")
os.makedirs(TMP, exist_ok=True)


def _clean_tmp(days: int = 7):
    """Borra los archivos subidos temporalmente (PDF/Excel) que tengan más de una semana."""
    limit = datetime.now().timestamp() - days * 86400
    for name in os.listdir(TMP):
        path = os.path.join(TMP, name)
        try:
            if os.path.isfile(path) and os.path.getmtime(path) < limit:
                os.remove(path)
        except OSError:
            pass


_clean_tmp()


@app.get("/importar", response_class=HTMLResponse)
def import_page(request: Request, db: Session = Depends(get_db)):
    profiles = list(db.scalars(select(ImportProfile).order_by(ImportProfile.name)))
    return render(request, "import.html", profiles=profiles, **catalogs(db))


@app.post("/importar/subir", response_class=HTMLResponse)
async def import_upload(request: Request, db: Session = Depends(get_db), file: UploadFile = File(...),
                        profile_id: str = Form("")):
    data = await file.read()
    token = uuid.uuid4().hex
    with open(os.path.join(TMP, token), "wb") as fh:
        fh.write(data)
    rows = L.read_table(file.filename, data)
    p = db.get(ImportProfile, int(profile_id)) if profile_id else None
    if p is None:
        p = ImportProfile(name="", account_id=None, skip_rows=1, date_col=0, desc_col=1, amount_col=2, debit_col=2,
                          credit_col=3, amount_mode="single", date_format="%d/%m/%Y", invert_sign=False, decimal_comma=False)
    ncols = max((len(r) for r in rows[:30]), default=0)
    return render(request, "import_map.html", token=token, filename=file.filename, rows=rows[:15], ncols=ncols,
                  p=p, **catalogs(db))


def profile_from_form(f, db) -> ImportProfile:
    p = db.get(ImportProfile, int(f["profile_id"])) if f.get("profile_id") else ImportProfile()
    p.account_id = int(f["account_id"])
    p.skip_rows = int(f.get("skip_rows") or 0)
    p.date_col = int(f["date_col"]); p.desc_col = int(f["desc_col"])
    p.date_format = f.get("date_format") or "%d/%m/%Y"
    p.amount_mode = f.get("amount_mode", "single")
    p.amount_col = int(f.get("amount_col") or 0)
    p.debit_col = int(f.get("debit_col") or 0); p.credit_col = int(f.get("credit_col") or 0)
    p.invert_sign = bool(f.get("invert_sign")); p.decimal_comma = bool(f.get("decimal_comma"))
    return p


@app.post("/importar/vista", response_class=HTMLResponse)
async def import_preview(request: Request, db: Session = Depends(get_db)):
    f = await request.form(max_fields=100000)
    p = profile_from_form(f, db)
    if f.get("save_name", "").strip():
        p.name = f["save_name"].strip()
        if not p.id:
            db.add(p)
        db.commit()
    data = open(os.path.join(TMP, f["token"]), "rb").read()
    rows = L.read_table(f["filename"], data)
    items = L.parse_with_profile(rows, p)
    existing = set(db.scalars(select(Transaction.import_key).where(Transaction.import_key.in_([i["key"] for i in items]))))
    # también detectar duplicados contra movimientos manuales (misma cuenta, fecha y monto)
    rules = L.active_rules(db)
    for i in items:
        # ya registrado a mano o por la nómina: misma cuenta y monto, con hasta 5 días de diferencia
        d0, d1 = i["date"] - timedelta(days=5), i["date"] + timedelta(days=5)
        i["dup"] = i["key"] in existing or bool(db.scalar(select(func.count(Transaction.id)).where(
            or_((Transaction.account_id == p.account_id) & (Transaction.amount == i["amount"]),
                (Transaction.to_account_id == p.account_id) & (Transaction.to_amount == i["amount"])),
            Transaction.date >= d0, Transaction.date <= d1)))
        r = L.find_rule(rules, i["description"])
        i["category_id"] = r.category_id if r else None
    acc = db.get(Account, p.account_id)
    return render(request, "import_preview.html", items=items, token=f["token"], acc=acc, **catalogs(db))


@app.post("/importar/confirmar")
async def import_confirm(request: Request, db: Session = Depends(get_db)):
    f = await request.form(max_fields=100000)
    account_id = int(f["account_id"])
    n = 0
    batch = "imp-" + uuid.uuid4().hex[:8]
    rules = L.active_rules(db)
    for k in f.keys():
        if not k.startswith("inc_"):
            continue
        i = k[4:]
        desc = f[f"desc_{i}"]
        amt = int(f[f"amt_{i}"])
        cat = f.get(f"cat_{i}")
        r = L.find_rule(rules, desc)
        db.add(Transaction(date=date.fromisoformat(f[f"date_{i}"]), kind="gasto" if amt < 0 else "ingreso",
                           description=desc, payee=(r.payee if r and r.payee else L.clean_payee(desc)),
                           account_id=account_id, amount=amt, category_id=int(cat) if cat else None,
                           envelope_id=int(f["envelope_id"]) if f.get("envelope_id") else None,
                           import_key=f[f"key_{i}"], batch=batch, created_by=request.session["user"]["name"]))
        n += 1
    db.commit()
    try:
        os.remove(os.path.join(TMP, f["token"]))
    except OSError:
        pass
    flash(request, f"Importados {n} movimientos.")
    return go(f"/cuentas/{account_id}")


def account_lookup(db):
    """nombre normalizado -> (cuenta, sobre). Acepta 'Cuenta' o 'Cuenta · Sobre'."""
    m = {}
    for a in db.scalars(select(Account)):
        m[L.norm(a.name)] = (a, None)
        for e in a.envelopes:
            m[L.norm(f"{a.name} · {e.name}")] = (a, e)
            m[L.norm(f"{a.name} - {e.name}")] = (a, e)
    return m


@app.post("/importar/masiva", response_class=HTMLResponse)
async def bulk_upload(request: Request, db: Session = Depends(get_db), file: UploadFile = File(...)):
    try:
        rows = L.read_bulk_workbook(await file.read())
    except Exception as e:  # archivo dañado o que no es Excel
        flash(request, f"No pude leer el archivo: {e}")
        return go("/importar")
    if not rows:
        flash(request, "No encontré hojas con las columnas Fecha, Descripción, Monto y Cuenta.")
        return go("/importar")
    rows, n_ok, n_dup, n_err = prepare_bulk(db, rows)
    return render(request, "import_bulk.html", rows=rows, n_ok=n_ok, n_dup=n_dup, n_err=n_err,
                  filename=file.filename, **catalogs(db))


def _find_dup(db, a, r, used):
    """¿Ya está en la app? Cada movimiento existente solo puede «tapar» una fila (uno a uno).
    Mismo import_key, o misma cuenta y monto a ±5 días. Un pago/transferencia que entra a la cuenta
    (p. ej. Misceláneos → tarjeta) se busca a ±10 días, porque el banco puede aplicarlo días después."""
    ids = [i for i in db.scalars(select(Transaction.id).where(Transaction.import_key == r["key"])) if i not in used]
    if not ids:
        d5, d10 = timedelta(days=5), timedelta(days=10)
        q = (select(Transaction).where(or_(
                (Transaction.account_id == a.id) & (Transaction.amount == r["amount"])
                & (Transaction.date >= r["date"] - d5) & (Transaction.date <= r["date"] + d5),
                (Transaction.to_account_id == a.id) & (Transaction.to_amount == r["amount"])
                & (Transaction.date >= r["date"] - d10) & (Transaction.date <= r["date"] + d10))))
        cands = [t for t in db.scalars(q) if t.id not in used]
        cands.sort(key=lambda t: abs((t.date - r["date"]).days))
        ids = [t.id for t in cands]
    if ids:
        used.add(ids[0])
        r["dup_of"] = ids[0]
        return True
    return False


def prepare_bulk(db, rows):
    """Valida cada fila (cuenta, fecha, monto, categoría), sugiere categoría y marca duplicados."""
    accs = account_lookup(db)
    cats = {L.norm(c.name): c for c in db.scalars(select(Category))}
    rules, hist = L.active_rules(db), L.history_json(db)
    seen, used = {}, set()
    for r in rows:
        r["error"], r["warn"] = "", ""
        a, e = accs.get(L.norm(r["account"]), (None, None))
        r["acc"], r["env"] = a, e
        if not r["date"]:
            r["error"] = "Fecha no válida"
        elif r["amount"] in (None, 0):
            r["error"] = "Sin monto"
        elif not a:
            r["error"] = f"Cuenta «{r['account'] or 'vacía'}» no existe en la app"
        elif (r.get("posted") or r["date"]) <= a.opening_date:  # en estados de tarjeta cuenta la fecha de posteo
            r["error"] = f"Fecha anterior al saldo inicial ({a.opening_date.strftime('%d/%m/%Y')})"
        r["category_id"] = None
        if r["category"]:
            c = cats.get(L.norm(r["category"]))
            if c:
                r["category_id"] = c.id
            else:
                r["warn"] = f"Categoría «{r['category']}» no existe"
        if not r["category_id"] and r["description"]:
            rule = L.find_rule(rules, r["description"])
            if rule:
                r["category_id"] = rule.category_id
            else:
                best = max(hist, key=lambda h: L.match_score(r["description"], h["kw"]), default=None)
                if best and L.match_score(r["description"], best["kw"]) >= 0.8:
                    r["category_id"] = best["c"]
        r["dup"] = False
        if not r["error"]:
            base = (a.id, r["date"], r["amount"], L.norm(r["description"]))
            seen[base] = seen.get(base, 0) + 1
            r["key"] = L.import_key(a.id, r["date"], r["amount"], r["description"], seen[base])
            r["dup"] = _find_dup(db, a, r, used)
    rows.sort(key=lambda r: (bool(r["error"]), r["dup"], r["date"] or date.min))
    ok = [r for r in rows if not r["error"]]
    return rows, len(ok), sum(r["dup"] for r in ok), len(rows) - len(ok)


# ---------------- estado de cuenta de tarjeta (PDF) ----------------
def _guess_accounts(db, info):
    """Primera vez que se sube una tarjeta: sugerir las cuentas por marca y moneda."""
    brand = L.norm(info.get("brand") or "")
    key = "AMEX" if "AMERICAN" in brand else ("VISA" if "VISA" in brand else ("MASTER" if "MASTER" in brand else ""))
    cards = list(db.scalars(select(Account).where(Account.kind == "tarjeta", Account.archived.is_(False)).order_by(Account.sort)))
    pick = lambda cur: next((a.id for a in cards if a.currency == cur and key and key in L.norm(a.name)), None)
    return pick("DOP"), pick("USD")


@app.post("/importar/estado")
async def statement_upload(request: Request, db: Session = Depends(get_db), file: UploadFile = File(...)):
    from .statement import parse_statement_pdf
    data = await file.read()
    try:
        info = parse_statement_pdf(data)
    except Exception as e:
        flash(request, f"No pude leer el PDF: {e}")
        return go("/importar")
    if not info["card"] or not any(s["rows"] for s in info["sections"].values()):
        flash(request, "No encontré transacciones en ese PDF. ¿Es el estado de cuenta de la tarjeta?")
        return go("/importar")
    token = uuid.uuid4().hex
    _clean_tmp()
    with open(os.path.join(TMP, token + ".pdf"), "wb") as fh:
        fh.write(data)
    card = db.scalar(select(StatementCard).where(StatementCard.last4 == info["card"]))
    if not card:
        return go(f"/importar/estado/{token}/cuentas")
    return go(f"/importar/estado/{token}")


def _load_statement(token):
    from .statement import parse_statement_pdf
    path = os.path.join(TMP, os.path.basename(token) + ".pdf")
    return parse_statement_pdf(open(path, "rb").read())


@app.get("/importar/estado/{token}/cuentas", response_class=HTMLResponse)
def statement_map(request: Request, token: str, db: Session = Depends(get_db)):
    info = _load_statement(token)
    card = db.scalar(select(StatementCard).where(StatementCard.last4 == info["card"]))
    dop, usd = (card.dop_account_id, card.usd_account_id) if card else _guess_accounts(db, info)
    cards = list(db.scalars(select(Account).where(Account.kind == "tarjeta", Account.archived.is_(False)).order_by(Account.sort)))
    return render(request, "statement_map.html", info=info, token=token, dop=dop, usd=usd, cards=cards)


@app.post("/importar/estado/{token}/cuentas")
async def statement_map_save(request: Request, token: str, db: Session = Depends(get_db)):
    f = await request.form()
    info = _load_statement(token)
    card = db.scalar(select(StatementCard).where(StatementCard.last4 == info["card"])) or StatementCard(last4=info["card"])
    card.label = info.get("product") or ""
    card.dop_account_id = int(f["dop"]) if f.get("dop") else None
    card.usd_account_id = int(f["usd"]) if f.get("usd") else None
    db.add(card); db.commit()
    return go(f"/importar/estado/{token}")


PAY_RE = __import__("re").compile(r"\bPAGOS?\b")
BEFORE_APP = "antes"


def _default_source(db, card, when, sources):
    """De qué cuenta salió el pago: la última que pagó esta tarjeta; si no, Misceláneos.
    Si esa cuenta empieza después de la fecha del pago, el dinero salió antes de usar la app."""
    last = db.scalar(select(Transaction.account_id).where(Transaction.to_account_id == card.id,
                     Transaction.kind == "transferencia").order_by(Transaction.date.desc()).limit(1))
    src = next((a for a in sources if a.id == last), None) or next((a for a in sources if "MISCEL" in L.norm(a.name)), None)
    if not src or src.opening_date >= when:
        return BEFORE_APP
    return src.id


def _before_app_account(db, currency):
    """Cuenta archivada (no cuenta en patrimonio) para pagos hechos con dinero de antes de empezar la app."""
    name = L.SYSTEM_PREFIX + (" USD" if currency == "USD" else "")
    a = db.scalar(select(Account).where(Account.name == name))
    if not a:
        a = Account(name=name, kind="corriente", currency=currency, opening_balance=0,
                    opening_date=date(2000, 1, 1), archived=True, sort=999)
        db.add(a); db.flush()
    return a


@app.post("/importar/estado/{token}/iniciar")
async def statement_start_card(request: Request, token: str, db: Session = Depends(get_db)):
    """Empezar la tarjeta con este estado: saldo inicial = balance del corte anterior según el banco."""
    f = await request.form()
    info = _load_statement(token)
    card = db.scalar(select(StatementCard).where(StatementCard.last4 == info["card"]))
    cur = f.get("cur")
    sec = info["sections"].get(cur)
    aid = card and (card.dop_account_id if cur == "DOP" else card.usd_account_id)
    acc = db.get(Account, aid) if aid else None
    cut = info["cut_date"]
    if acc and sec and sec["rows"] and cut and "prev" in sec and not db.scalar(select(func.count(Transaction.id)).where(
            or_(Transaction.account_id == acc.id, Transaction.to_account_id == acc.id), Transaction.date <= cut)):
        acc.opening_balance = -sec["prev"]
        acc.opening_date = min(r["date"] for r in sec["rows"]) - timedelta(days=1)
        db.commit()
        flash(request, f"{acc.name}: saldo inicial {L.money(acc.opening_balance, acc.currency)} al "
                       f"{acc.opening_date.strftime('%d/%m/%Y')} (balance del corte anterior).")
    return go(f"/importar/estado/{token}")


@app.get("/importar/estado/{token}", response_class=HTMLResponse)
def statement_preview(request: Request, token: str, db: Session = Depends(get_db)):
    info = _load_statement(token)
    card = db.scalar(select(StatementCard).where(StatementCard.last4 == info["card"]))
    if not card:
        return go(f"/importar/estado/{token}/cuentas")
    accmap = {"DOP": db.get(Account, card.dop_account_id) if card.dop_account_id else None,
              "USD": db.get(Account, card.usd_account_id) if card.usd_account_id else None}
    cut = info["cut_date"]
    rows = []
    for cur, sec in info["sections"].items():
        acc = accmap.get(cur)
        for r in sec["rows"]:
            rows.append({"sheet": cur, "row": r["n"], "date": r["date"], "posted": r.get("posted"),
                         "description": L.smart_title(r["description"]),
                         "amount": -r["bank_amount"],  # en el estado: + cargo, - pago; en la app al revés
                         "account": acc.name if acc else f"(sin cuenta para {cur})", "category": "",
                         "notes": f"Estado {info['card']} · corte {cut.strftime('%d/%m/%Y') if cut else ''}"})
    rows, n_ok, n_dup, n_err = prepare_bulk(db, rows)
    # pagos a la tarjeta: son transferencias desde otra cuenta, no ingresos
    sources = [a for a in db.scalars(select(Account).where(Account.archived.is_(False), Account.kind != "tarjeta")
                                     .order_by(Account.sort, Account.name))]
    # un pago por el mismo monto que una compra del mismo estado (±7 días) la compensa:
    # se importa con la misma categoría de la compra, así el gasto neto queda en 0
    charges = [r for r in rows if not r["error"] and not r["dup"] and r["amount"] < 0]
    for i, r in enumerate(rows):
        r["idx"] = i + 1  # mismo número que loop.index en la plantilla
        if not r["error"] and r["amount"] > 0 and PAY_RE.search(L.norm(r["description"])):
            twin = None
            if not r["dup"]:
                cands = [c for c in charges if c["acc"].id == r["acc"].id and -c["amount"] == r["amount"]
                         and abs((c["date"] - r["date"]).days) <= 7 and not c.get("twin_of")]
                twin = min(cands, key=lambda c: abs((c["date"] - r["date"]).days)) if cands else None
            if twin:
                twin["twin_of"] = r
                r["twin"] = twin
                r["category_id"] = twin["category_id"]
            else:
                r["pay"] = True
                r["src"] = _default_source(db, r["acc"], r["date"], sources)
    # cuadre con el banco
    recon = []
    for cur, sec in info["sections"].items():
        acc = accmap.get(cur)
        before = L.account_balances(db, cut).get(acc.id, 0) if acc and cut else None
        new = sum(r["amount"] for r in rows if r["sheet"] == cur and not r["error"] and not r["dup"])
        early = [r for r in rows if r["sheet"] == cur and r["error"].startswith("Fecha anterior")]
        # se puede empezar con este estado si la tarjeta no tiene movimientos hasta la fecha de corte
        can_start = bool(acc and early and cut and "prev" in sec and not db.scalar(
            select(func.count(Transaction.id)).where(or_(Transaction.account_id == acc.id, Transaction.to_account_id == acc.id),
                                                     Transaction.date <= cut)))
        first = min(r["date"] for r in sec["rows"]) if sec["rows"] else None
        recon.append({"cur": cur, "acc": acc, "sec": sec, "before": before,
                      "after": before + new if before is not None else None,
                      "bank": -sec["balance"] if "balance" in sec else None,
                      "early": len(early), "can_start": can_start,
                      "start_date": first - timedelta(days=1) if first else None,
                      "start_bal": -sec["prev"] if "prev" in sec else None})
    return render(request, "import_bulk.html", rows=rows, n_ok=n_ok, n_dup=n_dup, n_err=n_err, recon=recon, info=info,
                  sources=sources, token=token, filename=f"Estado {info.get('product') or ''} ****{info['card']} · corte "
                                       f"{cut.strftime('%d/%m/%Y') if cut else ''}", **catalogs(db))


@app.post("/importar/masiva/confirmar")
async def bulk_confirm(request: Request, db: Session = Depends(get_db)):
    f = await request.form(max_fields=100000)
    batch = "mas-" + uuid.uuid4().hex[:8]
    who = request.session["user"]["name"]
    n = 0
    for k in f.keys():
        if not k.startswith("inc_"):
            continue
        i = k[4:]
        amt = int(f[f"amt_{i}"])
        desc = f[f"desc_{i}"]
        cat = f.get(f"cat_{i}") or (f.get(f"cat_{f.get(f'twin_{i}')}") if f.get(f"twin_{i}") else None)
        src = f.get(f"src_{i}")
        if src:  # pago a tarjeta: transferencia desde otra cuenta
            card = db.get(Account, int(f[f"acc_{i}"]))
            sacc = _before_app_account(db, card.currency) if src == BEFORE_APP else db.get(Account, int(src))
            out = amt
            if sacc.currency != card.currency:
                rate = L.usd_rate(db)
                out = int(round(amt * rate)) if card.currency == "USD" else int(round(amt / rate))
            db.add(Transaction(date=date.fromisoformat(f[f"date_{i}"]), kind="transferencia", description=desc,
                               payee=L.clean_payee(desc), account_id=sacc.id, amount=-out,
                               to_account_id=card.id, to_amount=amt, notes=f.get(f"notes_{i}", ""),
                               import_key=f[f"key_{i}"], batch=batch, created_by=who))
            n += 1
            continue
        db.add(Transaction(date=date.fromisoformat(f[f"date_{i}"]), kind="gasto" if amt < 0 else "ingreso",
                           description=desc, payee=L.clean_payee(desc), account_id=int(f[f"acc_{i}"]),
                           envelope_id=int(f[f"env_{i}"]) if f.get(f"env_{i}") else None, amount=amt,
                           category_id=int(cat) if cat else None, notes=f.get(f"notes_{i}", ""),
                           import_key=f[f"key_{i}"], batch=batch, created_by=who))
        n += 1
    db.commit()
    flash(request, f"Carga masiva: {n} movimientos importados.")
    return go("/movimientos?mes=todos")


@app.get("/importar/plantilla")
def bulk_template(db: Session = Depends(get_db)):
    from .template_xlsx import build_template
    path = build_template(db, os.path.join(TMP, "Carga_masiva_movimientos.xlsx"))
    return FileResponse(path, filename="Carga_masiva_movimientos.xlsx")


@app.post("/importar/actualizar-listas")
async def bulk_refresh_lists(request: Request, db: Session = Depends(get_db), file: UploadFile = File(...)):
    from .template_xlsx import refresh_lists, names_from_db
    name = file.filename or "Carga_masiva.xlsx"
    try:
        out = refresh_lists(await file.read(), *names_from_db(db), keep_vba=name.lower().endswith(".xlsm"))
    except Exception as e:
        flash(request, f"No pude actualizar el archivo: {e}")
        return go("/importar")
    media = "application/vnd.ms-excel.sheet.macroEnabled.12" if name.lower().endswith(".xlsm") else \
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return StreamingResponse(iter([out]), media_type=media,
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.post("/importar/perfil/borrar")
def import_profile_delete(request: Request, db: Session = Depends(get_db), id: int = Form(...)):
    db.delete(db.get(ImportProfile, id)); db.commit()
    return go("/importar")


# ---------------- nómina ----------------
@app.get("/nomina", response_class=HTMLResponse)
def payroll_page(request: Request, db: Session = Depends(get_db)):
    templates = list(db.scalars(select(PayrollTemplate).order_by(PayrollTemplate.sort, PayrollTemplate.name)))
    batches = db.execute(select(Transaction.batch, func.min(Transaction.date), func.count(Transaction.id),
                                func.max(Transaction.description))
                         .where(Transaction.batch.like("nom-%")).group_by(Transaction.batch)
                         .order_by(func.min(Transaction.date).desc()).limit(12)).all()
    names = {str(t.id): t.name for t in templates}
    batches = [(b[0], b[1], b[2], names.get(b[0].split("-")[1], "Quincena")) for b in batches]
    ym = request.query_params.get("mes") or L.current_month()
    status = {t.id: payroll_status(db, t, ym) for t in templates}
    return render(request, "payroll.html", templates=templates, batches=batches, ym=ym, status=status,
                  prev=L.shift_month(ym, -1), next=L.shift_month(ym, 1))


def registered_batch(db, pid: int, ym: str):
    """Si la quincena de ese mes ya se registró: (fecha, cantidad de movimientos, lote)."""
    return db.execute(select(func.min(Transaction.date), func.count(Transaction.id), Transaction.batch)
                      .where(Transaction.batch.like(f"nom-{pid}-{ym}-%")).group_by(Transaction.batch)).first()


def get_draft(db, pid: int, ym: str):
    return db.scalar(select(PayrollDraft).where(PayrollDraft.template_id == pid, PayrollDraft.month == ym))


def payroll_status(db, t, ym):
    reg = registered_batch(db, t.id, ym)
    if reg:
        return {"state": "registrada", "date": reg[0], "n": reg[1]}
    dr = get_draft(db, t.id, ym)
    if dr:
        data = json.loads(dr.data or "{}")
        lines = {str(l.id): l for l in t.lines}
        inc = [k[4:] for k in data if k.startswith("inc_") and L.to_cents(data.get(f"amt_{k[4:]}"))]
        done = [k for k in inc if data.get(f"done_{k}")]
        tin = tout = 0
        for k in inc:
            amt = abs(L.to_cents(data.get(f"amt_{k}")))
            line = lines.get(k)
            kind = line.kind if line else "gasto"
            if (line is None or kind in ("gasto", "transferencia")) and data.get(f"dest_{k}"):
                kind = "ingreso" if (data[f"dest_{k}"] or "").startswith("i") else "gasto"
            if kind in ("ingreso", "entrada"):
                tin += amt
            else:
                tout += amt
        return {"state": "en progreso", "done": len(done), "total": len(inc), "by": dr.updated_by, "at": dr.updated_at,
                "tin": tin, "tout": tout}
    return {"state": "pendiente"}


@app.post("/nomina/{pid}/borrador")
async def payroll_draft_save(request: Request, pid: int, db: Session = Depends(get_db), mes: str = ""):
    data = await request.json()
    dr = get_draft(db, pid, mes)
    if not dr:
        dr = PayrollDraft(template_id=pid, month=mes); db.add(dr)
    dr.data = json.dumps(data)
    dr.updated_by = request.session["user"]["name"]
    dr.updated_at = datetime.now()
    db.commit()
    return JSONResponse({"ok": True, "at": dr.updated_at.strftime("%H:%M"), "by": dr.updated_by})


@app.post("/nomina/{pid}/borrador/borrar")
def payroll_draft_delete(request: Request, pid: int, db: Session = Depends(get_db), mes: str = Form(...)):
    dr = get_draft(db, pid, mes)
    if dr:
        db.delete(dr); db.commit()
    flash(request, "Se descartó el avance; la quincena vuelve a los montos de la plantilla.")
    return go(f"/nomina/{pid}/registrar?mes={mes}")


def _line_dest_currency(line):
    return line.to_account.currency if line.to_account else "DOP"


@app.get("/nomina/{pid}/registrar", response_class=HTMLResponse)
def payroll_register_form(request: Request, pid: int, db: Session = Depends(get_db), mes: str = ""):
    t = db.get(PayrollTemplate, pid)
    ym = mes or L.current_month()
    s, e = L.month_bounds(ym)
    d = e if t.day == 0 else s.replace(day=min(t.day, e.day))
    dr = get_draft(db, pid, ym)
    reg = registered_batch(db, pid, ym)
    return render(request, "payroll_register.html", t=t, d=d, ym=ym, rate=L.usd_rate(db), reg=reg,
                  bal=L.account_balances(db), nominas=_nominas(db, t),
                  draft=(dr.data or "null").replace("</", "<\\/") if dr else "null", draft_info=dr, prev=L.shift_month(ym, -1), next=L.shift_month(ym, 1),
                  **catalogs(db))


def _nominas(db, t):
    """Cuentas de nómina, la del reparto primero."""
    accs = list(db.scalars(select(Account).where(Account.archived.is_(False), Account.kind == "nomina")
                           .order_by(Account.sort, Account.name)))
    if t.account and t.account not in accs:
        accs.insert(0, t.account)
    return sorted(accs, key=lambda a: a.id != t.account_id)


def parse_dest(db, v: str):
    """'gasto' | 'ingreso' | 'a<id>' (cuenta) | 'e<id>' (sobre)  ->  (tipo, cuenta, sobre)"""
    v = (v or "").strip()
    if v in ("gasto", "ingreso", ""):
        return (v or "gasto"), None, None
    if v.startswith("i"):  # ingreso que entra por otra nómina (se integra a este reparto)
        return "ingreso", int(v[1:]), None
    if v.startswith("e"):
        e = db.get(Envelope, int(v[1:]))
        return "transferencia", e.account_id, e.id
    return "transferencia", int(v[1:]), None


@app.post("/nomina/{pid}/registrar")
async def payroll_register(request: Request, pid: int, db: Session = Depends(get_db)):
    t = db.get(PayrollTemplate, pid)
    f = await request.form(max_fields=100000)
    try:
        d = date.fromisoformat((f.get("date") or "").strip())
    except ValueError:
        flash(request, "La fecha de la quincena no es válida. Revísala e intenta de nuevo.")
        return go(f"/nomina/{pid}/registrar?mes={f.get('mes') or ''}")
    ym = f.get("mes") or d.strftime("%Y-%m")
    back = f"/nomina/{pid}/registrar?mes={ym}"
    if registered_batch(db, pid, ym) and not f.get("force"):
        flash(request, "Esta quincena ya está registrada. Marca «Registrar otra vez» si de verdad quieres repetirla.")
        return go(back)
    # cada concepto incluido debe estar marcado como hecho en el banco
    pend = []
    for k in [k[4:] for k in f.keys() if k.startswith("inc_")]:
        if abs(L.to_cents(f.get(f"amt_{k}"))) and not f.get(f"done_{k}"):
            pend.append(f.get(f"desc_{k}") or "línea")
    if pend:
        flash(request, "Falta marcar como hecho en el banco: " + ", ".join(pend[:6]) + ("…" if len(pend) > 6 else ""))
        return go(back)
    rate = L.parse_rate(f.get("rate"), L.usd_rate(db))
    batch = f"nom-{pid}-{ym}-{d.strftime('%d')}-{uuid.uuid4().hex[:4]}"
    who = request.session["user"]["name"]
    save = bool(f.get("update_template"))
    n = 0

    def build(key, kind, acc_id, env_id, amt, desc, cat_id):
        tx = Transaction(date=d, description=desc, payee=L.clean_payee(desc), batch=batch, created_by=who,
                         category_id=cat_id, notes=f"Nómina: {t.name}")
        used_rate = None
        if kind == "ingreso":
            tx.kind, tx.account_id, tx.amount = "ingreso", t.account_id, amt
            if acc_id and acc_id != t.account_id:
                # entra por otra nómina y se une a este reparto: ingreso en esa nómina + paso a la nómina del reparto
                tx.account_id = acc_id
                db.add(Transaction(date=d, kind="transferencia", description=f"{desc} → {t.account.name}",
                                   payee=L.clean_payee(desc), account_id=acc_id, amount=-amt,
                                   to_account_id=t.account_id, to_amount=amt, batch=batch, created_by=who,
                                   notes=f"Nómina: {t.name} · se une al reparto"))
        elif kind == "gasto":
            tx.kind, tx.account_id, tx.amount = "gasto", t.account_id, -amt
        elif kind == "transferencia":
            tx.kind, tx.account_id, tx.amount = "transferencia", t.account_id, -amt
            tx.to_account_id, tx.to_envelope_id = acc_id, env_id
            if db.get(Account, acc_id).currency == "USD":
                lrate = L.parse_rate(f.get(f"rate_{key}"), rate)
                usd = abs(L.to_cents(f.get(f"usd_{key}"))) if f.get(f"usd_{key}") else 0
                tx.to_amount = usd or int(round(amt / lrate))
                if tx.to_amount:
                    tx.notes += f" · RD$ {amt / 100:,.2f} a tasa {amt / tx.to_amount:,.4f}"
                used_rate = round(amt / tx.to_amount, 4) if usd else lrate
            else:
                tx.to_amount = amt
        elif kind == "entrada":  # dinero que entra a la nómina desde otra cuenta
            tx.kind, tx.account_id, tx.amount = "transferencia", acc_id, -amt
            tx.envelope_id = env_id
            tx.to_account_id, tx.to_amount = t.account_id, amt
        return tx, used_rate

    for line in t.lines:
        key = str(line.id)
        kind, acc_id, env_id = line.kind, line.to_account_id, line.to_envelope_id
        if line.kind in ("gasto", "transferencia") and f.get(f"dest_{key}"):
            kind, acc_id, env_id = parse_dest(db, f[f"dest_{key}"])
        cat_id = int(f[f"cat_{key}"]) if f.get(f"cat_{key}") else (None if f"cat_{key}" in f else line.category_id)
        amt = abs(L.to_cents(f.get(f"amt_{key}")))
        desc = (f.get(f"desc_{key}") or line.description).strip()
        used_rate = None
        if f.get(f"inc_{key}") and amt:
            tx, used_rate = build(key, kind, acc_id, env_id, amt, desc, cat_id)
            db.add(tx); n += 1
        if save:
            line.amount, line.description, line.category_id = amt, desc, cat_id
            if line.kind in ("gasto", "transferencia"):
                line.kind, line.to_account_id, line.to_envelope_id = kind, acc_id, env_id
            if used_rate:
                line.rate = used_rate

    # líneas nuevas agregadas en esta quincena
    news = sorted({k.split("_", 1)[1] for k in f.keys() if k.startswith("desc_new")})
    order = max([l.sort for l in t.lines] + [0])
    for key in news:
        desc = (f.get(f"desc_{key}") or "").strip()
        amt = abs(L.to_cents(f.get(f"amt_{key}")))
        if not desc or not amt:
            continue
        kind, acc_id, env_id = parse_dest(db, f.get(f"dest_{key}"))
        cat_id = int(f[f"cat_{key}"]) if f.get(f"cat_{key}") else None
        used_rate = None
        if f.get(f"inc_{key}"):
            tx, used_rate = build(key, kind, acc_id, env_id, amt, desc, cat_id)
            db.add(tx); n += 1
        if f.get(f"keep_{key}"):
            order += 10
            db.add(PayrollLine(template_id=t.id, sort=order, kind=kind, description=desc, amount=amt,
                               category_id=cat_id, to_account_id=acc_id, to_envelope_id=env_id, rate=used_rate))
    dr = get_draft(db, pid, ym)
    if dr:
        db.delete(dr)
    db.commit()
    flash(request, f"Quincena registrada: {n} movimientos.")
    return go(f"/nomina?mes={ym}")


@app.post("/nomina/lote/borrar")
def payroll_batch_delete(request: Request, db: Session = Depends(get_db), batch: str = Form(...)):
    db.execute(delete(Transaction).where(Transaction.batch == batch)); db.commit()
    flash(request, "Quincena eliminada.")
    return go("/nomina")


@app.get("/nomina/{pid}/editar", response_class=HTMLResponse)
def payroll_edit(request: Request, pid: int, db: Session = Depends(get_db)):
    t = db.get(PayrollTemplate, pid) if pid else PayrollTemplate(name="", day=15, lines=[])
    return render(request, "payroll_edit.html", t=t, **catalogs(db))


@app.post("/nomina/guardar")
async def payroll_save(request: Request, db: Session = Depends(get_db)):
    f = await request.form(max_fields=100000)
    t = db.get(PayrollTemplate, int(f["id"])) if f.get("id") and f["id"] != "0" else PayrollTemplate()
    if f.get("borrar_plantilla"):
        db.delete(t); db.commit()
        return go("/nomina")
    t.name = f["name"].strip(); t.account_id = int(f["account_id"]); t.day = int(f.get("day") or 15)
    if not t.id:
        db.add(t); db.flush()
    keys = sorted({k.split("_", 1)[1] for k in f.keys() if k.startswith("kind_")}, key=lambda x: (len(x), x))
    order = 0
    for key in keys:
        desc = f.get(f"desc_{key}", "").strip()
        line = db.get(PayrollLine, int(key)) if key.isdigit() else None
        if f.get(f"del_{key}") or not desc:
            if line:
                db.delete(line)
            continue
        if line is None:
            line = PayrollLine(template_id=t.id); db.add(line)
        order += 1
        line.sort = int(f.get(f"sort_{key}") or order * 10)
        line.kind = f[f"kind_{key}"]
        line.description = desc
        line.amount = abs(L.to_cents(f.get(f"amt_{key}")))
        line.category_id = int(f[f"cat_{key}"]) if f.get(f"cat_{key}") else None
        line.to_account_id = int(f[f"acc_{key}"]) if f.get(f"acc_{key}") else None
        line.to_envelope_id = int(f[f"env_{key}"]) if f.get(f"env_{key}") else None
        r = (f.get(f"rate_{key}") or "").replace(",", "").strip()
        line.rate = L.parse_rate(r)
    db.commit()
    flash(request, "Plantilla guardada.")
    return go(f"/nomina/{t.id}/editar")


# ---------------- ajustes ----------------
@app.get("/ajustes", response_class=HTMLResponse)
def settings_page(request: Request, db: Session = Depends(get_db)):
    users = list(db.scalars(select(User)))
    return render(request, "settings.html", rate=L.get_setting(db, "usd_rate", "60"), users=users,
                  ntx=db.scalar(select(func.count(Transaction.id))))


@app.post("/ajustes")
async def settings_save(request: Request, db: Session = Depends(get_db)):
    f = await request.form(max_fields=100000)
    if f.get("action") == "tasa":
        L.set_setting(db, "usd_rate", f.get("usd_rate", "60").replace(",", "."))
        flash(request, "Tasa guardada.")
    elif f.get("action") == "clave":
        u = db.get(User, request.session["user"]["id"])
        if not check_pw(f.get("actual", ""), u.password_hash):
            flash(request, "La contraseña actual no es correcta.")
        elif len(f.get("nueva", "")) < 6:
            flash(request, "La nueva contraseña debe tener al menos 6 caracteres.")
        else:
            u.password_hash = hash_pw(f["nueva"]); flash(request, "Contraseña cambiada.")
    elif f.get("action") == "usuario" and f.get("username", "").strip():
        db.add(User(username=f["username"].strip().lower(), display_name=f.get("display_name") or f["username"],
                    password_hash=hash_pw(f.get("password") or secrets.token_hex(4))))
        flash(request, "Usuario creado.")
    db.commit()
    return go("/ajustes")


@app.get("/ajustes/respaldo")
def backup(db: Session = Depends(get_db)):
    dst = os.path.join(TMP, f"respaldo-{date.today().isoformat()}.db")
    import sqlite3
    src = sqlite3.connect(DB_PATH); out = sqlite3.connect(dst)
    src.backup(out); out.close(); src.close()
    return FileResponse(dst, filename=os.path.basename(dst))


@app.get("/ajustes/exportar")
def export_csv(db: Session = Depends(get_db)):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["fecha", "tipo", "descripcion", "cuenta", "sobre", "monto", "moneda", "cuenta_destino", "sobre_destino",
                "monto_destino", "grupo", "categoria", "notas", "registrado_por"])
    for t in db.scalars(select(Transaction).order_by(Transaction.date, Transaction.id)):
        w.writerow([t.date, t.kind, t.description, t.account.name, t.envelope.name if t.envelope else "",
                    L.plain(t.amount), t.account.currency, t.to_account.name if t.to_account else "",
                    t.to_envelope.name if t.to_envelope else "", L.plain(t.to_amount) if t.to_amount else "",
                    t.category.group.name if t.category else "", t.category.name if t.category else "",
                    t.notes, t.created_by])
    return StreamingResponse(iter([buf.getvalue().encode("utf-8-sig")]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=movimientos.csv"})


@app.post("/ajustes/cargar")
async def settings_load_seed(request: Request, db: Session = Depends(get_db), seed: UploadFile = File(...)):
    if db.scalar(select(func.count(Transaction.id))):
        flash(request, "Ya hay movimientos; la carga inicial solo se puede hacer con la base vacía.")
        return go("/ajustes")
    stats = load_seed(db, json.loads((await seed.read()).decode("utf-8")))
    flash(request, f"Datos cargados: {stats}.")
    return go("/")
