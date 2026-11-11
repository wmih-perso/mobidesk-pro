"""Réponses du bot : lecture seule de la base MobiDesk (copie de la dernière
sauvegarde). Réutilise les calculs de l'application (app/services.py) pour
que les chiffres soient identiques à ceux de MobiDesk.

Chaque fonction reçoit une session SQLAlchemy et `admin` (rôle de la
personne) et renvoie un texte HTML pour Telegram. Les employés ne voient
ni bénéfices, ni prix d'achat, ni dettes, ni caisse.
"""

from __future__ import annotations

import datetime
import html
import os
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.labels import article_label
from app.locations import location_label
from app.models import Expense, Reseller, ResellerPayment, ReturnDoc, StockMovement, Supplier, SupplierPayment
from app.search import filter_and_rank
from app.services import (
    list_displays, list_reseller_payments, list_resellers, list_sale_batches, list_sales,
    list_suppliers, sum_expenses_cents, sum_profit_cents, sum_return_deduction_cents,
)

TZ = ZoneInfo(os.environ.get("BOT_TIMEZONE", "Africa/Algiers"))
MAX_LINES = 25


def da(cents: int) -> str:
    return f"{round(cents / 100):,}".replace(",", " ") + " DA"


def esc(text) -> str:
    return html.escape(str(text or ""))


# ---------------------------------------------------------------------------
# Dates : la base est en UTC, l'affichage et les périodes en heure locale
# ---------------------------------------------------------------------------


def to_local(utc_naive: datetime.datetime) -> datetime.datetime:
    return utc_naive.replace(tzinfo=datetime.timezone.utc).astimezone(TZ).replace(tzinfo=None)


def _local_to_utc(local_naive: datetime.datetime) -> datetime.datetime:
    return local_naive.replace(tzinfo=TZ).astimezone(datetime.timezone.utc).replace(tzinfo=None)


PERIODS = {
    "": "aujourd'hui", "jour": "aujourd'hui", "aujourd'hui": "aujourd'hui", "aujourdhui": "aujourd'hui",
    "hier": "hier", "semaine": "cette semaine", "mois": "ce mois-ci",
}


def period_bounds(word: str, now_local: datetime.datetime | None = None):
    """(début UTC, fin UTC, début local, fin local, libellé) d'une période."""
    now_local = now_local or datetime.datetime.now(TZ).replace(tzinfo=None)
    today = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    label = PERIODS.get(word.strip().lower())
    if label is None:
        day = _parse_day(word, now_local)  # « 06/11 » ou « 06/11/2026 »
        start = day
        end = min(day + datetime.timedelta(days=1, microseconds=-1), now_local)
        return _local_to_utc(start), _local_to_utc(end), start, end, f"du {day:%d/%m/%Y}"
    if label == "hier":
        start, end = today - datetime.timedelta(days=1), today - datetime.timedelta(microseconds=1)
    elif label == "cette semaine":
        start, end = today - datetime.timedelta(days=today.weekday()), now_local
    elif label == "ce mois-ci":
        start, end = today.replace(day=1), now_local
    else:
        start, end = today, now_local
    return _local_to_utc(start), _local_to_utc(end), start, end, label


def _parse_day(word: str, now_local: datetime.datetime) -> datetime.datetime:
    import re

    m = re.fullmatch(r"\s*(\d{1,2})[/.-](\d{1,2})(?:[/.-](\d{2,4}))?\s*", word or "")
    if not m:
        raise ValueError(word)
    year = int(m.group(3)) if m.group(3) else now_local.year
    if year < 100:
        year += 2000
    try:
        return datetime.datetime(year, int(m.group(2)), int(m.group(1)))
    except ValueError:
        raise ValueError(word) from None


# ---------------------------------------------------------------------------
# Commandes
# ---------------------------------------------------------------------------


def stock(session: Session, query: str, admin: bool) -> str:
    query = query.strip()
    if not query:
        return "Tapez le produit à chercher, par exemple : <code>/stock a15</code>"
    found = list_displays(session, search=query)
    if not found:
        return f"Aucun produit trouvé pour « {esc(query)} »."
    lines = [f"🔍 <b>{len(found)} produit(s)</b> pour « {esc(query)} »\n"]
    for d in found[:MAX_LINES]:
        name = f"{article_label(d.category, d.phone_model, d.reference)} — {d.brand}".strip(" —")
        qty = f"<b>{d.quantity}</b> pcs" if d.quantity > 0 else "<b>rupture</b>"
        parts = [qty]
        location = location_label(d.location_number)
        if location:
            parts.append(f"📦 {esc(location)}")
        parts.append(f"gros {da(d.sale_price_wholesale_cents)}")
        if admin:
            parts.append(f"achat {da(d.purchase_price_cents)}")
        lines.append(f"• {esc(name)}\n   {' · '.join(parts)}")
    if len(found) > MAX_LINES:
        lines.append(f"\n… et {len(found) - MAX_LINES} autre(s). Précisez la recherche.")
    return "\n".join(lines)


def low_stock(session: Session, admin: bool) -> str:
    items = sorted(list_displays(session, stock_state="low"), key=lambda d: (d.quantity, d.category))
    if not items:
        return "✅ Aucun produit en stock bas."
    out = [f"⚠️ <b>{len(items)} produit(s) en stock bas</b>\n"]
    for d in items[:60]:
        name = f"{article_label(d.category, d.phone_model, d.reference)} {d.brand}".strip()
        state = "rupture" if d.quantity <= 0 else f"{d.quantity} (min {d.min_stock})"
        out.append(f"• {esc(name)} — {state}")
    if len(items) > 60:
        out.append(f"… et {len(items) - 60} autre(s).")
    return "\n".join(out)


def sales(session: Session, word: str, admin: bool) -> str:
    try:
        start, end, local_start, local_end, label = period_bounds(word)
    except ValueError:
        return "Période inconnue. Exemples : <code>/ventes</code>, <code>/ventes hier</code>, <code>/ventes semaine</code>, <code>/ventes mois</code>"
    # Les calculs de MobiDesk prennent des bornes en heure locale.
    moves = list_sales(session, start=local_start, end=local_end)
    tickets = {m.movement_batch_id or -m.id for m in moves}
    revenue = sum(m.unit_sale_price_cents * abs(m.change_quantity) for m in moves)
    pieces = sum(abs(m.change_quantity) for m in moves)
    out = [
        f"🧾 <b>Ventes {label}</b>",
        f"Tickets : <b>{len(tickets)}</b> · Pièces : <b>{pieces}</b>",
        f"Chiffre d'affaires : <b>{da(revenue)}</b>",
    ]
    if admin:
        gross = sum(m.profit_cents for m in moves)
        returns = sum_return_deduction_cents(session, start=local_start, end=local_end)
        expenses = sum_expenses_cents(session, start=local_start, end=local_end)
        net = sum_profit_cents(session, start=local_start, end=local_end)
        out.append(f"Bénéfice brut : <b>{da(gross)}</b>")
        if returns:
            out.append(f"− Retours : {da(returns)}")
        if expenses:
            out.append(f"− Frais : {da(expenses)}")
        if returns or expenses:
            out.append(f"Bénéfice net : <b>{da(net)}</b>")
    if moves:
        by_product: dict[str, int] = {}
        for m in moves:
            d = m.display
            key = article_label(d.category, d.phone_model, d.reference, m.model_label) if d else "?"
            by_product[key] = by_product.get(key, 0) + abs(m.change_quantity)
        top = sorted(by_product.items(), key=lambda kv: -kv[1])[:5]
        out.append("\n<b>Les plus vendus</b>")
        out += [f"• {esc(name)} × {qty}" for name, qty in top]
    return "\n".join(out)


def debts(session: Session) -> str:
    resellers = list_resellers(session)
    owe_us = sorted((r for r in resellers if r.balance_cents > 0), key=lambda r: -r.balance_cents)
    we_owe_resellers = [r for r in resellers if r.balance_cents < 0]
    suppliers = sorted((s for s in list_suppliers(session) if s.balance_cents > 0),
                       key=lambda s: -s.balance_cents)
    out = ["💳 <b>Dettes</b>\n", "<b>Revendeurs qui vous doivent</b>"]
    out += [f"• {esc(r.name)} : {da(r.balance_cents)}" for r in owe_us] or ["• aucun"]
    if owe_us:
        out.append(f"Total : <b>{da(sum(r.balance_cents for r in owe_us))}</b>")
    if we_owe_resellers:
        out.append("\n<b>Vous devez à des revendeurs (avoir)</b>")
        out += [f"• {esc(r.name)} : {da(-r.balance_cents)}" for r in we_owe_resellers]
    out.append("\n<b>À payer aux fournisseurs</b>")
    out += [f"• {esc(s.name)} : {da(s.balance_cents)}" for s in suppliers] or ["• rien"]
    if suppliers:
        out.append(f"Total : <b>{da(sum(s.balance_cents for s in suppliers))}</b>")
    return "\n".join(out)


def reseller(session: Session, query: str, admin: bool) -> str:
    query = query.strip()
    resellers = list_resellers(session)
    if not query:
        names = ", ".join(esc(r.name) for r in resellers)
        return f"Tapez le nom, par exemple : <code>/revendeur rezki</code>\n\nRevendeurs : {names}"
    found = filter_and_rank(query, resellers, lambda r: (r.name, r.phone or ""))
    if not found:
        return f"Aucun revendeur trouvé pour « {esc(query)} »."
    if len(found) > 1 and found[0].name.lower() != query.lower():
        return "Plusieurs revendeurs correspondent :\n" + "\n".join(f"• {esc(r.name)}" for r in found[:15])
    r = found[0]
    if r.balance_cents > 0:
        balance = f"doit <b>{da(r.balance_cents)}</b>"
    elif r.balance_cents < 0:
        balance = f"avoir de <b>{da(-r.balance_cents)}</b>"
    else:
        balance = "<b>soldé</b> ✅"
    out = [f"👤 <b>{esc(r.name)}</b>" + (f"  ☎ {esc(r.phone)}" if r.phone else ""), f"Solde : {balance}"]
    batches = [b for b in list_sale_batches(session) if b["movements"][0].reseller_id == r.id][:5]
    out.append("\n<b>Dernières ventes</b>")
    if batches:
        for b in batches:
            out.append(f"• {to_local(b['date']):%d/%m %H:%M} — ticket #{b['batch_id']} — "
                       f"{b['nb_items']} produit(s) — {da(b['total_cents'])}")
    else:
        out.append("• aucune")
    payments = list_reseller_payments(session, r.id)[:5]
    out.append("\n<b>Derniers versements</b>")
    if payments:
        for p in payments:
            what = "ajustement" if getattr(p, "kind", "payment") == "adjust" else da(p.amount_cents)
            out.append(f"• {to_local(p.created_at):%d/%m %H:%M} — {what}")
    else:
        out.append("• aucun")
    return "\n".join(out)


def cash(session: Session, word: str = "") -> str:
    """Espèces de la période : encaissé sur les ventes + versements reçus −
    remboursements en espèces − frais − paiements aux fournisseurs."""
    try:
        start, end, local_start, local_end, label = period_bounds(word)
    except ValueError:
        return "Période inconnue. Exemples : <code>/caisse</code>, <code>/caisse hier</code>"
    sale_batches = {}
    for m in list_sales(session, start=local_start, end=local_end):
        key = m.movement_batch_id or -m.id
        info = sale_batches.setdefault(key, {"total": 0, "versement": m.versement_cents, "reseller": m.reseller_id})
        info["total"] += m.unit_sale_price_cents * abs(m.change_quantity)
    on_sales = sum(b["versement"] if b["reseller"] else b["total"] for b in sale_batches.values())
    payments = session.scalars(
        select(ResellerPayment).where(ResellerPayment.created_at >= start, ResellerPayment.created_at <= end)
    ).all()
    received = sum(p.amount_cents for p in payments if getattr(p, "kind", "payment") != "adjust")
    refunds = sum(
        d.amount_cents for d in session.scalars(
            select(ReturnDoc).where(ReturnDoc.kind == "customer", ReturnDoc.settlement == "cash",
                                    ReturnDoc.created_at >= start, ReturnDoc.created_at <= end)
        )
    )
    expenses = sum_expenses_cents(session, start=local_start, end=local_end)
    supplier_paid = sum(
        p.amount_cents for p in session.scalars(
            select(SupplierPayment).where(SupplierPayment.created_at >= start, SupplierPayment.created_at <= end,
                                          SupplierPayment.kind == "payment")
        )
    )
    purchase_batches = {}
    for m in session.scalars(
        select(StockMovement).where(StockMovement.change_quantity > 0, StockMovement.supplier_id.is_not(None),
                                    StockMovement.return_id.is_(None),
                                    StockMovement.created_at >= start, StockMovement.created_at <= end)
    ):
        purchase_batches[m.movement_batch_id or -m.id] = m.supplier_versement_cents
    supplier_paid += sum(purchase_batches.values())
    total = on_sales + received - refunds - expenses - supplier_paid
    out = [
        f"💰 <b>Caisse {label}</b>",
        f"Encaissé sur les ventes : {da(on_sales)}",
        f"Versements reçus : {da(received)}",
    ]
    if refunds:
        out.append(f"− Remboursements (retours) : {da(refunds)}")
    if expenses:
        out.append(f"− Frais : {da(expenses)}")
    if supplier_paid:
        out.append(f"− Payé aux fournisseurs : {da(supplier_paid)}")
    out.append(f"\nSolde espèces : <b>{da(total)}</b>")
    return "\n".join(out)


def available(session: Session, query: str, admin: bool) -> str:
    """Stock disponible : produits en stock seulement. Sans recherche,
    résumé par catégorie."""
    query = query.strip()
    if query:
        found = list_displays(session, search=query, stock_state="in")
        if not found:
            return f"Aucun produit en stock pour « {esc(query)} »."
        lines = [f"✅ <b>{len(found)} produit(s) en stock</b> pour « {esc(query)} »\n"]
        for d in found[:MAX_LINES]:
            name = f"{article_label(d.category, d.phone_model, d.reference)} — {d.brand}".strip(" —")
            location = location_label(d.location_number)
            extra = f" · 📦 {esc(location)}" if location else ""
            lines.append(f"• {esc(name)}\n   <b>{d.quantity}</b> pcs{extra} · gros {da(d.sale_price_wholesale_cents)}")
        if len(found) > MAX_LINES:
            lines.append(f"\n… et {len(found) - MAX_LINES} autre(s). Précisez la recherche.")
        return "\n".join(lines)
    by_category: dict[str, list[int]] = {}
    for d in list_displays(session, stock_state="in"):
        entry = by_category.setdefault(d.category or "Sans catégorie", [0, 0])
        entry[0] += 1
        entry[1] += d.quantity
    if not by_category:
        return "Aucun produit en stock."
    lines = ["📦 <b>Stock disponible par catégorie</b>\n"]
    for category, (products, pieces) in sorted(by_category.items(), key=lambda kv: -kv[1][1]):
        lines.append(f"• {esc(category)} : {products} produit(s), <b>{pieces}</b> pcs")
    total_products = sum(v[0] for v in by_category.values())
    total_pieces = sum(v[1] for v in by_category.values())
    lines.append(f"\nTotal : {total_products} produit(s), <b>{total_pieces}</b> pcs")
    if admin:
        from app.capital import current_stock_value_cents

        lines.append(f"Valeur d'achat : <b>{da(current_stock_value_cents(session))}</b>")
    lines.append("\nPour un produit : <code>/dispo a15</code>")
    return "\n".join(lines)


def prices(session: Session, query: str) -> str:
    """Prix d'achat d'un produit acheté chez plusieurs fournisseurs : lots
    encore en stock (par fournisseur), dernier prix chez chacun et les 10
    derniers achats (date, fournisseur, quantité, prix, facture)."""
    from app.merge import list_lots

    query = query.strip()
    if not query:
        return "Tapez le produit, par exemple : <code>/prix a15</code>"
    found = list_displays(session, search=query)
    if not found:
        return f"Aucun produit trouvé pour « {esc(query)} »."
    suppliers = {s.id: s.name for s in list_suppliers(session, only_active=False)}
    out = []
    for d in found[:8]:
        name = f"{article_label(d.category, d.phone_model, d.reference)} — {d.brand}".strip(" —")
        out.append(f"🏷 <b>{esc(name)}</b>  ({esc(d.reference)})")
        out.append(f"Stock : <b>{d.quantity}</b> pcs · gros {da(d.sale_price_wholesale_cents)}")
        lots = list_lots(session, d.id)
        if lots:
            out.append("<u>En stock</u>")
            for lot in lots:
                out.append(f"• {esc(lot.supplier_name)} : {lot.quantity_remaining} pcs à "
                           f"<b>{da(lot.unit_price_cents)}</b> ({to_local(lot.date):%d/%m/%Y})")
        moves = session.scalars(
            select(StockMovement)
            .where(StockMovement.display_id == d.id, StockMovement.change_quantity > 0,
                   StockMovement.supplier_id.is_not(None), StockMovement.return_id.is_(None))
            .order_by(StockMovement.created_at.desc(), StockMovement.id.desc())
        ).all()
        if moves:
            # Dernier prix chez chaque fournisseur, du moins cher au plus cher.
            last_by_supplier: dict[str, int] = {}
            for m in moves:  # du plus récent au plus ancien
                last_by_supplier.setdefault(suppliers.get(m.supplier_id, "?"), m.unit_purchase_price_cents)
            ranked = sorted(last_by_supplier.items(), key=lambda kv: kv[1])
            summary = " · ".join(
                f"{esc(name)} {da(price)}" + (" ✅" if len(ranked) > 1 and price == ranked[0][1] else "")
                for name, price in ranked
            )
            out.append(f"<u>Dernier prix</u> : {summary}")
            out.append(f"<u>{min(len(moves), 10)} dernier(s) achat(s)</u>")
            for m in moves[:10]:
                invoice = f" · fact. {esc(m.invoice_number)}" if m.invoice_number else ""
                out.append(f"• {to_local(m.created_at):%d/%m/%Y} — {esc(suppliers.get(m.supplier_id, '?'))} — "
                           f"{m.change_quantity} × <b>{da(m.unit_purchase_price_cents)}</b>{invoice}")
            if len(moves) > 10:
                out.append(f"… {len(moves) - 10} achat(s) plus ancien(s) : <code>/achats {esc(d.reference)}</code>")
        elif not lots:
            out.append("Aucun achat fournisseur enregistré.")
        out.append("")
    if len(found) > 8:
        out.append(f"… et {len(found) - 8} autre(s) produit(s). Précisez la recherche.")
    return "\n".join(out).strip()


def purchases(session: Session, query: str) -> str:
    """Historique complet des achats d'un produit, achat par achat (date,
    fournisseur, quantité, prix, n° de facture), du plus récent au plus ancien."""
    query = query.strip()
    if not query:
        return "Tapez le produit, par exemple : <code>/achats aff a17</code>"
    found = list_displays(session, search=query)
    if not found:
        return f"Aucun produit trouvé pour « {esc(query)} »."
    suppliers = {s.id: s.name for s in list_suppliers(session, only_active=False)}
    out = []
    for d in found[:5]:
        name = f"{article_label(d.category, d.phone_model, d.reference)} — {d.brand}".strip(" —")
        moves = session.scalars(
            select(StockMovement)
            .where(StockMovement.display_id == d.id, StockMovement.change_quantity > 0,
                   StockMovement.return_id.is_(None))
            .order_by(StockMovement.created_at.desc(), StockMovement.id.desc())
        ).all()
        out.append(f"🧾 <b>{esc(name)}</b>  ({esc(d.reference)})")
        if not moves:
            out.append("Aucun achat enregistré.\n")
            continue
        total_qty = sum(m.change_quantity for m in moves)
        total_cost = sum(m.change_quantity * m.unit_purchase_price_cents for m in moves)
        out.append(f"{len(moves)} achat(s) · {total_qty} pcs · prix moyen "
                   f"<b>{da(round(total_cost / total_qty))}</b>")
        for m in moves[:30]:
            who = suppliers.get(m.supplier_id) or (m.reason or "Entrée de stock")
            invoice = f" · fact. {esc(m.invoice_number)}" if m.invoice_number else ""
            out.append(f"• {to_local(m.created_at):%d/%m/%Y} — {esc(who)} — "
                       f"{m.change_quantity} × <b>{da(m.unit_purchase_price_cents)}</b>{invoice}")
        if len(moves) > 30:
            out.append(f"… et {len(moves) - 30} achat(s) plus ancien(s).")
        out.append("")
    if len(found) > 5:
        out.append(f"… et {len(found) - 5} autre(s) produit(s). Précisez la recherche.")
    return "\n".join(out).strip()


def day_report(session: Session, word: str = "") -> str:
    """Rapport détaillé (administrateur) : chaque vente avec ses produits et
    son bénéfice, les achats, les retours, les versements, les frais, puis
    le résumé (chiffre d'affaires, bénéfice net, espèces)."""
    try:
        start, end, local_start, local_end, label = period_bounds(word)
    except ValueError:
        return ("Exemples : <code>/jour</code>, <code>/jour hier</code>, <code>/jour 06/11</code>, "
                "<code>/jour semaine</code>")
    suppliers = {s.id: s.name for s in list_suppliers(session, only_active=False)}
    resellers = {r.id: r.name for r in list_resellers(session, only_active=False)}
    out = [f"📅 <b>Rapport {label}</b>"]

    # --- Ventes, ticket par ticket ---
    tickets: dict[int, list] = {}
    for m in sorted(list_sales(session, start=local_start, end=local_end),
                    key=lambda m: (m.created_at, m.id)):
        tickets.setdefault(m.movement_batch_id or -m.id, []).append(m)
    revenue = sum(m.unit_sale_price_cents * abs(m.change_quantity) for ms in tickets.values() for m in ms)
    gross = sum(m.profit_cents for ms in tickets.values() for m in ms)
    out.append(f"\n🧾 <b>Ventes</b> ({len(tickets)} ticket(s) · {da(revenue)})")
    for batch_id, ms in tickets.items():
        first = ms[0]
        total = sum(m.unit_sale_price_cents * abs(m.change_quantity) for m in ms)
        profit = sum(m.profit_cents for m in ms)
        who = resellers.get(first.reseller_id, "Client comptoir")
        out.append(f"<b>{to_local(first.created_at):%H:%M}</b> #{batch_id} {esc(who)} — "
                   f"<b>{da(total)}</b> (bénéf. {da(profit)})")
        for m in ms:
            d = m.display
            name = article_label(d.category, d.phone_model, d.reference, m.model_label) if d else "?"
            out.append(f"   {abs(m.change_quantity)} × {esc(name)} à {da(m.unit_sale_price_cents)}")
    if not tickets:
        out.append("aucune")

    # --- Achats fournisseurs, par facture ---
    purchases: dict[int, list] = {}
    for m in session.scalars(
        select(StockMovement)
        .where(StockMovement.change_quantity > 0, StockMovement.supplier_id.is_not(None),
               StockMovement.return_id.is_(None),
               StockMovement.created_at >= start, StockMovement.created_at <= end)
        .order_by(StockMovement.created_at, StockMovement.id)
    ):
        purchases.setdefault(m.movement_batch_id or -m.id, []).append(m)
    bought = sum(m.unit_purchase_price_cents * m.change_quantity for ms in purchases.values() for m in ms)
    out.append(f"\n📥 <b>Achats</b> ({len(purchases)} · {da(bought)})")
    for ms in purchases.values():
        first = ms[0]
        total = sum(m.unit_purchase_price_cents * m.change_quantity for m in ms)
        invoice = f" fact. {esc(first.invoice_number)}" if first.invoice_number else ""
        out.append(f"<b>{to_local(first.created_at):%H:%M}</b> {esc(suppliers.get(first.supplier_id, '?'))}"
                   f"{invoice} — {len(ms)} produit(s), {sum(m.change_quantity for m in ms)} pcs — "
                   f"<b>{da(total)}</b> (payé {da(first.supplier_versement_cents)})")
    if not purchases:
        out.append("aucun")

    # --- Retours ---
    docs = session.scalars(
        select(ReturnDoc).where(ReturnDoc.created_at >= start, ReturnDoc.created_at <= end)
        .order_by(ReturnDoc.created_at)
    ).all()
    out.append(f"\n↩️ <b>Retours</b> ({len(docs)})")
    settlement = {"debt": "dette", "cash": "espèces", "exchange": "échange", "legacy": "—"}
    for doc in docs:
        kind = "client" if doc.kind == "customer" else "fournisseur"
        who = (resellers.get(doc.reseller_id, "Client comptoir") if doc.kind == "customer"
               else suppliers.get(doc.supplier_id, "?"))
        items = ", ".join(
            f"{line.quantity} × {article_label(line.display.category, line.display.phone_model, line.display.reference)}"
            for line in doc.lines
        )
        out.append(f"<b>{to_local(doc.created_at):%H:%M}</b> R{doc.id} {kind} {esc(who)} — "
                   f"{da(doc.amount_cents)} ({settlement.get(doc.settlement, doc.settlement)}) : {esc(items)}")
    if not docs:
        out.append("aucun")

    # --- Versements et frais ---
    received = [p for p in session.scalars(
        select(ResellerPayment).where(ResellerPayment.created_at >= start, ResellerPayment.created_at <= end)
    ) if getattr(p, "kind", "payment") != "adjust"]
    paid = session.scalars(
        select(SupplierPayment).where(SupplierPayment.created_at >= start, SupplierPayment.created_at <= end,
                                      SupplierPayment.kind == "payment")
    ).all()
    if received or paid:
        out.append("\n💵 <b>Versements</b>")
        out += [f"• reçu de {esc(resellers.get(p.reseller_id, '?'))} : {da(p.amount_cents)}" for p in received]
        out += [f"• payé à {esc(suppliers.get(p.supplier_id, '?'))} : {da(p.amount_cents)}" for p in paid]
    expenses = session.scalars(
        select(Expense).where(Expense.expense_date >= local_start, Expense.expense_date <= local_end)
    ).all()
    if expenses:
        out.append("\n💸 <b>Frais</b>")
        out += [f"• {esc(e.kind)} : {da(e.amount_cents)}" + (f" — {esc(e.note)}" if e.note else "")
                for e in expenses]

    # --- Résumé ---
    returns_margin = sum_return_deduction_cents(session, start=local_start, end=local_end)
    expenses_total = sum(e.amount_cents for e in expenses)
    out.append("\n📊 <b>Résumé</b>")
    out.append(f"Chiffre d'affaires : <b>{da(revenue)}</b>")
    out.append(f"Bénéfice brut : <b>{da(gross)}</b>")
    if returns_margin:
        out.append(f"− Retours : {da(returns_margin)}")
    if expenses_total:
        out.append(f"− Frais : {da(expenses_total)}")
    out.append(f"Bénéfice net : <b>{da(gross - returns_margin - expenses_total)}</b>")
    out.append(cash(session, word).splitlines()[-1].replace("Solde espèces", "Espèces de la période"))
    return "\n".join(out)
