"""Page CA : chiffre d'affaires de la période et déclarations (photos figées
de la situation : espèces, stock, clients, fournisseurs)."""

from __future__ import annotations

import datetime
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.capital import current_stock_value_cents
from app.models import (
    CADeclaration, Reseller, ResellerPayment, ReturnDoc, ReturnLine, StockMovement,
    Supplier, SupplierPayment,
)
from app.services import StockError, list_sales, sum_profit_cents
from app.timeutil import to_utc


@dataclass
class CASnapshot:
    stock_cents: int
    client_debt_cents: int
    client_credit_cents: int
    supplier_debt_cents: int
    supplier_credit_cents: int
    revenue_cents: int
    profit_cents: int


def sum_returns_cents(session: Session, *, start=None, end=None) -> int:
    """Montant remboursé/crédité pour les retours clients de la période."""
    start, end = to_utc(start), to_utc(end)
    stmt = (
        select(func.sum(ReturnLine.unit_price_cents * ReturnLine.quantity))
        .join(ReturnDoc, ReturnLine.return_id == ReturnDoc.id)
        .where(ReturnDoc.kind == "customer")
    )
    if start is not None:
        stmt = stmt.where(ReturnDoc.created_at >= start)
    if end is not None:
        stmt = stmt.where(ReturnDoc.created_at <= end)
    return session.scalar(stmt) or 0


def sum_revenue_cents(session: Session, *, start=None, end=None) -> int:
    """CA net : ventes (prix après remise) moins retours clients."""
    gross = sum(
        m.unit_sale_price_cents * abs(m.change_quantity)
        for m in list_sales(session, start=start, end=end)
    )
    return gross - sum_returns_cents(session, start=start, end=end)


def _split_balances(session: Session, model) -> tuple[int, int]:
    """(total positif, total négatif en valeur absolue) des soldes."""
    pos = session.scalar(select(func.sum(model.balance_cents)).where(model.balance_cents > 0)) or 0
    neg = session.scalar(select(func.sum(model.balance_cents)).where(model.balance_cents < 0)) or 0
    return pos, -neg


def compute_snapshot(session: Session, *, start=None, end=None) -> CASnapshot:
    client_debt, client_credit = _split_balances(session, Reseller)
    supplier_debt, supplier_credit = _split_balances(session, Supplier)
    return CASnapshot(
        stock_cents=current_stock_value_cents(session),
        client_debt_cents=client_debt,
        client_credit_cents=client_credit,
        supplier_debt_cents=supplier_debt,
        supplier_credit_cents=supplier_credit,
        revenue_cents=sum_revenue_cents(session, start=start, end=end),
        profit_cents=sum_profit_cents(session, start=start, end=end),
    )


def create_declaration(
    session: Session,
    *,
    declared_at: datetime.datetime,
    cash_cents: int,
    comment: str = "",
    period_start: datetime.datetime | None = None,
    period_end: datetime.datetime | None = None,
    created_by: str = "",
) -> CADeclaration:
    """Enregistre une déclaration. N'écrit rien d'autre : ni apport, ni frais,
    ni correction de stock."""
    if cash_cents < 0:
        raise StockError("Le montant des espèces ne peut pas être négatif.")
    snap = compute_snapshot(session, start=period_start, end=period_end)
    decl = CADeclaration(
        declared_at=declared_at,
        period_start=period_start,
        period_end=period_end,
        cash_cents=cash_cents,
        comment=comment.strip(),
        created_by=created_by,
        stock_cents=snap.stock_cents,
        client_debt_cents=snap.client_debt_cents,
        client_credit_cents=snap.client_credit_cents,
        supplier_debt_cents=snap.supplier_debt_cents,
        supplier_credit_cents=snap.supplier_credit_cents,
        revenue_cents=snap.revenue_cents,
        profit_cents=snap.profit_cents,
    )
    session.add(decl)
    session.flush()
    return decl


def list_declarations(session: Session) -> list[CADeclaration]:
    return list(
        session.scalars(
            select(CADeclaration).order_by(CADeclaration.declared_at.desc(), CADeclaration.id.desc())
        ).all()
    )


@dataclass
class ContactBalance:
    name: str
    balance_cents: int  # > 0 = dette (client nous doit / on doit au fournisseur), < 0 = avoir
    last_date: datetime.datetime | None  # dernier mouvement (UTC, comme la base)


def _max_date(session: Session, column, *conditions):
    return session.scalar(select(func.max(column)).where(*conditions))


def list_contact_balances(session: Session, kind: str) -> list[ContactBalance]:
    """Clients (kind="client") ou fournisseurs (kind="supplier") dont le solde
    n'est pas nul, avec la date de leur dernier mouvement (vente/achat,
    versement, retour). Le plus gros solde d'abord."""
    if kind == "client":
        contacts = session.scalars(select(Reseller).where(Reseller.balance_cents != 0)).all()
        def dates(c):
            return [
                _max_date(session, StockMovement.created_at,
                          StockMovement.reseller_id == c.id, StockMovement.is_sale.is_(True)),
                _max_date(session, ResellerPayment.created_at, ResellerPayment.reseller_id == c.id),
                _max_date(session, ReturnDoc.created_at, ReturnDoc.reseller_id == c.id),
            ]
    else:
        contacts = session.scalars(select(Supplier).where(Supplier.balance_cents != 0)).all()
        def dates(c):
            return [
                _max_date(session, StockMovement.created_at,
                          StockMovement.supplier_id == c.id, StockMovement.change_quantity > 0),
                _max_date(session, SupplierPayment.created_at, SupplierPayment.supplier_id == c.id),
                _max_date(session, ReturnDoc.created_at, ReturnDoc.supplier_id == c.id),
            ]
    rows = []
    for c in contacts:
        found = [d for d in dates(c) if d is not None]
        rows.append(ContactBalance(c.name, c.balance_cents, max(found) if found else None))
    rows.sort(key=lambda r: -abs(r.balance_cents))
    return rows
