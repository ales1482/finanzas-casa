"""Carga inicial desde un archivo JSON (cuentas, categorías, presupuesto, movimientos, reglas y plantillas)."""
from datetime import date
from .db import (Account, Envelope, CategoryGroup, Category, BudgetAmount, Transaction, Rule, PayrollTemplate,
                 PayrollLine, Setting)


def load_seed(db, data: dict) -> str:
    acc, env, cat = {}, {}, {}
    for i, a in enumerate(data.get("accounts", [])):
        o = Account(name=a["name"], kind=a["kind"], currency=a["currency"], opening_balance=a.get("opening", 0),
                    opening_date=date.fromisoformat(a.get("opening_date", "2025-12-31")), sort=a.get("sort", i))
        db.add(o); db.flush(); acc[a["name"]] = o.id
        for j, e in enumerate(a.get("envelopes", [])):
            eo = Envelope(account_id=o.id, name=e["name"], opening_balance=e.get("opening", 0), sort=j)
            db.add(eo); db.flush(); env[(a["name"], e["name"])] = eo.id
    for i, g in enumerate(data.get("groups", [])):
        go = CategoryGroup(name=g["name"], sort=g.get("sort", i), color=g.get("color", "#6366f1"),
                           income=g.get("income", False))
        db.add(go); db.flush()
        for j, c in enumerate(g.get("categories", [])):
            co = Category(group_id=go.id, name=c["name"], default_budget=c.get("budget", 0), sort=j,
                          archived=c.get("archived", False))
            db.add(co); db.flush(); cat[c["name"]] = co.id
    for b in data.get("budget_overrides", []):
        db.add(BudgetAmount(category_id=cat[b["category"]], month=b["month"], amount=b["amount"]))

    def e_id(account, name):
        return env.get((account, name)) if name else None

    n = 0
    for t in data.get("transactions", []):
        db.add(Transaction(
            date=date.fromisoformat(t["date"]), kind=t["kind"], description=t["description"],
            payee=t.get("payee", ""), account_id=acc[t["account"]], amount=t["amount"],
            envelope_id=e_id(t["account"], t.get("envelope")),
            to_account_id=acc[t["to_account"]] if t.get("to_account") else None,
            to_amount=t.get("to_amount"), to_envelope_id=e_id(t.get("to_account"), t.get("to_envelope")),
            category_id=cat.get(t.get("category")) if t.get("category") else None,
            notes=t.get("notes", ""), batch=t.get("batch"), created_by="Excel"))
        n += 1
    for i, r in enumerate(data.get("rules", [])):
        db.add(Rule(keyword=r["keyword"], category_id=cat[r["category"]], payee=r.get("payee", ""), sort=i))
    for i, p in enumerate(data.get("payroll", [])):
        po = PayrollTemplate(name=p["name"], account_id=acc[p["account"]], day=p.get("day", 15), sort=i)
        db.add(po); db.flush()
        for j, l in enumerate(p["lines"]):
            db.add(PayrollLine(template_id=po.id, sort=(j + 1) * 10, kind=l["kind"], description=l["description"],
                               amount=l.get("amount", 0), category_id=cat.get(l.get("category")),
                               to_account_id=acc.get(l.get("to_account")),
                               to_envelope_id=e_id(l.get("to_account"), l.get("to_envelope"))))
    for k, v in data.get("settings", {}).items():
        db.merge(Setting(key=k, value=str(v)))
    db.commit()
    return (f"{len(acc)} cuentas, {len(cat)} categorías, {n} movimientos, "
            f"{len(data.get('rules', []))} reglas, {len(data.get('payroll', []))} plantillas de nómina")
