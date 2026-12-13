"""Regression coverage for the customizable SQL workspace dashboard."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from mysql_editor.ui.dashboard import (
    DEFAULT_DASHBOARD_PREFERENCES,
    DashboardPreferencesDialog,
    DashboardWidget,
    normalize_dashboard_preferences,
)


_APP = QApplication.instance() or QApplication([])


def test_dashboard_preferences_normalize_unknown_duplicate_and_invalid_values():
    preferences = normalize_dashboard_preferences(
        ["quick_actions", "unknown", "quick_actions", "overview"],
        ["open_tabs", "invalid", "overview", "open_tabs"],
        "invalid-layout",
        "dense",
    )

    assert preferences == {
        "order": [
            "quick_actions", "overview", "connection", "open_tabs", "starter_queries"
        ],
        "visible": ["open_tabs", "overview"],
        "layout": "two-column",
        "density": "comfortable",
    }
    assert normalize_dashboard_preferences(visible="corrupted")["visible"] == list(
        DEFAULT_DASHBOARD_PREFERENCES["visible"]
    )


def test_dashboard_preferences_default_safely_when_settings_are_missing():
    assert normalize_dashboard_preferences() == DEFAULT_DASHBOARD_PREFERENCES


def test_dashboard_snapshot_updates_metrics_and_open_tab_navigation():
    dashboard = DashboardWidget()
    opened_tabs = []
    dashboard.tab_requested.connect(opened_tabs.append)
    dashboard.update_snapshot({
        "connection_state": "Connected",
        "connection_target": "Development · localhost:3306",
        "schema": "app_db",
        "server_version": "8.4.3",
        "tls_mode": "Verify identity",
        "rows_fetched": 1250,
        "last_duration_ms": 83,
        "open_tabs": [
            {"label": "orders.sql", "modified": False},
            {"label": "report.sql", "modified": True},
        ],
    })

    assert dashboard.metric_values["connection"].text() == "Connected"
    assert dashboard.metric_values["schema"].text() == "app_db"
    assert dashboard.metric_values["schema"].textFormat() == Qt.TextFormat.PlainText
    assert dashboard.metric_values["tabs"].text() == "2"
    assert dashboard.metric_values["rows"].text() == "1,250"
    assert dashboard.connection_values["last_query"].text() == "83 ms"
    assert dashboard.open_tabs_list.count() == 2
    assert dashboard.open_tabs_list.item(1).text().endswith("report.sql *")

    dashboard.open_tabs_list.itemActivated.emit(dashboard.open_tabs_list.item(1))
    assert opened_tabs == [1]


def test_dashboard_quick_actions_and_templates_emit_intents_without_execution():
    dashboard = DashboardWidget()
    actions = []
    templates = []
    dashboard.action_requested.connect(actions.append)
    dashboard.template_requested.connect(templates.append)

    dashboard.action_buttons["new_query"].click()
    dashboard.template_buttons["tables"].click()

    assert actions == ["new_query"]
    assert len(templates) == 1
    assert "information_schema.TABLES" in templates[0]
    assert templates[0].startswith("SELECT TABLE_SCHEMA")


def test_dashboard_customization_can_hide_reorder_and_change_density():
    dialog = DashboardPreferencesDialog(DEFAULT_DASHBOARD_PREFERENCES)
    first = dialog.card_list.takeItem(0)
    dialog.card_list.insertItem(4, first)
    first.setCheckState(Qt.CheckState.Unchecked)
    dialog.layout_combo.setCurrentIndex(dialog.layout_combo.findData("single-column"))
    dialog.density_combo.setCurrentIndex(dialog.density_combo.findData("compact"))

    preferences = dialog.preferences()

    assert preferences["order"][0] == "quick_actions"
    assert "overview" not in preferences["visible"]
    assert preferences["layout"] == "single-column"
    assert preferences["density"] == "compact"


def test_dashboard_apply_preferences_hides_cards_and_restores_defaults():
    dashboard = DashboardWidget()
    custom = {
        "order": ["connection", "overview"],
        "visible": ["overview"],
        "layout": "single-column",
        "density": "compact",
    }
    dashboard.apply_preferences(custom)

    assert dashboard.current_preferences()["order"][0] == "connection"
    assert dashboard._card_widgets["connection"].isHidden()
    assert not dashboard._card_widgets["overview"].isHidden()

    dashboard.apply_preferences(DEFAULT_DASHBOARD_PREFERENCES)
    assert dashboard.current_preferences() == DEFAULT_DASHBOARD_PREFERENCES
    assert not dashboard._card_widgets["connection"].isHidden()
