import datetime

import pytest

from app.ca import create_declaration, compute_snapshot, list_declarations, sum_revenue_cents
from app.models import Reseller, Supplier
from app.services import StockError, apply_stock_batch, create_display, create_expense

D = datetime.datetime


def test_snapshot_totals_clients_suppliers(db_session):
    db_session.add_all([
        Reseller(name="A", balance_cents=2092000),
        Reseller(name="B", balance_cents=-10001),
        Supplier(name="F1", balance_cents=24614000),
        Supplier(name="F2", balance_cents=-5000),
    ])
    db_session.flush()
    s = compute_snapshot(db_session)
    assert (s.client_debt_cents, s.client_credit_cents) == (2092000, 10001)
    assert (s.supplier_debt_cents, s.supplier_credit_cents) == (24614000, 5000)


def test_declaration_is_frozen_and_validated(db_session):
    r = Reseller(name="A", balance_cents=1000)
    db_session.add(r)
    db_session.flush()
    d = create_declaration(db_session, declared_at=D(2026, 11, 6, 18), cash_cents=19262000, comment=" ok ")
    assert d.cash_cents == 19262000 and d.comment == "ok" and d.client_debt_cents == 1000
    r.balance_cents = 5000  # changement ultérieur : la déclaration ne bouge pas
    db_session.flush()
    assert list_declarations(db_session)[0].client_debt_cents == 1000
    with pytest.raises(StockError):
        create_declaration(db_session, declared_at=D(2026, 11, 7), cash_cents=-1)


def test_declaration_profit_uses_period(db_session):
    create_expense(db_session, expense_date=D(2026, 11, 2), kind="Autre", amount_cents=1000)
    d = create_declaration(
        db_session, declared_at=D(2026, 11, 30), cash_cents=0,
        period_start=D(2026, 11, 1), period_end=D(2026, 11, 30, 23, 59),
    )
    assert d.profit_cents == -1000 and d.revenue_cents == 0
    assert sum_revenue_cents(db_session) == 0


def test_contact_balances_last_date(db_session):
    from app.ca import list_contact_balances
    from app.models import SupplierPayment
    f = Supplier(name="F1", balance_cents=5000)
    c = Reseller(name="C1", balance_cents=-300)
    db_session.add_all([f, c, Supplier(name="Zero", balance_cents=0)])
    db_session.flush()
    db_session.add(SupplierPayment(supplier_id=f.id, amount_cents=100, created_at=D(2026, 11, 3)))
    db_session.flush()
    sup = list_contact_balances(db_session, "supplier")
    assert [(r.name, r.balance_cents, r.last_date) for r in sup] == [("F1", 5000, D(2026, 11, 3))]
    cli = list_contact_balances(db_session, "client")
    assert cli[0].name == "C1" and cli[0].last_date is None
