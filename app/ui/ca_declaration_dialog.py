"""Fenêtre « Déclarer » de la page CA : espèces comptées + photo de la situation."""

from __future__ import annotations

import datetime

from PySide6.QtCore import QDateTime, Qt
from PySide6.QtWidgets import (
    QDateTimeEdit,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app import session as _session
from app.ca import compute_snapshot, create_declaration
from app.database import session_scope
from app.money import da_to_cents, format_da
from app.services import StockError
from app.ui.frameless_dialog import FramelessDialog
from app.ui.widgets import ModernDoubleSpinBox


class CADeclarationDialog(FramelessDialog):
    def __init__(self, period_start=None, period_end=None, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(500)
        self.setModal(True)
        self._start, self._end = period_start, period_end
        with session_scope() as session:
            snap = compute_snapshot(session, start=period_start, end=period_end)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._make_header("📋  Déclarer le CA", height=54))
        body = QWidget()
        body.setObjectName("DialogBody")
        body.setStyleSheet("QWidget#DialogBody { background: white; }")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(12)

        grid = QGridLayout()
        grid.setVerticalSpacing(8)
        row = 0

        def add_row(label: str, widget) -> None:
            nonlocal row
            grid.addWidget(QLabel(label), row, 0)
            if isinstance(widget, str):
                widget = QLabel(f"<b>{widget}</b>")
                widget.setAlignment(Qt.AlignmentFlag.AlignRight)
            grid.addWidget(widget, row, 1)
            row += 1

        self._when = QDateTimeEdit(QDateTime.currentDateTime())
        self._when.setCalendarPopup(True)
        self._when.setDisplayFormat("dd/MM/yyyy HH:mm")
        self._when.setMinimumHeight(34)
        add_row("Date et heure :", self._when)

        self._cash = ModernDoubleSpinBox()
        self._cash.setRange(0, 999_999_999)
        self._cash.setDecimals(2)
        self._cash.setSuffix(" DA")
        self._cash.setMinimumHeight(36)
        add_row("Espèces dans la caisse :", self._cash)

        add_row("Stock disponible (prix d'achat) :", format_da(snap.stock_cents))
        add_row("Les clients vous doivent :", format_da(snap.client_debt_cents))
        add_row("Avoirs clients :", format_da(snap.client_credit_cents))
        add_row("Vous devez aux fournisseurs :", format_da(snap.supplier_debt_cents))
        add_row("Avoirs fournisseurs :", format_da(snap.supplier_credit_cents))
        add_row("Chiffre d'affaires (période affichée) :", format_da(snap.revenue_cents))
        add_row("Bénéfice net (période affichée) :", format_da(snap.profit_cents))

        self._comment = QLineEdit()
        self._comment.setPlaceholderText("Commentaire (facultatif)")
        self._comment.setMinimumHeight(34)
        add_row("Commentaire :", self._comment)
        layout.addLayout(grid)

        note = QLabel(
            "Stock et soldes sont ceux d'aujourd'hui, figés à l'enregistrement. "
            "La déclaration ne modifie ni le stock, ni la caisse, ni les comptes."
        )
        note.setWordWrap(True)
        note.setStyleSheet("font-size: 12px; color: #94a3b8;")
        layout.addWidget(note)

        self._error = QLabel("")
        self._error.setStyleSheet("color: #dc2626;")
        self._error.hide()
        layout.addWidget(self._error)

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("✕  Annuler")
        cancel.setObjectName("SecondaryButton")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        ok = QPushButton("✔  Enregistrer")
        ok.clicked.connect(self._on_save)
        buttons.addWidget(ok)
        layout.addLayout(buttons)
        root.addWidget(body)

    def _on_save(self) -> None:
        declared_at: datetime.datetime = self._when.dateTime().toPython()
        try:
            with session_scope() as session:
                create_declaration(
                    session,
                    declared_at=declared_at,
                    cash_cents=da_to_cents(self._cash.value()),
                    comment=self._comment.text(),
                    period_start=self._start,
                    period_end=self._end,
                    created_by=_session.get_current_cashier_name(),
                )
        except StockError as error:
            self._error.setText(str(error))
            self._error.show()
            return
        self.accept()
