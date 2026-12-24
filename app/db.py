"""Modelo de datos. Todos los montos se guardan en centavos (enteros)."""
import os
from datetime import date, datetime
from sqlalchemy import (create_engine, String, Integer, Float, Date, DateTime, ForeignKey, Boolean, Text, event,
                        inspect, text)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

DATA_DIR = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(os.path.dirname(__file__)), "data"))
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "finanzas.db")
engine = create_engine(f"sqlite:///{DB_PATH}", connect_args={"check_same_thread": False})


@event.listens_for(engine, "connect")
def _pragmas(conn, _):
    cur = conn.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA journal_mode=WAL")
    cur.close()


SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True)
    display_name: Mapped[str] = mapped_column(String(80))
    password_hash: Mapped[str] = mapped_column(String(200))


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(50), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class Account(Base):
    __tablename__ = "accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    kind: Mapped[str] = mapped_column(String(20))  # corriente | ahorro | tarjeta | nomina
    currency: Mapped[str] = mapped_column(String(3), default="DOP")
    opening_balance: Mapped[int] = mapped_column(Integer, default=0)
    opening_date: Mapped[date] = mapped_column(Date, default=date(2025, 12, 31))
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    owner: Mapped[str | None] = mapped_column(String(40), nullable=True)  # titular (Alejandro, Carmen…) o vacío
    envelopes: Mapped[list["Envelope"]] = relationship(back_populates="account", order_by="Envelope.sort")


class Envelope(Base):
    """Sobre: dinero apartado dentro de una cuenta real."""
    __tablename__ = "envelopes"
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    name: Mapped[str] = mapped_column(String(80))
    opening_balance: Mapped[int] = mapped_column(Integer, default=0)
    goal: Mapped[int] = mapped_column(Integer, default=0)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    account: Mapped[Account] = relationship(back_populates="envelopes")


class CategoryGroup(Base):
    __tablename__ = "category_groups"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    color: Mapped[str] = mapped_column(String(9), default="#6366f1")
    income: Mapped[bool] = mapped_column(Boolean, default=False)  # grupo de ingresos: no entra al presupuesto
    categories: Mapped[list["Category"]] = relationship(back_populates="group", order_by="Category.sort")


class Category(Base):
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("category_groups.id"))
    name: Mapped[str] = mapped_column(String(120))
    default_budget: Mapped[int] = mapped_column(Integer, default=0)  # monto mensual por defecto
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    group: Mapped[CategoryGroup] = relationship(back_populates="categories")


class BudgetAmount(Base):
    """Monto presupuestado de una subcategoría en un mes concreto (sobrescribe el valor por defecto)."""
    __tablename__ = "budget_amounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id", ondelete="CASCADE"))
    month: Mapped[str] = mapped_column(String(7))  # YYYY-MM
    amount: Mapped[int] = mapped_column(Integer)


class Transaction(Base):
    """amount: con signo, en la moneda de la cuenta (negativo = sale dinero).
    Transferencias: amount < 0 sale de account; to_amount > 0 entra a to_account (en su moneda)."""
    __tablename__ = "transactions"
    id: Mapped[int] = mapped_column(primary_key=True)
    date: Mapped[date] = mapped_column(Date, index=True)
    kind: Mapped[str] = mapped_column(String(10))  # gasto | ingreso | transferencia
    description: Mapped[str] = mapped_column(String(250))
    payee: Mapped[str] = mapped_column(String(150), default="")
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), index=True)
    amount: Mapped[int] = mapped_column(Integer)
    envelope_id: Mapped[int | None] = mapped_column(ForeignKey("envelopes.id"), nullable=True)
    to_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True, index=True)
    to_amount: Mapped[int | None] = mapped_column(Integer, nullable=True)
    to_envelope_id: Mapped[int | None] = mapped_column(ForeignKey("envelopes.id"), nullable=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"), nullable=True, index=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    import_key: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    batch: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_by: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    account: Mapped[Account] = relationship(foreign_keys=[account_id])
    to_account: Mapped[Account | None] = relationship(foreign_keys=[to_account_id])
    envelope: Mapped[Envelope | None] = relationship(foreign_keys=[envelope_id])
    to_envelope: Mapped[Envelope | None] = relationship(foreign_keys=[to_envelope_id])
    category: Mapped[Category | None] = relationship()


class Rule(Base):
    __tablename__ = "rules"
    id: Mapped[int] = mapped_column(primary_key=True)
    keyword: Mapped[str] = mapped_column(String(120))
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id", ondelete="CASCADE"))
    payee: Mapped[str] = mapped_column(String(150), default="")  # nombre limpio opcional
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    category: Mapped[Category] = relationship()


class ImportProfile(Base):
    """Configuración de columnas de un banco/tarjeta para importar CSV o Excel."""
    __tablename__ = "import_profiles"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    skip_rows: Mapped[int] = mapped_column(Integer, default=0)
    date_col: Mapped[int] = mapped_column(Integer, default=0)
    date_format: Mapped[str] = mapped_column(String(20), default="%d/%m/%Y")
    desc_col: Mapped[int] = mapped_column(Integer, default=1)
    amount_mode: Mapped[str] = mapped_column(String(10), default="single")  # single | split
    amount_col: Mapped[int] = mapped_column(Integer, default=2)
    debit_col: Mapped[int] = mapped_column(Integer, default=2)
    credit_col: Mapped[int] = mapped_column(Integer, default=3)
    invert_sign: Mapped[bool] = mapped_column(Boolean, default=False)
    decimal_comma: Mapped[bool] = mapped_column(Boolean, default=False)
    account: Mapped[Account] = relationship()


class PayrollTemplate(Base):
    """Plantilla de reparto de una quincena."""
    __tablename__ = "payroll_templates"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))  # cuenta nómina
    day: Mapped[int] = mapped_column(Integer, default=15)  # 0 = último día del mes
    sort: Mapped[int] = mapped_column(Integer, default=0)
    account: Mapped[Account] = relationship()
    lines: Mapped[list["PayrollLine"]] = relationship(back_populates="template", order_by="PayrollLine.sort",
                                                      cascade="all, delete-orphan")


class PayrollLine(Base):
    __tablename__ = "payroll_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    template_id: Mapped[int] = mapped_column(ForeignKey("payroll_templates.id", ondelete="CASCADE"))
    sort: Mapped[int] = mapped_column(Integer, default=0)
    kind: Mapped[str] = mapped_column(String(15))  # ingreso | gasto | transferencia
    description: Mapped[str] = mapped_column(String(200))
    amount: Mapped[int] = mapped_column(Integer, default=0)  # positivo, en RD$
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"), nullable=True)
    to_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    to_envelope_id: Mapped[int | None] = mapped_column(ForeignKey("envelopes.id"), nullable=True)
    rate: Mapped[float | None] = mapped_column(Float, nullable=True)  # tasa RD$ por US$ (destinos en dólares)
    template: Mapped[PayrollTemplate] = relationship(back_populates="lines")
    category: Mapped[Category | None] = relationship()
    to_account: Mapped[Account | None] = relationship(foreign_keys=[to_account_id])
    to_envelope: Mapped[Envelope | None] = relationship(foreign_keys=[to_envelope_id])


class StatementCard(Base):
    """A qué cuentas de la app van los movimientos de cada tarjeta (según los 4 últimos dígitos del estado)."""
    __tablename__ = "statement_cards"
    id: Mapped[int] = mapped_column(primary_key=True)
    last4: Mapped[str] = mapped_column(String(4), unique=True)
    label: Mapped[str] = mapped_column(String(120), default="")
    dop_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    usd_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)


class PayrollDraft(Base):
    """Avance de una quincena antes de registrarla (montos, marcas de 'hecho en el banco'…)."""
    __tablename__ = "payroll_drafts"
    id: Mapped[int] = mapped_column(primary_key=True)
    template_id: Mapped[int] = mapped_column(ForeignKey("payroll_templates.id", ondelete="CASCADE"))
    month: Mapped[str] = mapped_column(String(7))
    data: Mapped[str] = mapped_column(Text, default="{}")
    updated_by: Mapped[str] = mapped_column(String(80), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


def init_db():
    Base.metadata.create_all(engine)
    # migración simple: agrega columnas nuevas a tablas existentes al actualizar la app
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name not in have:
                    conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN {col.name} {col.type.compile(engine.dialect)}'))
