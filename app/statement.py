"""Lectura de estados de cuenta de tarjeta en PDF (formato Scotiabank RD: American Express / Visa / Mastercard)."""
import io, re
from datetime import date, datetime

TX = re.compile(r"^\s*(\d{4})\.?\s+(\d{2}/\d{2}/\d{4})\.?\s+(\d{2}/\d{2}/\d{4})\.?\s+(.+?)\s+(-?[\d,]+\.\d{2})\.?\s*$")
SUMMARY = re.compile(r"^\s*(DOP|USD)\s+(-?[\d,]+\.\d{2})\s+(-?[\d,]+\.\d{2})\s+(-?[\d,]+\.\d{2})\s+(-?[\d,]+\.\d{2})\s+(-?[\d,]+\.\d{2})\s+(-?[\d,]+\.\d{2})\s*$")


def _c(s: str) -> int:
    return int(round(float(s.replace(",", "")) * 100))


def parse_statement_pdf(data: bytes) -> dict:
    from pypdf import PdfReader
    pages = [p.extract_text() or "" for p in PdfReader(io.BytesIO(data)).pages]
    text = "\n".join(pages)
    out = {"bank": "Scotiabank" if "Scotiabank" in text else "", "card": "", "cut_date": None, "product": "",
           "holder": "", "sections": {}}
    m = re.search(r"No\. de Tarjeta:\s*\**\s*(\d{4})", text)
    out["card"] = m.group(1) if m else ""
    m = re.search(r"Fecha de Corte:\s*(\d{2})-(\d{2})-(\d{4})", text)
    if m:
        out["cut_date"] = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    m = re.search(r"(American Express|AMERICAN EXPRESS|Visa|VISA|Mastercard|MasterCard|MASTERCARD)\s*\n([^\n]+)\nRNC", text)
    if m:
        out["product"] = f"{m.group(1)} {m.group(2).strip()}"
    out["brand"] = (m.group(1).title() if m else "")
    m = re.search(r"Estado de cuenta de:\s*\n(.+)", text)
    out["holder"] = m.group(1).strip() if m else ""
    # resumen del banco por moneda: anterior, compras, intereses, pagos, promedio, balance
    for line in text.splitlines():
        s = SUMMARY.match(line)
        if s and s.group(1) not in out["sections"]:
            cur = s.group(1)
            out["sections"][cur] = {"currency": cur, "rows": [], "prev": _c(s.group(2)), "debits": _c(s.group(3)),
                                    "interest": _c(s.group(4)), "credits": _c(s.group(5)), "balance": _c(s.group(7))}
    # transacciones: la moneda la da el título de la sección
    cur, n = None, 0
    for line in text.splitlines():
        if "Detalle Transacciones en Pesos" in line:
            cur = "DOP"; continue
        if "Detalle Transacciones en D" in line:
            cur = "USD"; continue
        if "Cuotas Scotiabank por facturar" in line or "CUOTAS" == line.strip():
            cur = None; continue
        if not cur:
            continue
        t = TX.match(line)
        if not t:
            continue
        n += 1
        sec = out["sections"].setdefault(cur, {"currency": cur, "rows": []})
        sec["rows"].append({"n": n, "card": t.group(1),
                            "date": datetime.strptime(t.group(2), "%d/%m/%Y").date(),
                            "posted": datetime.strptime(t.group(3), "%d/%m/%Y").date(),
                            "description": " ".join(t.group(4).split()), "bank_amount": _c(t.group(5))})
    # verificación: lo leído debe cuadrar con el resumen del banco
    for sec in out["sections"].values():
        deb = sum(r["bank_amount"] for r in sec["rows"] if r["bank_amount"] > 0)
        cre = sum(r["bank_amount"] for r in sec["rows"] if r["bank_amount"] < 0)
        sec["read_debits"], sec["read_credits"] = deb, cre
        if "debits" in sec:
            sec["ok"] = deb == sec["debits"] + sec["interest"] and cre == sec["credits"] or (
                deb == sec["debits"] and cre == sec["credits"])
            sec["check"] = sec["prev"] + sec["debits"] + sec["interest"] + sec["credits"] == sec["balance"]
        else:
            sec["ok"] = None
    return out
