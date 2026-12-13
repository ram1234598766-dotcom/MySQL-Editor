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
            "quick_actions", "overview", "server_metrics", "connection", "workspace_context",
            "results", "open_tabs", "recent_history", "saved_queries", "starter_queries"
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

    assert preferences["order"][0] == "server_metrics"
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



def test_live_server_metrics_are_formatted_with_a_visible_sample_time():
    dashboard = DashboardWidget()
    dashboard.update_server_metrics(
        {
            "uptime_seconds": 90061,
            "threads_connected": 8,
            "threads_running": 2,
            "max_used_connections": 14,
            "slow_queries": 3,
            "questions": 1200,
            "connections": 99,
            "bytes_received": 4096,
            "bytes_sent": 8192,
            "aborted_connects": 1,
        },
        observed_at="2026-12-13T12:00:00+00:00",
    )

    assert dashboard.server_values["uptime_seconds"].text() == "1d 1h"
    assert dashboard.server_values["threads_connected"].text() == "8"
    assert dashboard.server_values["threads_running"].text() == "2"
    assert dashboard.server_values["questions"].text() == "1,200"
    assert dashboard.server_values["bytes_received"].text() == "4,096"
    assert "Live server sample" in dashboard.metrics_status.text()
    assert "12:00:00" in dashboard.metrics_status.text()


def test_live_server_metrics_show_unavailable_and_disconnected_states():
    dashboard = DashboardWidget()
    dashboard.update_server_metrics(error="SHOW GLOBAL STATUS was denied.")
    assert "unavailable" in dashboard.metrics_status.text().casefold()
    assert "denied" in dashboard.metrics_status.text()

    dashboard.update_server_metrics(connected=False)
    assert dashboard.server_values["questions"].text() == "Not connected"
    assert not dashboard.refresh_metrics_button.isEnabled()


def test_dashboard_recent_history_and_saved_query_items_emit_open_requests():
    dashboard = DashboardWidget()
    opened_sql = []
    opened_paths = []
    dashboard.query_requested.connect(opened_sql.append)
    dashboard.saved_query_requested.connect(opened_paths.append)
    dashboard.update_snapshot({
        "connection_state": "Connected",
        "history_enabled": True,
        "recent_history": [{
            "created_at": "12:00",
            "status": "success",
            "sql_text": "SELECT [REDACTED] FROM orders;",
        }],
        "saved_queries": [{
            "name": "daily-report.sql",
            "path": "C:/MySQL-Editor/saved_queries/daily-report.sql",
        }],
    })

    dashboard.recent_history_list.itemActivated.emit(dashboard.recent_history_list.item(0))
    dashboard.saved_queries_list.itemActivated.emit(dashboard.saved_queries_list.item(0))

    assert opened_sql == ["SELECT [REDACTED] FROM orders;"]
    assert opened_paths == ["C:/MySQL-Editor/saved_queries/daily-report.sql"]



def test_dashboard_result_set_list_emits_selection_without_running_sql():
    dashboard = DashboardWidget()
    selected = []
    dashboard.result_requested.connect(selected.append)
    dashboard.update_snapshot({
        "results": [
            {"label": "SELECT orders", "row_count": 125, "kind": "rows"},
            {"label": "UPDATE orders", "row_count": 3, "kind": "status"},
        ],
    })

    assert dashboard.results_list.count() == 2
    assert "125 row(s)" in dashboard.results_list.item(0).text()
    dashboard.results_list.itemActivated.emit(dashboard.results_list.item(1))
    assert selected == [1]


def test_dashboard_transaction_shortcuts_follow_live_transaction_state():
    dashboard = DashboardWidget()
    dashboard.update_snapshot({"transaction_open": False})
    assert not dashboard.action_buttons["commit"].isEnabled()
    assert not dashboard.action_buttons["rollback"].isEnabled()
    assert "No open transaction" in dashboard.workspace_values["transaction"].text()

    dashboard.update_snapshot({"transaction_open": True, "connection_state": "Connected"})
    assert dashboard.action_buttons["commit"].isEnabled()
    assert dashboard.action_buttons["rollback"].isEnabled()
    assert "Commit or Rollback" in dashboard.workspace_values["transaction"].text()

    dashboard.update_snapshot({
        "transaction_open": True,
        "connection_state": "Connected",
        "query_running": True,
    })
    assert not dashboard.action_buttons["commit"].isEnabled()
    assert not dashboard.action_buttons["rollback"].isEnabled()



def test_dashboard_server_rates_use_counter_deltas_and_rebaseline_after_reset(monkeypatch):
    sample_times = iter([10.0, 15.0, 20.0, 25.0])
    monkeypatch.setattr("mysql_editor.ui.dashboard.monotonic", lambda: next(sample_times))
    dashboard = DashboardWidget()

    dashboard.update_server_metrics({
        "questions": 1000,
        "bytes_received": 10_000,
        "bytes_sent": 4_096,
    })
    assert dashboard.server_values["questions_per_second"].text() == "Calibrating"

    dashboard.update_server_metrics({
        "questions": 1025,
        "bytes_received": 20_000,
        "bytes_sent": 8_192,
    })
    assert dashboard.server_values["questions_per_second"].text() == "5.0 q/s"
    assert dashboard.server_values["bytes_received_per_second"].text() == "2.0 KiB/s"
    assert dashboard.server_values["bytes_sent_per_second"].text() == "819.2 B/s"

    dashboard.update_server_metrics({
        "questions": 5,
        "bytes_received": 25_000,
        "bytes_sent": 8_192,
    })
    assert dashboard.server_values["questions_per_second"].text() == (
        "Counter reset · recalibrating"
    )
    assert dashboard.server_values["bytes_received_per_second"].text() == "1.0 KiB/s"
    assert dashboard.server_values["bytes_sent_per_second"].text() == "0.0 B/s"

    dashboard.update_server_metrics({
        "questions": 15,
        "bytes_received": 30_000,
        "bytes_sent": 9_216,
    })
    assert dashboard.server_values["questions_per_second"].text() == "2.0 q/s"
    assert dashboard.server_values["bytes_received_per_second"].text() == "1.0 KiB/s"
    assert dashboard.server_values["bytes_sent_per_second"].text() == "204.8 B/s"


def test_dashboard_metric_freshness_marks_stale_samples_and_preserves_errors():
    dashboard = DashboardWidget()
    dashboard.update_server_metrics(
        {"questions": 10},
        observed_at="2026-12-13T12:00:00+00:00",
    )
    sampled_at = dashboard._last_metric_sample_at
    assert sampled_at is not None

    dashboard.refresh_metrics_freshness(now_monotonic=sampled_at + 44)
    assert "Live server sample" in dashboard.metrics_status.text()

    dashboard.refresh_metrics_freshness(now_monotonic=sampled_at + 46)
    assert dashboard.metrics_status.text().startswith("Stale")
    assert "46s ago" in dashboard.metrics_status.text()

    dashboard.refresh_metrics_freshness(now_monotonic=sampled_at + 20)
    assert "Live server sample" in dashboard.metrics_status.text()
    assert not dashboard._metrics_stale

    dashboard.update_server_metrics(error="SHOW GLOBAL STATUS was denied.")
    dashboard.refresh_metrics_freshness(now_monotonic=sampled_at + 1_000)
    assert "unavailable" in dashboard.metrics_status.text().casefold()
    assert "denied" in dashboard.metrics_status.text()
