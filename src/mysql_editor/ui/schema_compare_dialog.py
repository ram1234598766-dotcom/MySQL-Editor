"""Dialogs for selecting schemas and reviewing safe migration drafts."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)


_STATUS_LABELS = {
    "source_only": "Missing in destination",
    "target_only": "Destination only",
    "changed": "Definition changed",
    "type_changed": "Object type changed",
    "same": "Identical",
}

_RISK_LABELS = {
    "none": "No structural delta",
    "low": "Low",
    "medium": "Medium",
    "high": "High",
    "critical": "Critical",
    "unknown": "Review required",
}


class SchemaCompareSelectionDialog(QDialog):
    """Choose two schemas visible to the current MySQL account."""

    def __init__(self, schemas: list[str], active_schema: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Compare MySQL schemas")
        self.setMinimumWidth(460)

        root = QVBoxLayout(self)
        intro = QLabel(
            "Compare two schemas on the current MySQL server. This reads metadata only; "
            "it does not change the active schema or modify database objects."
        )
        intro.setWordWrap(True)
        intro.setObjectName("mutedText")
        root.addWidget(intro)

        form = QFormLayout()
        self.source_combo = QComboBox(self)
        self.target_combo = QComboBox(self)
        for schema in sorted({str(value) for value in schemas if str(value)}, key=str.casefold):
            self.source_combo.addItem(schema, schema)
            self.target_combo.addItem(schema, schema)
        if active_schema:
            source_index = self.source_combo.findData(active_schema)
            if source_index >= 0:
                self.source_combo.setCurrentIndex(source_index)
            target_index = self.target_combo.findData(
                next((item for item in schemas if item != active_schema), "")
            )
            if target_index >= 0:
                self.target_combo.setCurrentIndex(target_index)
        form.addRow("Source schema", self.source_combo)
        form.addRow("Destination schema", self.target_combo)
        root.addLayout(form)

        note = QLabel(
            "Source-only base tables can be included in a review-only CREATE TABLE draft. "
            "Changed objects are shown as DDL diffs; destination-only objects are preserved."
        )
        note.setWordWrap(True)
        note.setObjectName("mutedText")
        root.addWidget(note)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok,
            parent=self,
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Compare")
        buttons.accepted.connect(self._accept_selection)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    @property
    def source_schema(self) -> str:
        return str(self.source_combo.currentData() or "")

    @property
    def target_schema(self) -> str:
        return str(self.target_combo.currentData() or "")

    def _accept_selection(self) -> None:
        if not self.source_schema or not self.target_schema:
            QMessageBox.warning(self, "Choose schemas", "Select both schemas before comparing.")
            return
        if self.source_schema.casefold() == self.target_schema.casefold():
            QMessageBox.warning(
                self, "Choose different schemas",
                "The source and destination schemas must be different.",
            )
            return
        self.accept()


class SchemaComparisonResultsDialog(QDialog):
    """Inspect object-level DDL differences and open a non-executing migration draft."""

    open_migration_requested = Signal(str)

    def __init__(self, result: dict[str, Any], parent=None) -> None:
        super().__init__(parent)
        self.result = dict(result or {})
        source = str(self.result.get("source_schema") or "")
        target = str(self.result.get("target_schema") or "")
        self.setWindowTitle(f"Schema comparison — {source} → {target}")
        self.setMinimumSize(1040, 640)
        self.resize(1380, 820)

        root = QVBoxLayout(self)
        heading = QLabel(f"{source}  →  {target}")
        heading.setObjectName("panelTitle")
        heading.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(heading)

        counts = self.result.get("counts") or {}
        summary = QLabel(
            f"{int(counts.get('source_only', 0)):,} missing in destination  ·  "
            f"{int(counts.get('changed', 0)):,} changed  ·  "
            f"{int(counts.get('type_changed', 0)):,} type changes  ·  "
            f"{int(counts.get('target_only', 0)):,} destination only  ·  "
            f"{int(counts.get('same', 0)):,} identical"
        )
        summary.setObjectName("mutedText")
        root.addWidget(summary)

        risk_counts = self.result.get("risk_counts") or {}
        risk_summary = QLabel(
            "Structural review: "
            f"{int(risk_counts.get('critical', 0)):,} critical  ·  "
            f"{int(risk_counts.get('high', 0)):,} high  ·  "
            f"{int(risk_counts.get('medium', 0)):,} medium  ·  "
            f"{int(risk_counts.get('low', 0)):,} low  ·  "
            f"{int(risk_counts.get('unknown', 0)):,} require manual review.  "
            f"CREATE draft: {int(self.result.get('generated_table_count', 0)):,} table(s); "
            f"withheld: {int(self.result.get('withheld_table_count', 0)):,}."
        )
        risk_summary.setObjectName("mutedText")
        risk_summary.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(risk_summary)

        disclaimer = QLabel(
            "Read-only comparison. No SQL is executed. The generated draft creates only "
            "source-only base tables; it never drops destination objects or auto-generates "
            "ALTER, VIEW, or data-copy operations. Review dependencies, privileges, and DDL "
            "before using the draft."
        )
        disclaimer.setWordWrap(True)
        disclaimer.setObjectName("mutedText")
        root.addWidget(disclaimer)

        self.table = QTableWidget(self)
        self.table.setObjectName("schemaComparisonObjects")
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels([
            "Object", "Source type", "Destination type", "Comparison", "Migration risk",
        ])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 320)
        self.table.setColumnWidth(1, 140)
        self.table.setColumnWidth(2, 160)
        self.table.setColumnWidth(3, 160)
        self.table.setColumnWidth(4, 150)
        self.table.setMaximumHeight(270)
        objects = self.result.get("objects") or []
        self.table.setRowCount(len(objects))
        for row, item in enumerate(objects):
            values = (
                item.get("name", ""),
                item.get("source_type", "") or "—",
                item.get("target_type", "") or "—",
                _STATUS_LABELS.get(item.get("status"), str(item.get("status", "Unknown"))),
                _RISK_LABELS.get(
                    item.get("risk_level"),
                    str(item.get("risk_level", "Review required")),
                ),
            )
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                if column == 0:
                    cell.setData(Qt.ItemDataRole.UserRole, item)
                self.table.setItem(row, column, cell)
        self.table.currentCellChanged.connect(self._show_object_detail)
        root.addWidget(self.table)

        self.detail_tabs = QTabWidget(self)
        self.detail_view = QPlainTextEdit(self.detail_tabs)
        self.detail_view.setReadOnly(True)
        self.detail_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.detail_view.setPlaceholderText("Select an object to inspect its comparison details.")
        self.detail_tabs.addTab(self.detail_view, "Object diff")

        migration_page = QWidget(self.detail_tabs)
        migration_layout = QVBoxLayout(migration_page)
        migration_note = QLabel(
            "Review-only CREATE TABLE draft. Only base tables missing from the destination "
            "are included in parent-before-child foreign-key order where metadata permits. "
            "Cyclic or unbuildable dependency chains are withheld. Review engine/options, "
            "external references, and environment-specific settings before execution."
        )
        migration_note.setWordWrap(True)
        migration_note.setObjectName("mutedText")
        migration_layout.addWidget(migration_note)
        self.migration_view = QPlainTextEdit(migration_page)
        self.migration_view.setObjectName("schemaMigrationDraft")
        self.migration_view.setReadOnly(True)
        self.migration_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.migration_view.setPlainText(str(self.result.get("migration_sql") or ""))
        migration_layout.addWidget(self.migration_view, 1)
        self.detail_tabs.addTab(migration_page, "Migration draft")
        root.addWidget(self.detail_tabs, 1)

        notes = [str(value) for value in (self.result.get("migration_notes") or [])]
        if notes:
            note_label = QLabel("Not generated automatically: " + "  ·  ".join(notes[:8]))
            note_label.setWordWrap(True)
            note_label.setObjectName("mutedText")
            note_label.setTextFormat(Qt.TextFormat.PlainText)
            root.addWidget(note_label)

        footer = QHBoxLayout()
        self.copy_button = QPushButton("Copy migration draft", self)
        self.copy_button.setEnabled(bool(self.migration_view.toPlainText().strip()))
        self.copy_button.clicked.connect(self._copy_migration)
        footer.addWidget(self.copy_button)
        self.open_button = QPushButton("Open migration draft in SQL editor", self)
        self.open_button.setEnabled(bool(self.migration_view.toPlainText().strip()))
        self.open_button.clicked.connect(self._open_migration)
        footer.addWidget(self.open_button)
        footer.addStretch(1)
        close_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=self)
        close_box.rejected.connect(self.reject)
        footer.addWidget(close_box)
        root.addLayout(footer)

        if objects:
            self.table.selectRow(0)
            self._show_object_detail(0, 0, -1, -1)
        else:
            self.detail_view.setPlainText("No tables or views were found in either schema.")

    def _show_object_detail(
        self,
        current_row: int,
        _current_column: int,
        _previous_row: int,
        _previous_column: int,
    ) -> None:
        if not 0 <= current_row < self.table.rowCount():
            return
        first = self.table.item(current_row, 0)
        item = first.data(Qt.ItemDataRole.UserRole) if first is not None else {}
        if not isinstance(item, dict):
            return
        detail = str(item.get("detail") or "")
        diff_text = str(item.get("diff") or "")
        migration_sql = str(item.get("migration_sql") or "")
        risk_level = _RISK_LABELS.get(
            item.get("risk_level"), str(item.get("risk_level", "Review required"))
        )
        parts = [detail, "", f"Migration review risk: {risk_level}"]
        for reason in item.get("risk_reasons") or []:
            parts.append(f"  • {reason}")
        structure_diff = item.get("structure_diff") or {}
        for key, label in (
            ("columns", "Columns"),
            ("indexes", "Indexes"),
            ("foreign_keys", "Foreign keys"),
        ):
            changes = structure_diff.get(key) or {}
            if not any(changes.get(group) for group in ("added", "removed", "changed")):
                continue
            parts.extend(["", f"{label}"])
            for group, verb in (("added", "Added"), ("removed", "Removed")):
                names = [str(value.get("name") or "(unnamed)") for value in changes.get(group, [])]
                if names:
                    parts.append(f"{verb}: " + ", ".join(names[:30]))
            for value in changes.get("changed", [])[:30]:
                before = value.get("source") or {}
                after = value.get("target") or {}
                for field in value.get("fields", []):
                    parts.append(
                        f"Changed {value.get('name')} — {field}: "
                        f"{before.get(field)!s} → {after.get(field)!s}"
                    )
        if diff_text:
            parts.extend(["", diff_text])
        if migration_sql:
            parts.extend(["", "CREATE TABLE draft for this object:", migration_sql])
        elif item.get("status") == "source_only":
            parts.extend([
                "",
                "No statement was generated for this object. Check whether it is a view "
                "or whether MySQL returned a usable CREATE TABLE definition.",
            ])
        self.detail_view.setPlainText("\n".join(parts))

    def _copy_migration(self) -> None:
        text = self.migration_view.toPlainText()
        if not text.strip():
            return
        QApplication.clipboard().setText(text)

    def _open_migration(self) -> None:
        text = self.migration_view.toPlainText()
        if not text.strip():
            return
        self.open_migration_requested.emit(text)
        self.accept()
