"""Page « CA » — ventes réelles, chiffre d'affaires et déclarations."""

from __future__ import annotations

import csv
import datetime

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDateEdit,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app import session as _session
from app.ca import list_declarations, sum_revenue_cents
from app.database import session_scope
from app.money import format_da
from app.timeutil import to_local
from app.period import PERIOD_CHOICES, bounds_for_period
from app.labels import article_label
from app.services import list_sales, sum_expenses_cents, sum_return_deduction_cents
from app.ui.ca_declaration_dialog import CADeclarationDialog
from app.ui.widgets import ALIGN_RIGHT, EmptyState, apply_card_shadow, right_align_headers

SALE_COLUMNS = [
    "Date",
    "Produit",
    "Type",
    "Quantité",
    "Prix d'achat unitaire",
    "Prix de vente unitaire",
    "Bénéfice unitaire",
    "Bénéfice total",
]

# Prix d'achat, de vente, bénéfice unitaire et total : alignés à droite.
MONEY_COLUMNS = range(4, 8)

DECL_COLUMNS = [
    "Date", "Espèces", "Stock", "Clients doivent", "Avoirs clients",
    "Dû fournisseurs", "Avoirs fourn.", "CA", "Bénéfice net", "Commentaire",
]

SALE_PRICE_TYPE_LABELS = {"retail": "Détail", "wholesale": "Gros"}


class ProfitTab(QWidget):
    """Liste des ventes réelles et leur bénéfice, filtrable par période."""

    def __init__(self) -> None:
        super().__init__()
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(14)

        outer.addWidget(self._build_filters_card())

        table_card = QFrame()
        table_card.setObjectName("Card")
        apply_card_shadow(table_card)
        table_layout = QVBoxLayout(table_card)
        table_layout.setContentsMargins(16, 14, 16, 12)
        table_layout.setSpacing(8)

        actions_row = QHBoxLayout()
        actions_row.addStretch()
        export_button = QPushButton("⬇  Exporter")
        export_button.setObjectName("SecondaryButton")
        export_button.clicked.connect(self._on_export_csv)
        actions_row.addWidget(export_button)
        table_layout.addLayout(actions_row)

        self.sales_table = QTableWidget(0, len(SALE_COLUMNS))
        self.sales_table.setHorizontalHeaderLabels(SALE_COLUMNS)
        self.sales_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.sales_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.sales_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.sales_table.setAlternatingRowColors(True)
        self.sales_table.setShowGrid(False)
        self.sales_table.verticalHeader().setVisible(False)
        self.sales_table.verticalHeader().setDefaultSectionSize(40)
        self.sales_table.setFrameShape(QFrame.Shape.NoFrame)
        self.sales_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        # La colonne Produit (catégorie + modèle, parfois long) prend la place restante.
        self.sales_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.sales_table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        right_align_headers(self.sales_table, MONEY_COLUMNS)
        table_layout.addWidget(self.sales_table, stretch=1)

        self.sales_empty_state = EmptyState(
            "💵",
            "Aucune vente enregistrée",
            "Les ventes réalisées via « Sortie de stock » (motif Vente) apparaîtront ici.",
        )
        table_layout.addWidget(self.sales_empty_state, stretch=1)

        outer.addWidget(table_card, stretch=3)
        outer.addWidget(self._build_declarations_card(), stretch=2)

    def _build_declarations_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("Card")
        apply_card_shadow(card)
        self._declarations_card = card
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(8)
        head = QHBoxLayout()
        title = QLabel("Déclarations")
        title.setStyleSheet("font-size: 15px; font-weight: 700;")
        head.addWidget(title)
        head.addStretch()
        declare = QPushButton("📋  Déclarer")
        declare.clicked.connect(self._on_declare)
        head.addWidget(declare)
        layout.addLayout(head)
        self.decl_table = QTableWidget(0, len(DECL_COLUMNS))
        self.decl_table.setHorizontalHeaderLabels(DECL_COLUMNS)
        self.decl_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.decl_table.setAlternatingRowColors(True)
        self.decl_table.setShowGrid(False)
        self.decl_table.verticalHeader().setVisible(False)
        self.decl_table.setFrameShape(QFrame.Shape.NoFrame)
        self.decl_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.decl_table.horizontalHeader().setStretchLastSection(True)
        right_align_headers(self.decl_table, range(1, len(DECL_COLUMNS) - 1))
        layout.addWidget(self.decl_table, stretch=1)
        card.setVisible(_session.is_admin())
        return card

    def _on_declare(self) -> None:
        start, end = self._resolve_bounds()
        if CADeclarationDialog(start, end, parent=self).exec():
            self._render_declarations()

    def _render_declarations(self) -> None:
        self._declarations_card.setVisible(_session.is_admin())
        if not _session.is_admin():
            return
        with session_scope() as session:
            decls = list_declarations(session)
        self.decl_table.setRowCount(len(decls))
        for r, d in enumerate(decls):
            values = [
                d.declared_at.strftime("%d/%m/%Y %H:%M"),
                format_da(d.cash_cents),
                format_da(d.stock_cents),
                format_da(d.client_debt_cents),
                format_da(d.client_credit_cents),
                format_da(d.supplier_debt_cents),
                format_da(d.supplier_credit_cents),
                format_da(d.revenue_cents),
                format_da(d.profit_cents),
                d.comment,
            ]
            for c, v in enumerate(values):
                item = QTableWidgetItem(v)
                if 1 <= c < len(values) - 1:
                    item.setTextAlignment(ALIGN_RIGHT)
                self.decl_table.setItem(r, c, item)

    def _build_filters_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("Card")
        apply_card_shadow(card)
        layout = QHBoxLayout(card)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(12)

        period_label = QLabel("Période")
        layout.addWidget(period_label)

        self.period_combo = QComboBox()
        self.period_combo.addItems(PERIOD_CHOICES)
        self.period_combo.setCurrentText("Ce mois-ci")
        layout.addWidget(self.period_combo)

        self.start_date_edit = QDateEdit(QDate.currentDate())
        self.start_date_edit.setCalendarPopup(True)
        self.start_date_edit.setVisible(False)
        self.start_date_edit.dateChanged.connect(self.refresh)
        layout.addWidget(self.start_date_edit)

        to_label = QLabel("→")
        to_label.setVisible(False)
        self._to_label = to_label
        layout.addWidget(to_label)

        self.end_date_edit = QDateEdit(QDate.currentDate())
        self.end_date_edit.setCalendarPopup(True)
        self.end_date_edit.setVisible(False)
        self.end_date_edit.dateChanged.connect(self.refresh)
        layout.addWidget(self.end_date_edit)

        layout.addStretch()

        ca_col = QVBoxLayout()
        ca_col.setSpacing(1)
        ca_lbl = QLabel("Chiffre d'affaires")
        ca_lbl.setStyleSheet("color: #8991ac; font-weight: 600; font-size: 11px;")
        ca_col.addWidget(ca_lbl)
        self.revenue_label = QLabel("0 DA")
        self.revenue_label.setStyleSheet("font-size: 20px; font-weight: 700; color: #0f172a;")
        ca_col.addWidget(self.revenue_label)
        layout.addLayout(ca_col)
        layout.addSpacing(18)

        # Bénéfice brut
        gross_col = QVBoxLayout()
        gross_col.setSpacing(1)
        gross_lbl = QLabel("Ventes (marge)")
        gross_lbl.setStyleSheet("color: #8991ac; font-weight: 600; font-size: 11px;")
        gross_col.addWidget(gross_lbl)
        self.gross_profit_label = QLabel("0 DA")
        self.gross_profit_label.setStyleSheet("font-size: 14px; font-weight: 700; color: #374151;")
        gross_col.addWidget(self.gross_profit_label)
        layout.addLayout(gross_col)

        minus_lbl = QLabel("−")
        minus_lbl.setStyleSheet("font-size: 16px; color: #9ca3af; padding: 0 4px;")
        layout.addWidget(minus_lbl)

        # Retours déduits
        ret_col = QVBoxLayout()
        ret_col.setSpacing(1)
        ret_lbl = QLabel("Retours")
        ret_lbl.setStyleSheet("color: #8991ac; font-weight: 600; font-size: 11px;")
        ret_col.addWidget(ret_lbl)
        self.returns_label = QLabel("0 DA")
        self.returns_label.setStyleSheet("font-size: 14px; font-weight: 700; color: #ef4444;")
        ret_col.addWidget(self.returns_label)
        layout.addLayout(ret_col)

        minus_lbl2 = QLabel("−")
        minus_lbl2.setStyleSheet("font-size: 16px; color: #9ca3af; padding: 0 4px;")
        layout.addWidget(minus_lbl2)

        # Frais déduits (page Frais)
        exp_col = QVBoxLayout()
        exp_col.setSpacing(1)
        exp_lbl = QLabel("Frais")
        exp_lbl.setStyleSheet("color: #8991ac; font-weight: 600; font-size: 11px;")
        exp_col.addWidget(exp_lbl)
        self.expenses_label = QLabel("0 DA")
        self.expenses_label.setStyleSheet("font-size: 14px; font-weight: 700; color: #ef4444;")
        exp_col.addWidget(self.expenses_label)
        layout.addLayout(exp_col)

        eq_lbl = QLabel("=")
        eq_lbl.setStyleSheet("font-size: 16px; color: #9ca3af; padding: 0 4px;")
        layout.addWidget(eq_lbl)

        # Bénéfice net
        net_col = QVBoxLayout()
        net_col.setSpacing(1)
        net_subtitle = QLabel("Bénéfice net")
        net_subtitle.setStyleSheet("color: #8991ac; font-weight: 600; font-size: 11px;")
        net_col.addWidget(net_subtitle)
        self.total_profit_label = QLabel("0 DA")
        self.total_profit_label.setStyleSheet(
            "font-size: 20px; font-weight: 700; color: #2563eb;"
        )
        net_col.addWidget(self.total_profit_label)
        layout.addLayout(net_col)

        self.period_combo.currentTextChanged.connect(self._on_period_changed)

        return card

    def _on_period_changed(self, period: str) -> None:
        is_custom = period == "Plage personnalisée"
        self.start_date_edit.setVisible(is_custom)
        self._to_label.setVisible(is_custom)
        self.end_date_edit.setVisible(is_custom)
        self.refresh()

    def _resolve_bounds(self) -> tuple[datetime.datetime | None, datetime.datetime | None]:
        period = self.period_combo.currentText()
        if period == "Plage personnalisée":
            start = datetime.datetime.combine(
                self.start_date_edit.date().toPython(), datetime.time.min
            )
            end = datetime.datetime.combine(
                self.end_date_edit.date().toPython(), datetime.time.max
            )
            return start, end
        return bounds_for_period(period)

    def refresh(self) -> None:
        start, end = self._resolve_bounds()

        with session_scope() as session:
            sales = list_sales(session, start=start, end=end)
            self._current_rows = [
                (
                    to_local(m.created_at).strftime("%d/%m/%Y %H:%M"),
                    # Catégorie + modèle compatible, comme sur le ticket (ex. « AFF P20 LITE »).
                    article_label(m.display.category, m.display.phone_model, m.display.reference, m.model_label),
                    SALE_PRICE_TYPE_LABELS.get(m.sale_price_type, ""),
                    abs(m.change_quantity),
                    format_da(m.unit_purchase_price_cents),
                    format_da(m.unit_sale_price_cents),
                    format_da(m.unit_sale_price_cents - m.unit_purchase_price_cents),
                    format_da(m.profit_cents),
                )
                for m in sales
            ]
            gross_cents = sum(m.profit_cents for m in sales)
            deduction_cents = sum_return_deduction_cents(session, start=start, end=end)
            expenses_cents = sum_expenses_cents(session, start=start, end=end)
            net_cents = gross_cents - deduction_cents - expenses_cents
            revenue_cents = sum_revenue_cents(session, start=start, end=end)

        self.gross_profit_label.setText(format_da(gross_cents))
        self.returns_label.setText(format_da(deduction_cents))
        self.returns_label.setStyleSheet(
            f"font-size: 14px; font-weight: 700; color: {'#ef4444' if deduction_cents > 0 else '#9ca3af'};"
        )
        self.expenses_label.setText(format_da(expenses_cents))
        self.expenses_label.setStyleSheet(
            f"font-size: 14px; font-weight: 700; color: {'#ef4444' if expenses_cents > 0 else '#9ca3af'};"
        )
        self.total_profit_label.setText(format_da(net_cents))
        self.revenue_label.setText(format_da(revenue_cents))
        self._render_table()
        self._render_declarations()

    def _render_table(self) -> None:
        rows = self._current_rows
        has_rows = len(rows) > 0
        self.sales_table.setVisible(has_rows)
        self.sales_empty_state.setVisible(not has_rows)

        self.sales_table.setRowCount(len(rows))
        for row_index, values in enumerate(rows):
            for column_index, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if column_index in MONEY_COLUMNS:
                    item.setTextAlignment(ALIGN_RIGHT)
                self.sales_table.setItem(row_index, column_index, item)

    def _on_export_csv(self) -> None:
        if not self._current_rows:
            QMessageBox.information(self, "Exporter", "Aucune vente à exporter.")
            return

        file_path, _ = QFileDialog.getSaveFileName(
            self, "Exporter les ventes", "ventes.csv", "Fichiers CSV (*.csv)"
        )
        if not file_path:
            return

        try:
            with open(file_path, "w", newline="", encoding="utf-8-sig") as csv_file:
                writer = csv.writer(csv_file, delimiter=";")
                writer.writerow(SALE_COLUMNS)
                writer.writerows(self._current_rows)
        except OSError as error:
            QMessageBox.warning(self, "Erreur d'export", f"Impossible d'écrire le fichier : {error}")
            return

        QMessageBox.information(self, "Export réussi", f"{len(self._current_rows)} vente(s) exportée(s).")
