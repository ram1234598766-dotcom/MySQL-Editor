"""Searchable local SQL execution audit viewer; records contain metadata, not SQL text."""
from __future__ import annotations

import csv
import os
import tempfile
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)


def csv_safe_cell(value: Any) -> Any:
    """Neutralize spreadsheet formula prefixes in user-controlled CSV text fields."""
    if not isinstance(value, str):
        return value
    leading_trimmed = value.lstrip()
    if value.startswith(("\\t", "\\r")) or leading_trimmed[:1] in {"=", "+", "-", "@"}:
        return "'" + value
    return value


AUDIT_COLUMNS = (
    ("id", "Event"),
    ("occurred_at", "Time (UTC)"),
    ("profile_name", "Profile"),
    ("environment", "Environment"),
    ("schema_name", "Schema"),
    ("statement_index", "Statement"),
    ("risk_level", "Risk"),
    ("outcome", "Outcome"),
    ("duration_ms", "Duration (ms)"),
    ("rows_fetched", "Rows fetched"),
    ("affected_rows", "Affected rows"),
    ("warning_count", "Warnings"),
)


class ExecutionAuditDialog(QDialog):
    """Display, filter, export, or clear the bounded local execution-audit trail."""

    def __init__(self, repository, parent=None):
        super().__init__(parent)
        self.repository = repository
        self.setWindowTitle("Local execution audit")
        self.setMinimumSize(980, 560)
        self.resize(1260, 720)

        root = QVBoxLayout(self)
        heading = QLabel("SQL execution audit")
        heading.setObjectName("dialogTitle")
        root.addWidget(heading)

        disclosure = QLabel(
            "This device-local log records statement index, environment, risk category, "
            "outcome, timing, fetched/affected row counts, and warning counts. "
            "It never stores SQL text, parameter values, result rows, credentials, or raw driver errors. "
            "It is a troubleshooting aid—not tamper-proof or centralized compliance logging. "
            "The newest 2,000 statement records are retained."
        )
        disclosure.setWordWrap(True)
        disclosure.setObjectName("mutedText")
        root.addWidget(disclosure)

        search_row = QHBoxLayout()
        self.search = QLineEdit(self)
        self.search.setObjectName("executionAuditSearch")
        self.search.setPlaceholderText(
            "Filter by profile, environment, schema, risk, outcome, or time…"
        )
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._apply_filter)
        search_row.addWidget(self.search, 1)
        self.count_label = QLabel(self)
        self.count_label.setObjectName("mutedText")
        search_row.addWidget(self.count_label)
        root.addLayout(search_row)

        self.table = QTableWidget(self)
        self.table.setObjectName("executionAuditTable")
        self.table.setColumnCount(len(AUDIT_COLUMNS))
        self.table.setHorizontalHeaderLabels([label for _key, label in AUDIT_COLUMNS])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.horizontalHeader().setStretchLastSection(False)
        root.addWidget(self.table, 1)

        actions = QHBoxLayout()
        self.export_button = QPushButton("Export visible CSV…", self)
        self.export_button.clicked.connect(self.export_visible_csv)
        actions.addWidget(self.export_button)
        self.clear_button = QPushButton("Clear local audit…", self)
        self.clear_button.clicked.connect(self.clear_audit)
        actions.addWidget(self.clear_button)
        actions.addStretch(1)
        close_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=self)
        close_box.rejected.connect(self.reject)
        actions.addWidget(close_box)
        root.addLayout(actions)

        self._events: list[dict[str, Any]] = []
        self.reload_events()

    @staticmethod
    def _searchable_text(event: dict[str, Any]) -> str:
        return " ".join(
            str(event.get(key, "") or "") for key, _label in AUDIT_COLUMNS
        ).casefold()

    def reload_events(self) -> None:
        self._events = self.repository.audit_events(limit=2000)
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(self._events))
        for row_index, event in enumerate(self._events):
            for column_index, (key, _label) in enumerate(AUDIT_COLUMNS):
                value = event.get(key)
                if key == "statement_index":
                    value = f"{value}/{event.get('statement_count', 1)}"
                elif key == "affected_rows" and value is None:
                    value = "—"
                elif key in {"duration_ms", "rows_fetched", "warning_count", "id"}:
                    value = f"{max(0, int(value or 0)):,}"
                item = QTableWidgetItem(str(value if value is not None else ""))
                if key in {"id", "duration_ms", "rows_fetched", "affected_rows", "warning_count"}:
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                if column_index == 0:
                    item.setData(Qt.ItemDataRole.UserRole, event)
                self.table.setItem(row_index, column_index, item)
        self.table.setSortingEnabled(True)
        self._apply_filter(self.search.text())

    def _apply_filter(self, text: str) -> None:
        query = str(text or "").strip().casefold()
        visible = 0
        for row in range(self.table.rowCount()):
            first = self.table.item(row, 0)
            event = first.data(Qt.ItemDataRole.UserRole) if first is not None else {}
            show = not query or query in self._searchable_text(event or {})
            self.table.setRowHidden(row, not show)
            visible += int(show)
        self.count_label.setText(f"{visible:,} of {self.table.rowCount():,} record(s)")
        self.export_button.setEnabled(visible > 0)

    def export_visible_csv(self) -> None:
        visible_events = []
        for row in range(self.table.rowCount()):
            if self.table.isRowHidden(row):
                continue
            first = self.table.item(row, 0)
            event = first.data(Qt.ItemDataRole.UserRole) if first is not None else None
            if isinstance(event, dict):
                visible_events.append(event)
        if not visible_events:
            return
        path_text, _selected_filter = QFileDialog.getSaveFileName(
            self,
            "Export execution audit",
            str(Path.home() / "mysql-editor-execution-audit.csv"),
            "CSV files (*.csv)",
        )
        if not path_text:
            return
        destination = Path(path_text)
        if destination.suffix.casefold() != ".csv":
            destination = destination.with_suffix(".csv")
        temporary_path: str | None = None
        try:
            descriptor, temporary_path = tempfile.mkstemp(
                prefix=f".{destination.name}.",
                suffix=".tmp",
                dir=str(destination.parent),
            )
            with os.fdopen(descriptor, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow([label for _key, label in AUDIT_COLUMNS])
                for event in visible_events:
                    values = []
                    for key, _label in AUDIT_COLUMNS:
                        value = event.get(key)
                        if key == "statement_index":
                            value = f"{value}/{event.get('statement_count', 1)}"
                        elif key == "affected_rows" and value is None:
                            value = ""
                        values.append(csv_safe_cell(value if value is not None else ""))
                    writer.writerow(values)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_path, destination)
            temporary_path = None
        except (OSError, UnicodeError, csv.Error) as exc:
            QMessageBox.warning(
                self,
                "Audit export failed",
                "The audit CSV could not be written. Any existing destination file was preserved.\n\n"
                + str(exc),
            )
            return
        finally:
            if temporary_path:
                try:
                    os.unlink(temporary_path)
                except OSError:
                    pass
        QMessageBox.information(
            self,
            "Audit exported",
            f"Exported {len(visible_events):,} visible audit record(s) to:\n{destination}",
        )

    def clear_audit(self) -> None:
        count = len(self._events)
        if not count:
            return
        answer = QMessageBox.question(
            self,
            "Clear local execution audit",
            f"Delete all {count:,} local execution-audit record(s)? This cannot be undone. "
            "The log contains metadata only and is not uploaded anywhere.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.repository.clear_audit_events()
        self.reload_events()
