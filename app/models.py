"""Modèles ORM — stock des pièces (afficheurs, batteries, autres)."""

from __future__ import annotations

import datetime

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


class Category(Base):
    """Une catégorie de produit (ex : Afficheur, Batterie) — gérée par
    l'utilisateur dans les Paramètres, et réutilisée partout où une
    catégorie de produit est proposée (voir app/ui/display_dialog.py)."""

    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(primary_key=True)

    name: Mapped[str] = mapped_column(String(50), unique=True, index=True)

    # Couleur hexadécimale (« #7c3aed ») du badge de la catégorie dans le
    # tableau des produits — choisie dans CATEGORY_PALETTE (app/services.py).
    color: Mapped[str] = mapped_column(String(7), default="", server_default="")

    created_at: Mapped[datetime.datetime] = mapped_column(default=_now)

    def __repr__(self) -> str:
        return f"<Category {self.name}>"


class Display(Base):
    """Une pièce en stock (afficheur, batterie ou autre — voir `category`)."""

    __tablename__ = "displays"

    id: Mapped[int] = mapped_column(primary_key=True)

    reference: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    category: Mapped[str] = mapped_column(String(50), default="Afficheur", index=True)
    brand: Mapped[str] = mapped_column(String(100), default="", index=True)
    phone_model: Mapped[str] = mapped_column(String(150), default="", index=True)
    quality: Mapped[str] = mapped_column(String(50), default="")

    # Montants stockés en centimes de dinar pour éviter les erreurs
    # d'arrondi liées aux nombres flottants (1 DA = 100 centimes).
    purchase_price_cents: Mapped[int] = mapped_column(default=0)
    # Deux prix de vente fixes : détail (unité) et gros (revendeurs) —
    # le choix appliqué à chaque vente est tracé sur le StockMovement.
    sale_price_retail_cents: Mapped[int] = mapped_column(default=0)
    sale_price_wholesale_cents: Mapped[int] = mapped_column(default=0)

    quantity: Mapped[int] = mapped_column(default=0)
    min_stock: Mapped[int] = mapped_column(default=1)

    notes: Mapped[str] = mapped_column(Text, default="")
    # Références et modèles des produits fusionnés dans celui-ci (un par
    # ligne) — pour que la recherche retrouve encore l'ancienne référence.
    aliases: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Emplacement physique de la pièce : type de rangement (Boîte,
    # Compartiment, Tiroir, Chariot) + numéro. Jamais utilisé par la
    # recherche (voir app/locations.py).
    location_kind: Mapped[str] = mapped_column(String(20), default="", server_default="")
    location_number: Mapped[str] = mapped_column(String(10), default="", server_default="")
    is_active: Mapped[bool] = mapped_column(default=True)

    created_at: Mapped[datetime.datetime] = mapped_column(default=_now)
    updated_at: Mapped[datetime.datetime] = mapped_column(default=_now, onupdate=_now)

    movements: Mapped[list["StockMovement"]] = relationship(
        back_populates="display", cascade="all, delete-orphan"
    )

    @property
    def is_low_stock(self) -> bool:
        return self.quantity <= self.min_stock

    def __repr__(self) -> str:
        return f"<Display {self.reference}>"


class StockMovement(Base):
    """Historique des entrées/sorties de stock d'une pièce."""

    __tablename__ = "stock_movements"

    id: Mapped[int] = mapped_column(primary_key=True)

    display_id: Mapped[int] = mapped_column(ForeignKey("displays.id"), index=True)
    display: Mapped["Display"] = relationship(back_populates="movements")

    change_quantity: Mapped[int]  # positif = entrée, négatif = sortie
    quantity_before: Mapped[int]
    quantity_after: Mapped[int]
    reason: Mapped[str] = mapped_column(String(255), default="")

    # Renseignés uniquement pour une sortie de motif "Vente" — les prix sont
    # figés au moment de la vente pour que le bénéfice historique ne bouge
    # jamais si le prix d'achat ou de vente de l'afficheur change ensuite.
    is_sale: Mapped[bool] = mapped_column(default=False, index=True)
    unit_purchase_price_cents: Mapped[int] = mapped_column(default=0)
    unit_sale_price_cents: Mapped[int] = mapped_column(default=0)
    # Purement informatif : quel prix (détail/gros) a été appliqué à cette
    # vente. N'entre pas dans le calcul de profit_cents ci-dessous, qui se
    # base uniquement sur unit_sale_price_cents déjà figé.
    sale_price_type: Mapped[str] = mapped_column(String(10), default="")

    # Renseigné uniquement si ce mouvement a été généré par une réparation
    # (consommation de pièce) — permet de remonter du mouvement de stock à
    # la réparation exacte qui l'a causé.
    repair_id: Mapped[int | None] = mapped_column(
        ForeignKey("repairs.id"), default=None, index=True
    )

    # Renseigné uniquement pour une entrée de motif "Achat fournisseur" —
    # trace qui a livré cette pièce, sans figer un fournisseur unique sur
    # le produit lui-même (un produit reçoit des livraisons de fournisseurs
    # différents dans le temps).
    supplier_id: Mapped[int | None] = mapped_column(
        ForeignKey("suppliers.id"), default=None, index=True
    )
    supplier: Mapped["Supplier | None"] = relationship()

    # Renseigné uniquement pour une sortie en "Prix gros" — trace à quel
    # revendeur cette vente a été faite.
    reseller_id: Mapped[int | None] = mapped_column(
        ForeignKey("resellers.id"), default=None, index=True
    )
    reseller: Mapped["Reseller | None"] = relationship()

    # Identifiant de lot : tous les mouvements d'une même opération partagent
    # le même movement_batch_id — permet l'édition groupée (annuler + recréer).
    movement_batch_id: Mapped[int | None] = mapped_column(default=None, index=True)

    # Lien vers le lot d'origine (vente ou entrée stock) quand ce mouvement
    # est un retour — permet d'afficher les retours dans le détail de la vente.
    linked_batch_id: Mapped[int | None] = mapped_column(default=None, index=True)

    # Nom du caissier figé au moment de la vente (snapshot — reste valide même
    # si le compte est renommé ou supprimé par la suite).
    cashier_name: Mapped[str] = mapped_column(String(100), default="")

    # Montant versé par le revendeur lors de cette vente (0 si non renseigné).
    versement_cents: Mapped[int] = mapped_column(default=0)
    # Remise globale appliquée à ce lot de vente (en centimes, avant répartition).
    remise_cents: Mapped[int] = mapped_column(default=0)
    # Solde du revendeur figé AVANT cette vente (snapshot pour historique ticket).
    reseller_balance_before_cents: Mapped[int] = mapped_column(default=0)
    # Montant versé au fournisseur lors de cet achat.
    supplier_versement_cents: Mapped[int] = mapped_column(default=0)
    # Solde du fournisseur figé AVANT cet achat (snapshot pour ticket).
    supplier_balance_before_cents: Mapped[int] = mapped_column(default=0)

    # Bon de retour (ReturnDoc) à l'origine de ce mouvement, le cas échéant.
    return_id: Mapped[int | None] = mapped_column(default=None, index=True)

    # N° de la facture du fournisseur, saisi lors d'un achat (facultatif).
    invoice_number: Mapped[str] = mapped_column(String(50), default="", server_default="")

    # Modèle compatible choisi à la vente (ex. « 9A ») — vide si non précisé.
    model_label: Mapped[str] = mapped_column(String(150), default="", server_default="")

    # Prix unitaire AVANT remise (affiché sur le ticket, la remise apparaît
    # en bas). unit_sale_price_cents reste le prix après remise, qui sert aux
    # bénéfices, dettes et retours. 0 pour les ventes d'avant la v2.4.23.
    unit_list_price_cents: Mapped[int] = mapped_column(default=0, server_default="0")

    created_at: Mapped[datetime.datetime] = mapped_column(default=_now, index=True)

    @property
    def profit_cents(self) -> int:
        """Bénéfice total de cette ligne de mouvement (0 si non-vente)."""
        if not self.is_sale:
            return 0
        unit_profit = self.unit_sale_price_cents - self.unit_purchase_price_cents
        return unit_profit * abs(self.change_quantity)

    def __repr__(self) -> str:
        return f"<StockMovement display_id={self.display_id} change={self.change_quantity}>"


class Repair(Base):
    """Une réparation facturée à un client, consommant des pièces du stock."""

    __tablename__ = "repairs"

    id: Mapped[int] = mapped_column(primary_key=True)

    client_name: Mapped[str] = mapped_column(String(150), default="")
    client_phone: Mapped[str] = mapped_column(String(30), default="")
    phone_brand: Mapped[str] = mapped_column(String(100), default="")
    phone_model: Mapped[str] = mapped_column(String(150), default="")
    description: Mapped[str] = mapped_column(Text, default="")

    # Le prix détail de chaque pièce inclut déjà la pose/main d'œuvre —
    # charged_price_cents est donc calculé (somme des prix détail des
    # pièces consommées moins discount_cents), jamais saisi directement.
    discount_cents: Mapped[int] = mapped_column(default=0)
    charged_price_cents: Mapped[int] = mapped_column(default=0)

    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime.datetime] = mapped_column(default=_now, index=True)

    items: Mapped[list["RepairItem"]] = relationship(
        back_populates="repair", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<Repair id={self.id} client={self.client_name}>"


class RepairItem(Base):
    """Une pièce consommée par une réparation (quantité + coût figé)."""

    __tablename__ = "repair_items"

    id: Mapped[int] = mapped_column(primary_key=True)

    repair_id: Mapped[int] = mapped_column(ForeignKey("repairs.id"), index=True)
    repair: Mapped["Repair"] = relationship(back_populates="items")

    display_id: Mapped[int] = mapped_column(ForeignKey("displays.id"), index=True)
    display: Mapped["Display"] = relationship()

    quantity: Mapped[int]
    # Prix d'achat figé au moment de la réparation, pour cohérence avec
    # StockMovement.unit_purchase_price_cents (même logique de snapshot).
    unit_purchase_price_cents: Mapped[int] = mapped_column(default=0)
    # Prix détail figé (pose/main d'œuvre incluse) — sert de base au calcul
    # de Repair.charged_price_cents, avant application de la remise globale.
    unit_sale_price_cents: Mapped[int] = mapped_column(default=0)

    def __repr__(self) -> str:
        return f"<RepairItem repair_id={self.repair_id} display_id={self.display_id}>"


class Reseller(Base):
    """Un revendeur du carnet d'adresses (achats en gros)."""

    __tablename__ = "resellers"

    id: Mapped[int] = mapped_column(primary_key=True)

    name: Mapped[str] = mapped_column(String(150), index=True)
    phone: Mapped[str] = mapped_column(String(30), default="")
    address: Mapped[str] = mapped_column(Text, default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(default=True)
    # Solde courant en centimes. Positif = le revendeur doit de l'argent.
    # Négatif = on lui doit (ex. retour sans remboursement).
    balance_cents: Mapped[int] = mapped_column(default=0)

    created_at: Mapped[datetime.datetime] = mapped_column(default=_now)
    updated_at: Mapped[datetime.datetime] = mapped_column(default=_now, onupdate=_now)

    def __repr__(self) -> str:
        return f"<Reseller {self.name}>"


class ResellerPayment(Base):
    """Versement d'un revendeur — réduit son solde sans mouvement de stock."""

    __tablename__ = "reseller_payments"

    id: Mapped[int] = mapped_column(primary_key=True)

    reseller_id: Mapped[int] = mapped_column(ForeignKey("resellers.id"), index=True)
    reseller: Mapped["Reseller"] = relationship()

    # "payment" (versement) ou "adjust" (solde corrigé par l'administrateur).
    kind: Mapped[str] = mapped_column(String(20), default="payment", server_default="payment")
    amount_cents: Mapped[int]
    balance_before_cents: Mapped[int] = mapped_column(default=0)
    balance_after_cents: Mapped[int] = mapped_column(default=0)
    note: Mapped[str] = mapped_column(String(255), default="")
    cashier_name: Mapped[str] = mapped_column(String(100), default="")

    created_at: Mapped[datetime.datetime] = mapped_column(default=_now, index=True)

    def __repr__(self) -> str:
        return f"<ResellerPayment reseller_id={self.reseller_id} amount={self.amount_cents}>"


class Supplier(Base):
    """Un fournisseur du carnet d'adresses (origine des pièces en stock)."""

    __tablename__ = "suppliers"

    id: Mapped[int] = mapped_column(primary_key=True)

    name: Mapped[str] = mapped_column(String(150), index=True)
    phone: Mapped[str] = mapped_column(String(30), default="")
    address: Mapped[str] = mapped_column(Text, default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(default=True)
    # Solde cumulé envers le fournisseur : > 0 = on lui doit, < 0 = il nous doit.
    balance_cents: Mapped[int] = mapped_column(default=0)

    created_at: Mapped[datetime.datetime] = mapped_column(default=_now)
    updated_at: Mapped[datetime.datetime] = mapped_column(default=_now, onupdate=_now)

    def __repr__(self) -> str:
        return f"<Supplier {self.name}>"


class SupplierPayment(Base):
    """Versement à un fournisseur (réduit ce qu'on lui doit), ou ajustement
    manuel du solde par l'administrateur (kind = "adjust")."""

    __tablename__ = "supplier_payments"

    id: Mapped[int] = mapped_column(primary_key=True)

    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    supplier: Mapped["Supplier"] = relationship()

    kind: Mapped[str] = mapped_column(String(20), default="payment")
    amount_cents: Mapped[int]
    balance_before_cents: Mapped[int] = mapped_column(default=0)
    balance_after_cents: Mapped[int] = mapped_column(default=0)
    note: Mapped[str] = mapped_column(String(255), default="")
    cashier_name: Mapped[str] = mapped_column(String(100), default="")

    created_at: Mapped[datetime.datetime] = mapped_column(default=_now, index=True)

    def __repr__(self) -> str:
        return f"<SupplierPayment supplier_id={self.supplier_id} amount={self.amount_cents}>"


class User(Base):
    """Compte utilisateur — caissier ou administrateur."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)

    username: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(100), default="")
    password_hash: Mapped[str] = mapped_column(String(64), default="")
    password_salt: Mapped[str] = mapped_column(String(32), default="")
    role: Mapped[str] = mapped_column(String(10), default="cashier")  # "admin" | "cashier"
    is_active: Mapped[bool] = mapped_column(default=True)

    created_at: Mapped[datetime.datetime] = mapped_column(default=_now)

    def __repr__(self) -> str:
        return f"<User {self.username} ({self.role})>"


class StockBatch(Base):
    """Un lot d'entrée de stock — utilisé pour le calcul FIFO du prix d'achat.

    Chaque achat fournisseur (ou toute entrée de stock) crée un lot avec
    le prix unitaire d'achat. Lors d'une vente, les lots les plus anciens
    sont consommés en premier (FIFO) : quantity_remaining diminue jusqu'à 0.
    """

    __tablename__ = "stock_batches"

    id: Mapped[int] = mapped_column(primary_key=True)

    display_id: Mapped[int] = mapped_column(ForeignKey("displays.id"), index=True)

    quantity_original: Mapped[int]
    quantity_remaining: Mapped[int]
    unit_purchase_price_cents: Mapped[int] = mapped_column(default=0)
    # Prix gros de ce lot : tant que le lot est le plus ancien en stock, il
    # devient le prix gros du produit (voir app/lot_pricing.py). None pour
    # les lots créés avant la v2.4.22 (prix de la fiche produit).
    sale_price_wholesale_cents: Mapped[int | None] = mapped_column(default=None)

    supplier_id: Mapped[int | None] = mapped_column(
        ForeignKey("suppliers.id"), default=None, index=True
    )

    movement_batch_id: Mapped[int | None] = mapped_column(default=None, index=True)

    created_at: Mapped[datetime.datetime] = mapped_column(default=_now, index=True)

    def __repr__(self) -> str:
        return (
            f"<StockBatch display_id={self.display_id} "
            f"remaining={self.quantity_remaining}/{self.quantity_original}>"
        )


class LotAllocation(Base):
    """Pièces d'un lot (StockBatch) consommées par une sortie de stock
    (vente, ajustement, réparation). Permet de remettre une pièce dans son
    lot d'origine (modification de vente, retour client). `quantity` =
    pièces encore sorties : diminue quand des pièces reviennent.

    N'existe que pour les sorties faites depuis la v2.4.21."""

    __tablename__ = "lot_allocations"

    id: Mapped[int] = mapped_column(primary_key=True)
    movement_id: Mapped[int] = mapped_column(ForeignKey("stock_movements.id"), index=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("stock_batches.id"), index=True)
    quantity: Mapped[int]
    unit_cost_cents: Mapped[int] = mapped_column(default=0)

    def __repr__(self) -> str:
        return f"<LotAllocation movement={self.movement_id} batch={self.batch_id} qty={self.quantity}>"


class ReturnDoc(Base):
    """Un bon de retour — client/revendeur (le produit revient) ou
    fournisseur (le produit repart). Regroupe une ou plusieurs lignes
    (ReturnLine) et trace le règlement et l'effet sur la dette du contact.
    """

    __tablename__ = "returns"

    id: Mapped[int] = mapped_column(primary_key=True)

    kind: Mapped[str] = mapped_column(String(10), index=True)  # "customer" | "supplier"

    reseller_id: Mapped[int | None] = mapped_column(
        ForeignKey("resellers.id"), default=None, index=True
    )
    reseller: Mapped["Reseller | None"] = relationship()
    supplier_id: Mapped[int | None] = mapped_column(
        ForeignKey("suppliers.id"), default=None, index=True
    )
    supplier: Mapped["Supplier | None"] = relationship()

    # movement_batch_id de la vente / de l'achat d'origine (None pour un
    # renvoi fournisseur de produits défectueux, ou un ancien retour libre).
    source_batch_id: Mapped[int | None] = mapped_column(default=None, index=True)

    # "debt" (déduit de la dette / avoir), "cash" (espèces), "exchange"
    # (échange fournisseur), "legacy" (retour saisi avant cette version).
    settlement: Mapped[str] = mapped_column(String(10), default="debt")
    # "done" ou "pending" (échange fournisseur pas encore reçu).
    status: Mapped[str] = mapped_column(String(10), default="done", index=True)

    amount_cents: Mapped[int] = mapped_column(default=0)
    balance_before_cents: Mapped[int] = mapped_column(default=0)
    balance_after_cents: Mapped[int] = mapped_column(default=0)

    note: Mapped[str] = mapped_column(String(255), default="")
    cashier_name: Mapped[str] = mapped_column(String(100), default="")
    created_at: Mapped[datetime.datetime] = mapped_column(default=_now, index=True)

    lines: Mapped[list["ReturnLine"]] = relationship(
        back_populates="return_doc", cascade="all, delete-orphan", order_by="ReturnLine.id"
    )

    def __repr__(self) -> str:
        return f"<ReturnDoc #{self.id} {self.kind} {self.amount_cents}>"


class ReturnLine(Base):
    """Une ligne de bon de retour : un produit, une quantité, et les prix
    d'origine figés (prix de vente et coût d'achat pour un retour client,
    prix d'achat pour un retour fournisseur)."""

    __tablename__ = "return_lines"

    id: Mapped[int] = mapped_column(primary_key=True)

    return_id: Mapped[int] = mapped_column(ForeignKey("returns.id"), index=True)
    return_doc: Mapped["ReturnDoc"] = relationship(back_populates="lines")

    display_id: Mapped[int] = mapped_column(ForeignKey("displays.id"), index=True)
    display: Mapped["Display"] = relationship()

    quantity: Mapped[int]
    # Prix unitaire remboursé / crédité (vente d'origine pour un client,
    # achat d'origine pour un fournisseur).
    unit_price_cents: Mapped[int] = mapped_column(default=0)
    # Coût d'achat unitaire du produit (sert au bénéfice et au lot FIFO).
    unit_cost_cents: Mapped[int] = mapped_column(default=0)

    # Retour client : "good" (remis en stock) ou "defective" (mis de côté,
    # à renvoyer au fournisseur). Toujours "good" côté fournisseur.
    condition: Mapped[str] = mapped_column(String(10), default="good")

    # Mouvement de vente / d'achat d'origine.
    origin_movement_id: Mapped[int | None] = mapped_column(default=None, index=True)
    # Retour fournisseur d'un produit défectueux : ligne client d'origine.
    defective_line_id: Mapped[int | None] = mapped_column(
        ForeignKey("return_lines.id"), default=None, index=True
    )

    @property
    def total_cents(self) -> int:
        return self.unit_price_cents * self.quantity

    def __repr__(self) -> str:
        return f"<ReturnLine display_id={self.display_id} qty={self.quantity}>"


class CapitalStart(Base):
    """Point de départ du suivi du capital (onglet Capital, admin) : valeur
    du stock au prix d'achat et espèces en caisse à cette date. Le dernier
    enregistrement est le point de départ en cours."""

    __tablename__ = "capital_starts"

    id: Mapped[int] = mapped_column(primary_key=True)
    started_at: Mapped[datetime.datetime] = mapped_column(default=_now, index=True)
    stock_value_cents: Mapped[int] = mapped_column(default=0)
    cash_cents: Mapped[int] = mapped_column(default=0)
    created_by: Mapped[str] = mapped_column(String(100), default="")

    @property
    def capital_cents(self) -> int:
        return self.stock_value_cents + self.cash_cents


class Expense(Base):
    """Frais (livraison, transport…) déduits du bénéfice net de la période
    qui contient `expense_date`."""

    __tablename__ = "expenses"

    id: Mapped[int] = mapped_column(primary_key=True)
    expense_date: Mapped[datetime.datetime] = mapped_column(default=_now, index=True)
    kind: Mapped[str] = mapped_column(String(50), default="Autre")
    amount_cents: Mapped[int] = mapped_column(default=0)
    note: Mapped[str] = mapped_column(String(255), default="")
    # Nom de la personne connectée, figé à la saisie.
    cashier_name: Mapped[str] = mapped_column(String(100), default="")
    created_at: Mapped[datetime.datetime] = mapped_column(default=_now)


class CADeclaration(Base):
    """Déclaration du chiffre d'affaires (page CA) : photo figée de la
    situation — espèces comptées, stock, soldes clients et fournisseurs, CA et
    bénéfice de la période. Les montants sont copiés au moment de la
    déclaration : un changement ultérieur de stock ou de prix ne les modifie
    pas."""

    __tablename__ = "ca_declarations"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Date/heure du comptage (heure locale, saisie par l'utilisateur).
    declared_at: Mapped[datetime.datetime] = mapped_column(index=True)
    created_at: Mapped[datetime.datetime] = mapped_column(default=_now)
    # Période du CA / bénéfice (heure locale ; None = pas de borne).
    period_start: Mapped[datetime.datetime | None] = mapped_column(default=None)
    period_end: Mapped[datetime.datetime | None] = mapped_column(default=None)

    cash_cents: Mapped[int] = mapped_column(default=0)
    stock_cents: Mapped[int] = mapped_column(default=0)
    client_debt_cents: Mapped[int] = mapped_column(default=0)  # les clients nous doivent
    client_credit_cents: Mapped[int] = mapped_column(default=0)  # avoirs : on doit aux clients
    supplier_debt_cents: Mapped[int] = mapped_column(default=0)  # on doit aux fournisseurs
    supplier_credit_cents: Mapped[int] = mapped_column(default=0)  # avoirs : les fournisseurs nous doivent
    revenue_cents: Mapped[int] = mapped_column(default=0)  # CA net (ventes − retours)
    profit_cents: Mapped[int] = mapped_column(default=0)  # bénéfice net (après frais)

    comment: Mapped[str] = mapped_column(String(255), default="")
    created_by: Mapped[str] = mapped_column(String(100), default="")
