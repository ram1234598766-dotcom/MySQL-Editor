"""Customizable, local-first SQL workspace dashboard widgets and preferences."""

from __future__ import annotations

from collections.abc import Iterable
from time import monotonic

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)


METRICS_STALE_AFTER_SECONDS = 45
METRICS_RATE_MAX_INTERVAL_SECONDS = 120


CARD_LABELS = {
    "overview": "Session overview",
    "server_metrics": "Live MySQL metrics",
    "quick_actions": "Quick actions",
    "connection": "Connection details",
    "workspace_context": "Workspace context",
    "results": "Query result sets",
    "open_tabs": "Open SQL tabs",
    "recent_history": "Recent query history",
    "saved_queries": "Saved queries",
    "starter_queries": "SQL starter templates",
}
DEFAULT_DASHBOARD_PREFERENCES = {
    "order": [
        "overview", "server_metrics", "quick_actions", "connection",
        "workspace_context", "results", "open_tabs", "recent_history", "saved_queries",
        "starter_queries",
    ],
    "visible": list(CARD_LABELS),
    "layout": "two-column",
    "density": "comfortable",
}
SQL_TEMPLATES = {
    "session": (
        "Inspect the MySQL server and active schema",
        "SELECT VERSION() AS mysql_version, DATABASE() AS active_schema;",
    ),
    "tables": (
        "List tables and views in the active schema",
        "SELECT TABLE_SCHEMA, TABLE_NAME, TABLE_TYPE\n"
        "FROM information_schema.TABLES\n"
        "WHERE TABLE_SCHEMA = DATABASE()\n"
        "ORDER BY TABLE_NAME;",
    ),
    "identity": (
        "Inspect the authenticated MySQL account",
        "SELECT CURRENT_USER() AS authenticated_account, USER() AS client_identity;",
    ),
}


def _known_keys(values: object, fallback: Iterable[str]) -> list[str]:
    if not isinstance(values, (list, tuple)):
        return list(fallback)
    result: list[str] = []
    for value in values:
        key = str(value)
        if key in CARD_LABELS and key not in result:
            result.append(key)
    return result


def normalize_dashboard_preferences(
    order: object = None,
    visible: object = None,
    layout: object = None,
    density: object = None,
) -> dict:
    """Validate persisted dashboard settings and retain a deterministic card order."""
    default_order = list(DEFAULT_DASHBOARD_PREFERENCES["order"])
    normalized_order = _known_keys(order, default_order)
    normalized_order.extend(key for key in default_order if key not in normalized_order)

    if visible is None or not isinstance(visible, (list, tuple)):
        normalized_visible = list(DEFAULT_DASHBOARD_PREFERENCES["visible"])
    else:
        normalized_visible = _known_keys(visible, ())
    normalized_layout = str(layout or "two-column").strip().lower()
    if normalized_layout not in {"two-column", "single-column"}:
        normalized_layout = "two-column"
    normalized_density = str(density or "comfortable").strip().lower()
    if normalized_density not in {"comfortable", "compact"}:
        normalized_density = "comfortable"
    return {
        "order": normalized_order,
        "visible": normalized_visible,
        "layout": normalized_layout,
        "density": normalized_density,
    }


class DashboardWidget(QWidget):
    """Live dashboard for session context, SQL shortcuts and open query documents."""

    action_requested = Signal(str)
    template_requested = Signal(str)
    tab_requested = Signal(int)
    query_requested = Signal(str)
    saved_query_requested = Signal(str)
    refresh_metrics_requested = Signal()
    result_requested = Signal(int)
    customize_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("dashboardPage")
        self.setAccessibleName("MySQL Editor dashboard")
        self._preferences = normalize_dashboard_preferences()
        self._last_metric_sample: dict[str, int] | None = None
        self._last_metric_sample_at: float | None = None
        self._last_metric_sample_display = ""
        self._metrics_fresh_status_text = "Waiting for first background sample."
        self._metrics_fresh_tooltip = (
            "MySQL global-status counters are sampled every 15 seconds while the database worker is idle."
        )
        self._metrics_connected = True
        self._metrics_error = False
        self._metrics_stale = False
        self.metric_values: dict[str, QLabel] = {}
        self.connection_values: dict[str, QLabel] = {}
        self.server_values: dict[str, QLabel] = {}
        self.workspace_values: dict[str, QLabel] = {}
        self.action_buttons: dict[str, QPushButton] = {}
        self.template_buttons: dict[str, QPushButton] = {}
        self._card_widgets: dict[str, QFrame] = {}
        self._card_layouts: dict[str, QVBoxLayout] = {}
        self._metrics_freshness_timer = QTimer(self)
        self._metrics_freshness_timer.setInterval(5_000)
        self._metrics_freshness_timer.timeout.connect(self.refresh_metrics_freshness)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("dashboardScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        root.addWidget(self.scroll)

        self.content = QWidget()
        self.content.setObjectName("dashboardContent")
        self.content_layout = QVBoxLayout(self.content)
        self.content_layout.setContentsMargins(22, 20, 22, 22)
        self.content_layout.setSpacing(14)
        self.scroll.setWidget(self.content)

        self._build_hero()
        self.card_grid = QGridLayout()
        self.card_grid.setContentsMargins(0, 0, 0, 0)
        self.card_grid.setHorizontalSpacing(14)
        self.card_grid.setVerticalSpacing(14)
        self.content_layout.addLayout(self.card_grid, 1)
        self._build_cards()
        self.apply_preferences(self._preferences)

    def _build_hero(self) -> None:
        hero = QFrame()
        hero.setObjectName("dashboardHero")
        hero_layout = QHBoxLayout(hero)
        hero_layout.setContentsMargins(22, 19, 22, 19)
        hero_layout.setSpacing(16)

        intro = QVBoxLayout()
        intro.setSpacing(6)
        eyebrow = QLabel("MYSQL EDITOR  /  WORKSPACE")
        eyebrow.setObjectName("dashboardEyebrow")
        title = QLabel("Your SQL command center")
        title.setObjectName("dashboardHeroTitle")
        subtitle = QLabel(
            "A clear view of your MySQL session, open query tabs and everyday workflows."
        )
        subtitle.setObjectName("dashboardHeroSubtitle")
        subtitle.setWordWrap(True)
        intro.addWidget(eyebrow)
        intro.addWidget(title)
        intro.addWidget(subtitle)
        hero_layout.addLayout(intro, 1)

        actions = QVBoxLayout()
        actions.addStretch(1)
        self.customize_button = QPushButton("Customize dashboard")
        self.customize_button.setObjectName("dashboardPrimaryAction")
        self.customize_button.setAccessibleName("Customize dashboard cards, layout and density")
        self.customize_button.setToolTip(
            "Choose visible dashboard cards, reorder them and change the layout density."
        )
        self.customize_button.clicked.connect(self.customize_requested.emit)
        actions.addWidget(self.customize_button)
        actions.addStretch(1)
        hero_layout.addLayout(actions)
        self.content_layout.addWidget(hero)

    def _make_card(self, key: str, title: str, description: str = "") -> tuple[QFrame, QVBoxLayout]:
        frame = QFrame()
        frame.setObjectName("dashboardCard")
        frame.setAccessibleName(title)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(16, 15, 16, 16)
        layout.setSpacing(9)
        heading = QLabel(title)
        heading.setObjectName("dashboardCardTitle")
        layout.addWidget(heading)
        if description:
            detail = QLabel(description)
            detail.setObjectName("dashboardCardDescription")
            detail.setWordWrap(True)
            layout.addWidget(detail)
        self._card_widgets[key] = frame
        self._card_layouts[key] = layout
        return frame, layout

    def _build_cards(self) -> None:
        self._build_overview_card()
        self._build_server_metrics_card()
        self._build_quick_actions_card()
        self._build_connection_card()
        self._build_workspace_context_card()
        self._build_results_card()
        self._build_open_tabs_card()
        self._build_recent_history_card()
        self._build_saved_queries_card()
        self._build_starter_queries_card()

    def _build_server_metrics_card(self) -> None:
        _frame, layout = self._make_card(
            "server_metrics", "Live MySQL metrics",
            "Global counters sampled from the active MySQL session in the background.",
        )
        grid = QGridLayout()
        grid.setContentsMargins(0, 2, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        fields = (
            ("uptime_seconds", "SERVER UPTIME"),
            ("threads_connected", "CONNECTED THREADS"),
            ("threads_running", "RUNNING THREADS"),
            ("max_used_connections", "PEAK CONNECTIONS"),
            ("slow_queries", "SLOW QUERIES"),
            ("questions", "QUESTIONS"),
            ("connections", "CONNECTION ATTEMPTS"),
            ("bytes_received", "BYTES RECEIVED"),
            ("bytes_sent", "BYTES SENT"),
            ("aborted_connects", "ABORTED CONNECTS"),
            ("questions_per_second", "QUESTIONS / SEC"),
            ("bytes_received_per_second", "INBOUND / SEC"),
            ("bytes_sent_per_second", "OUTBOUND / SEC"),
        )
        for index, (key, caption) in enumerate(fields):
            metric = QFrame()
            metric.setObjectName("dashboardMetricCard")
            cell = QVBoxLayout(metric)
            cell.setContentsMargins(12, 9, 12, 10)
            cell.setSpacing(4)
            title = QLabel(caption)
            title.setObjectName("dashboardMetricCaption")
            value = QLabel("Waiting for server sample")
            value.setObjectName("dashboardMetricValue")
            value.setTextFormat(Qt.TextFormat.PlainText)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            cell.addWidget(title)
            cell.addWidget(value)
            self.server_values[key] = value
            grid.addWidget(metric, index // 3, index % 3)
        for column in range(3):
            grid.setColumnStretch(column, 1)
        layout.addLayout(grid)
        footer = QHBoxLayout()
        self.metrics_status = QLabel("Waiting for first background sample.")
        self.metrics_status.setObjectName("dashboardCardDescription")
        self.metrics_status.setAccessibleName("Live MySQL metrics freshness")
        footer.addWidget(self.metrics_status, 1)
        self.refresh_metrics_button = QPushButton("Refresh now")
        self.refresh_metrics_button.setObjectName("dashboardSecondaryAction")
        self.refresh_metrics_button.setAccessibleName("Refresh live MySQL metrics now")
        self.refresh_metrics_button.clicked.connect(self.refresh_metrics_requested.emit)
        footer.addWidget(self.refresh_metrics_button)
        layout.addLayout(footer)

    def _build_workspace_context_card(self) -> None:
        _frame, layout = self._make_card(
            "workspace_context", "Workspace context",
            "The dashboard stays linked to the active editor, schema, result grid and local tools.",
        )
        fields = (
            ("active_tab", "Active SQL tab"),
            ("editor_state", "Editor state"),
            ("schema_objects", "Loaded schema objects"),
            ("result_sets", "Current result sets"),
            ("history_items", "Saved history entries"),
            ("saved_items", "Saved SQL snippets"),
            ("transaction", "Transaction state"),
        )
        for key, caption in fields:
            row = QHBoxLayout()
            title = QLabel(caption)
            title.setObjectName("dashboardDetailLabel")
            value = QLabel("—")
            value.setObjectName("dashboardDetailValue")
            value.setTextFormat(Qt.TextFormat.PlainText)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            row.addWidget(title)
            row.addStretch(1)
            row.addWidget(value)
            layout.addLayout(row)
            self.workspace_values[key] = value

    def _build_results_card(self) -> None:
        _frame, layout = self._make_card(
            "results", "Query result sets",
            "Switch between the result sets from the most recent script without rerunning SQL.",
        )
        self.results_list = QListWidget()
        self.results_list.setObjectName("dashboardOpenTabs")
        self.results_list.setAccessibleName("Current query result sets")
        self.results_list.setMaximumHeight(190)
        self.results_list.itemActivated.connect(self._activate_result_item)
        layout.addWidget(self.results_list)

    def _activate_result_item(self, item: QListWidgetItem) -> None:
        index = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(index, int):
            self.result_requested.emit(index)

    def _build_recent_history_card(self) -> None:
        _frame, layout = self._make_card(
            "recent_history", "Recent query history",
            "Double-click an entry to reopen its redacted SQL in a new editor tab. History remains opt-in.",
        )
        self.recent_history_list = QListWidget()
        self.recent_history_list.setObjectName("dashboardOpenTabs")
        self.recent_history_list.setAccessibleName("Recent local query history")
        self.recent_history_list.setMaximumHeight(190)
        self.recent_history_list.itemActivated.connect(self._activate_history_item)
        layout.addWidget(self.recent_history_list)

    def _build_saved_queries_card(self) -> None:
        _frame, layout = self._make_card(
            "saved_queries", "Saved queries",
            "Double-click a saved SQL snippet to open it in the editor.",
        )
        self.saved_queries_list = QListWidget()
        self.saved_queries_list.setObjectName("dashboardOpenTabs")
        self.saved_queries_list.setAccessibleName("Saved SQL snippets")
        self.saved_queries_list.setMaximumHeight(190)
        self.saved_queries_list.itemActivated.connect(self._activate_saved_item)
        layout.addWidget(self.saved_queries_list)

    def _activate_history_item(self, item: QListWidgetItem) -> None:
        sql = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(sql, str) and sql.strip():
            self.query_requested.emit(sql)

    def _activate_saved_item(self, item: QListWidgetItem) -> None:
        path = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(path, str) and path:
            self.saved_query_requested.emit(path)

    def _build_overview_card(self) -> None:
        _frame, layout = self._make_card(
            "overview", "Session overview",
            "Live information from the current application session.",
        )
        grid = QGridLayout()
        grid.setContentsMargins(0, 2, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        labels = (
            ("connection", "CONNECTION"),
            ("schema", "ACTIVE SCHEMA"),
            ("tabs", "OPEN SQL TABS"),
            ("rows", "ROWS FETCHED"),
        )
        for position, (key, caption) in enumerate(labels):
            metric = QFrame()
            metric.setObjectName("dashboardMetricCard")
            metric_layout = QVBoxLayout(metric)
            metric_layout.setContentsMargins(13, 11, 13, 12)
            metric_layout.setSpacing(4)
            caption_label = QLabel(caption)
            caption_label.setObjectName("dashboardMetricCaption")
            value = QLabel("—")
            value.setObjectName("dashboardMetricValue")
            value.setTextFormat(Qt.TextFormat.PlainText)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.metric_values[key] = value
            metric_layout.addWidget(caption_label)
            metric_layout.addWidget(value)
            grid.addWidget(metric, position // 4, position % 4)
        for column in range(4):
            grid.setColumnStretch(column, 1)
        layout.addLayout(grid)

    def _make_action_button(self, key: str, label: str, primary: bool = False) -> QPushButton:
        button = QPushButton(label)
        button.setObjectName("dashboardPrimaryAction" if primary else "dashboardSecondaryAction")
        button.setMinimumHeight(38)
        button.setAccessibleName(label)
        button.clicked.connect(lambda _checked=False, action=key: self.action_requested.emit(action))
        self.action_buttons[key] = button
        return button

    def _build_quick_actions_card(self) -> None:
        _frame, layout = self._make_card(
            "quick_actions", "Quick actions",
            "Jump straight into the parts of the workspace you use most.",
        )
        grid = QGridLayout()
        grid.setContentsMargins(0, 2, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        actions = (
            ("new_query", "＋  New SQL tab", True),
            ("run_current", "▶  Run current SQL", False),
            ("format_current", "Format current SQL", False),
            ("connect", "Switch connection", False),
            ("schema", "Browse schema", False),
            ("history", "Query history", False),
            ("saved", "Saved queries", False),
            ("commit", "Commit transaction", False),
            ("rollback", "Rollback transaction", False),
        )
        for position, (key, label, primary) in enumerate(actions):
            grid.addWidget(self._make_action_button(key, label, primary), position // 2, position % 2)
        layout.addLayout(grid)

    def _build_connection_card(self) -> None:
        _frame, layout = self._make_card(
            "connection", "Connection details",
            "Connection context only. Passwords and credential material are never shown here.",
        )
        fields = (
            ("target", "Server"),
            ("server", "MySQL version"),
            ("tls", "TLS policy"),
            ("last_query", "Last query"),
        )
        for key, caption in fields:
            row = QHBoxLayout()
            label = QLabel(caption)
            label.setObjectName("dashboardDetailLabel")
            value = QLabel("—")
            value.setObjectName("dashboardDetailValue")
            value.setTextFormat(Qt.TextFormat.PlainText)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            value.setWordWrap(True)
            row.addWidget(label)
            row.addStretch(1)
            row.addWidget(value)
            layout.addLayout(row)
            self.connection_values[key] = value

    def _build_open_tabs_card(self) -> None:
        _frame, layout = self._make_card(
            "open_tabs", "Open SQL tabs",
            "Select a document to return to its editor tab.",
        )
        self.open_tabs_list = QListWidget()
        self.open_tabs_list.setObjectName("dashboardOpenTabs")
        self.open_tabs_list.setAccessibleName("Open SQL query tabs")
        self.open_tabs_list.setMaximumHeight(190)
        self.open_tabs_list.itemActivated.connect(self._activate_tab_item)
        layout.addWidget(self.open_tabs_list)

    def _build_starter_queries_card(self) -> None:
        _frame, layout = self._make_card(
            "starter_queries", "SQL starter templates",
            "Create a new query tab with a read-only inspection query.",
        )
        for key, (description, sql) in SQL_TEMPLATES.items():
            row = QHBoxLayout()
            label = QLabel(description)
            label.setObjectName("dashboardTemplateLabel")
            label.setWordWrap(True)
            row.addWidget(label, 1)
            button = QPushButton("Use")
            button.setObjectName("dashboardSecondaryAction")
            button.setAccessibleName(f"Use SQL template: {description}")
            button.setToolTip("Open this template in a new SQL editor tab. It does not execute SQL.")
            button.clicked.connect(
                lambda _checked=False, query=sql: self.template_requested.emit(query)
            )
            self.template_buttons[key] = button
            row.addWidget(button)
            layout.addLayout(row)

    def apply_preferences(self, preferences: object) -> None:
        """Apply validated ordering, visibility, column layout and spacing density."""
        if isinstance(preferences, dict):
            normalized = normalize_dashboard_preferences(
                preferences.get("order"),
                preferences.get("visible"),
                preferences.get("layout"),
                preferences.get("density"),
            )
        else:
            normalized = normalize_dashboard_preferences()
        self._preferences = normalized
        for widget in self._card_widgets.values():
            self.card_grid.removeWidget(widget)
            widget.hide()

        columns = 1 if normalized["layout"] == "single-column" else 2
        self.card_grid.setHorizontalSpacing(10 if normalized["density"] == "compact" else 14)
        self.card_grid.setVerticalSpacing(10 if normalized["density"] == "compact" else 14)
        self.content_layout.setContentsMargins(
            16 if normalized["density"] == "compact" else 22,
            14 if normalized["density"] == "compact" else 20,
            16 if normalized["density"] == "compact" else 22,
            16 if normalized["density"] == "compact" else 22,
        )
        self.content_layout.setSpacing(10 if normalized["density"] == "compact" else 14)

        row = 0
        column = 0
        visible = set(normalized["visible"])
        for key in normalized["order"]:
            if key not in visible:
                continue
            widget = self._card_widgets[key]
            widget.show()
            if columns == 1:
                self.card_grid.addWidget(widget, row, 0, 1, 1)
                row += 1
            elif key == "overview":
                if column:
                    row += 1
                    column = 0
                self.card_grid.addWidget(widget, row, 0, 1, 2)
                row += 1
            else:
                self.card_grid.addWidget(widget, row, column, 1, 1)
                if column == 1:
                    row += 1
                    column = 0
                else:
                    column = 1
        if column:
            row += 1
        self.card_grid.setColumnStretch(0, 1)
        self.card_grid.setColumnStretch(1, 1 if columns == 2 else 0)

    def current_preferences(self) -> dict:
        return {
            "order": list(self._preferences["order"]),
            "visible": list(self._preferences["visible"]),
            "layout": self._preferences["layout"],
            "density": self._preferences["density"],
        }

    def set_metrics_pending(self) -> None:
        """Reset counters when a new MySQL session is connecting or has just connected."""
        self._last_metric_sample = None
        self._last_metric_sample_at = None
        self._last_metric_sample_display = ""
        self._metrics_fresh_status_text = "Waiting for first background sample."
        self._metrics_fresh_tooltip = (
            "MySQL global-status counters are sampled every 15 seconds while the database worker is idle."
        )
        self._metrics_connected = True
        self._metrics_error = False
        self._metrics_stale = False
        for label in self.server_values.values():
            label.setText("Waiting for server sample")
        self.metrics_status.setText(self._metrics_fresh_status_text)
        self.metrics_status.setToolTip(self._metrics_fresh_tooltip)
        self.metrics_status.setAccessibleDescription(self._metrics_fresh_status_text)
        self.refresh_metrics_button.setEnabled(True)

    @staticmethod
    def _format_server_rate(value: float, metric_kind: str) -> str:
        """Format counter deltas as readable per-second values."""
        if metric_kind == "questions":
            return f"{value:,.1f} q/s"
        units = ("B/s", "KiB/s", "MiB/s", "GiB/s")
        unit_index = 0
        while value >= 1024 and unit_index < len(units) - 1:
            value /= 1024
            unit_index += 1
        return f"{value:,.1f} {units[unit_index]}"

    def update_server_metrics(
        self,
        metrics: object = None,
        *,
        observed_at: str = "",
        error: str = "",
        connected: bool = True,
    ) -> None:
        """Update MySQL counters, derived workload rates and their freshness state."""
        values = metrics if isinstance(metrics, dict) else {}
        if error:
            self._metrics_error = True
            self._metrics_connected = True
            self.refresh_metrics_button.setEnabled(True)
            for label in self.server_values.values():
                label.setText("Unavailable")
            message = f"Server metrics unavailable · {error}"
            self.metrics_status.setText(message)
            self.metrics_status.setToolTip(error)
            self.metrics_status.setAccessibleDescription(message)
            return
        if not connected:
            self._metrics_connected = False
            self._metrics_error = False
            self._last_metric_sample = None
            self._last_metric_sample_at = None
            self._last_metric_sample_display = ""
            self._metrics_stale = False
            self.refresh_metrics_button.setEnabled(False)
            for label in self.server_values.values():
                label.setText("Not connected")
            message = "Not connected · server metrics pause until reconnect."
            self.metrics_status.setText(message)
            self.metrics_status.setToolTip(message)
            self.metrics_status.setAccessibleDescription(message)
            return

        self._metrics_connected = True
        self._metrics_error = False
        self.refresh_metrics_button.setEnabled(True)
        raw_formatters = {
            "uptime_seconds": lambda value: f"{value // 86400}d {value % 86400 // 3600}h",
            "threads_connected": lambda value: f"{value:,}",
            "threads_running": lambda value: f"{value:,}",
            "max_used_connections": lambda value: f"{value:,}",
            "slow_queries": lambda value: f"{value:,}",
            "questions": lambda value: f"{value:,}",
            "connections": lambda value: f"{value:,}",
            "bytes_received": lambda value: f"{value:,}",
            "bytes_sent": lambda value: f"{value:,}",
            "aborted_connects": lambda value: f"{value:,}",
        }
        current_sample: dict[str, int] = {}
        for key, formatter in raw_formatters.items():
            raw = values.get(key)
            if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
                self.server_values[key].setText("Unavailable")
            else:
                current_sample[key] = raw
                self.server_values[key].setText(formatter(raw))

        sampled_at = monotonic()
        previous_sample = self._last_metric_sample
        previous_at = self._last_metric_sample_at
        elapsed = sampled_at - previous_at if previous_at is not None else None
        rate_fields = {
            "questions_per_second": ("questions", "questions"),
            "bytes_received_per_second": ("bytes_received", "bytes"),
            "bytes_sent_per_second": ("bytes_sent", "bytes"),
        }
        for output_key, (counter_key, metric_kind) in rate_fields.items():
            current_value = current_sample.get(counter_key)
            if current_value is None:
                display = "Unavailable"
            elif (
                previous_sample is None
                or previous_at is None
                or elapsed is None
                or elapsed <= 0
                or elapsed > METRICS_RATE_MAX_INTERVAL_SECONDS
            ):
                display = "Calibrating"
            else:
                previous_value = previous_sample.get(counter_key)
                if previous_value is None:
                    display = "Calibrating"
                elif current_value < previous_value:
                    display = "Counter reset · recalibrating"
                else:
                    display = self._format_server_rate(
                        (current_value - previous_value) / elapsed,
                        metric_kind,
                    )
            self.server_values[output_key].setText(display)

        # Replace the baseline after every successful sample. This makes a counter
        # reset or a long gap self-healing instead of keeping rates invalid forever.
        self._last_metric_sample = current_sample
        self._last_metric_sample_at = sampled_at
        self._metrics_stale = False

        if observed_at:
            try:
                from datetime import datetime

                stamp = datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
                local_stamp = stamp.astimezone()
                display_time = local_stamp.strftime("%H:%M:%S")
                self._metrics_last_sample_display = display_time
                self._metrics_fresh_status_text = (
                    f"Live server sample · updated {display_time}"
                )
                self._metrics_fresh_tooltip = (
                    f"Observed at {local_stamp.isoformat(timespec='seconds')}. "
                    "Background refresh runs every 15 seconds when the database worker is idle; "
                    "sampling pauses during queries and other database operations. "
                    f"Samples older than {METRICS_STALE_AFTER_SECONDS} seconds are marked stale."
                )
            except (TypeError, ValueError, OverflowError):
                self._metrics_last_sample_display = "recently"
                self._metrics_fresh_status_text = "Live server sample received."
                self._metrics_fresh_tooltip = (
                    "The server returned a sample. Background refresh runs every 15 seconds "
                    "when the database worker is idle."
                )
        else:
            self._metrics_last_sample_display = "recently"
            self._metrics_fresh_status_text = "Live server sample received."
            self._metrics_fresh_tooltip = (
                "The server returned a sample. Background refresh runs every 15 seconds "
                "when the database worker is idle."
            )
        self.metrics_status.setText(self._metrics_fresh_status_text)
        self.metrics_status.setToolTip(self._metrics_fresh_tooltip)
        self.metrics_status.setAccessibleDescription(self._metrics_fresh_status_text)

    def refresh_metrics_freshness(self, now_monotonic: float | None = None) -> None:
        """Mark old samples as stale without presenting their values as current."""
        if (
            not self._metrics_connected
            or self._metrics_error
            or self._last_metric_sample_at is None
        ):
            return
        now = monotonic() if now_monotonic is None else float(now_monotonic)
        age_seconds = max(0, int(now - self._last_metric_sample_at))
        if age_seconds < METRICS_STALE_AFTER_SECONDS:
            if self._metrics_stale:
                self._metrics_stale = False
                self.metrics_status.setText(self._metrics_fresh_status_text)
                self.metrics_status.setToolTip(self._metrics_fresh_tooltip)
                self.metrics_status.setAccessibleDescription(
                    self._metrics_fresh_status_text
                )
            return

        self._metrics_stale = True
        sampled_label = self._metrics_last_sample_display or "the last server sample"
        message = f"Stale · {sampled_label} · {age_seconds}s ago"
        self.metrics_status.setText(message)
        self.metrics_status.setToolTip(
            "The values above are retained from the last successful sample and are not current. "
            "Automatic sampling may be delayed while a query or another database operation is active. "
            "Choose Refresh now to request a new sample."
        )
        self.metrics_status.setAccessibleDescription(message)

    def update_snapshot(self, snapshot: dict) -> None:
        """Refresh visible dashboard values from the local MainWindow session state."""
        state = str(snapshot.get("connection_state", "Disconnected"))
        schema = str(snapshot.get("schema", "") or "Not selected")
        tabs = snapshot.get("open_tabs", [])
        if not isinstance(tabs, list):
            tabs = []
        self.metric_values["connection"].setText(state)
        self.metric_values["schema"].setText(schema)
        self.metric_values["tabs"].setText(str(len(tabs)))
        self.metric_values["rows"].setText(
            f"{max(0, int(snapshot.get('rows_fetched', 0) or 0)):,}"
        )
        self.connection_values["target"].setText(
            str(snapshot.get("connection_target", "—") or "—")
        )
        self.connection_values["server"].setText(
            str(snapshot.get("server_version", "—") or "—")
        )
        self.connection_values["tls"].setText(
            str(snapshot.get("tls_mode", "—") or "—")
        )
        duration = max(0, int(snapshot.get("last_duration_ms", 0) or 0))
        query_status = "Running" if snapshot.get("query_running") else (
            f"{duration:,} ms" if duration else "Not run yet"
        )
        self.connection_values["last_query"].setText(query_status)

        selected_tab = str(snapshot.get("active_tab", "—") or "—")
        active_editor_state = str(snapshot.get("editor_state", "No editor") or "No editor")
        workspace_fields = {
            "active_tab": selected_tab,
            "editor_state": active_editor_state,
            "schema_objects": str(snapshot.get("schema_objects", "—") or "—"),
            "result_sets": str(snapshot.get("result_sets", 0) or 0),
            "history_items": str(snapshot.get("history_count", 0) or 0),
            "saved_items": str(snapshot.get("saved_count", 0) or 0),
        }
        for key, value in workspace_fields.items():
            self.workspace_values[key].setText(value)

        transaction_open = bool(snapshot.get("transaction_open"))
        transaction_action_enabled = (
            transaction_open
            and snapshot.get("connection_state") == "Connected"
            and not snapshot.get("query_running")
            and not snapshot.get("cell_edit_pending")
            and not snapshot.get("transaction_action_pending")
        )
        if not transaction_open:
            transaction_label = "No open transaction"
        elif transaction_action_enabled:
            transaction_label = "Open · Commit or Rollback available"
        elif snapshot.get("transaction_action_pending"):
            transaction_label = "Open · Commit/Rollback queued"
        else:
            transaction_label = "Open · waiting for active operation to finish"
        self.workspace_values["transaction"].setText(transaction_label)
        for key in ("commit", "rollback"):
            self.action_buttons[key].setEnabled(transaction_action_enabled)

        self.results_list.clear()
        results = snapshot.get("results", [])
        if not isinstance(results, list) or not results:
            item = QListWidgetItem("No query result sets yet.")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.results_list.addItem(item)
        else:
            for index, entry in enumerate(results):
                if not isinstance(entry, dict):
                    continue
                label = str(entry.get("label", f"Result {index + 1}"))
                rows = max(0, int(entry.get("row_count", 0) or 0))
                kind = str(entry.get("kind", "rows")).casefold()
                item = QListWidgetItem(f"{index + 1:02d}   {label} · {rows:,} row(s)")
                item.setData(Qt.ItemDataRole.UserRole, index)
                item.setToolTip(
                    "Select this cached result set in the Results grid; SQL is not rerun."
                    if kind != "error" else "Open this script error result."
                )
                self.results_list.addItem(item)

        self.open_tabs_list.clear()
        if not tabs:
            item = QListWidgetItem("No SQL tabs are open.")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.open_tabs_list.addItem(item)
        for index, entry in enumerate(tabs):
            if isinstance(entry, dict):
                label = str(entry.get("label", "untitled.sql"))
                if entry.get("modified") and not label.endswith("*"):
                    label += " *"
            else:
                label = str(entry)
            item = QListWidgetItem(f"{index + 1:02d}   {label}")
            item.setData(Qt.ItemDataRole.UserRole, index)
            item.setToolTip("Open this SQL query tab.")
            self.open_tabs_list.addItem(item)

        self.recent_history_list.clear()
        if not snapshot.get("history_enabled"):
            item = QListWidgetItem("Query history is off (opt-in).")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.recent_history_list.addItem(item)
        else:
            history = snapshot.get("recent_history", [])
            if not isinstance(history, list) or not history:
                item = QListWidgetItem("No saved query history yet.")
                item.setFlags(Qt.ItemFlag.NoItemFlags)
                self.recent_history_list.addItem(item)
            else:
                for entry in history[:8]:
                    if not isinstance(entry, dict):
                        continue
                    sql = str(entry.get("sql_text", "") or "")
                    preview = " ".join(sql.split())
                    if len(preview) > 96:
                        preview = preview[:93] + "…"
                    item = QListWidgetItem(
                        f"{entry.get('created_at', '')} · {entry.get('status', '')} · {preview}"
                    )
                    item.setData(Qt.ItemDataRole.UserRole, sql)
                    item.setToolTip(sql)
                    self.recent_history_list.addItem(item)

        self.saved_queries_list.clear()
        saved_queries = snapshot.get("saved_queries", [])
        if not isinstance(saved_queries, list) or not saved_queries:
            item = QListWidgetItem("Save a query snippet to see it here.")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.saved_queries_list.addItem(item)
        else:
            for entry in saved_queries[:12]:
                if not isinstance(entry, dict):
                    continue
                path = str(entry.get("path", "") or "")
                item = QListWidgetItem(str(entry.get("name", "Saved query")))
                item.setData(Qt.ItemDataRole.UserRole, path)
                item.setToolTip(path)
                self.saved_queries_list.addItem(item)

    def _activate_tab_item(self, item: QListWidgetItem) -> None:
        index = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(index, int):
            self.tab_requested.emit(index)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._metrics_freshness_timer.start()
        self.refresh_metrics_freshness()

    def hideEvent(self, event) -> None:
        self._metrics_freshness_timer.stop()
        super().hideEvent(event)


class DashboardPreferencesDialog(QDialog):
    """Dialog for choosing dashboard cards, card order, layout and visual density."""

    def __init__(self, preferences: object = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Customize dashboard")
        self.setObjectName("dashboardPreferencesDialog")
        self.setMinimumWidth(460)
        if isinstance(preferences, dict):
            self._initial = normalize_dashboard_preferences(
                preferences.get("order"),
                preferences.get("visible"),
                preferences.get("layout"),
                preferences.get("density"),
            )
        else:
            self._initial = normalize_dashboard_preferences()

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(11)
        title = QLabel("Make the dashboard yours")
        title.setObjectName("dialogTitle")
        description = QLabel(
            "Show the cards you need, drag them into your preferred order, and tune the layout."
        )
        description.setObjectName("mutedText")
        description.setWordWrap(True)
        root.addWidget(title)
        root.addWidget(description)

        self.card_list = QListWidget()
        self.card_list.setAccessibleName("Dashboard card order and visibility")
        self.card_list.setToolTip("Drag cards to change their order. Uncheck a card to hide it.")
        self.card_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.card_list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.card_list.setDragDropOverwriteMode(False)
        self.card_list.setMinimumHeight(190)
        root.addWidget(self.card_list)

        options = QGridLayout()
        options.setHorizontalSpacing(12)
        options.setVerticalSpacing(8)
        layout_label = QLabel("Card layout")
        layout_label.setObjectName("dashboardDetailLabel")
        self.layout_combo = QComboBox()
        self.layout_combo.addItem("Balanced · two columns", "two-column")
        self.layout_combo.addItem("Focused · one column", "single-column")
        self.layout_combo.setAccessibleName("Dashboard card layout")
        density_label = QLabel("Spacing")
        density_label.setObjectName("dashboardDetailLabel")
        self.density_combo = QComboBox()
        self.density_combo.addItem("Comfortable", "comfortable")
        self.density_combo.addItem("Compact", "compact")
        self.density_combo.setAccessibleName("Dashboard spacing density")
        options.addWidget(layout_label, 0, 0)
        options.addWidget(self.layout_combo, 0, 1)
        options.addWidget(density_label, 1, 0)
        options.addWidget(self.density_combo, 1, 1)
        root.addLayout(options)

        footer = QHBoxLayout()
        self.restore_button = QPushButton("Restore defaults")
        self.restore_button.clicked.connect(self._load_defaults)
        footer.addWidget(self.restore_button)
        footer.addStretch(1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        footer.addWidget(buttons)
        root.addLayout(footer)
        self._load_preferences(self._initial)

    def _load_preferences(self, preferences: dict) -> None:
        self.card_list.clear()
        visible = set(preferences["visible"])
        for key in preferences["order"]:
            item = QListWidgetItem(CARD_LABELS[key])
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setFlags(
                item.flags()
                | Qt.ItemFlag.ItemIsUserCheckable
                | Qt.ItemFlag.ItemIsDragEnabled
                | Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
            )
            item.setCheckState(
                Qt.CheckState.Checked if key in visible else Qt.CheckState.Unchecked
            )
            self.card_list.addItem(item)
        self.layout_combo.setCurrentIndex(
            max(0, self.layout_combo.findData(preferences["layout"]))
        )
        self.density_combo.setCurrentIndex(
            max(0, self.density_combo.findData(preferences["density"]))
        )

    def _load_defaults(self) -> None:
        self._load_preferences(normalize_dashboard_preferences())

    def preferences(self) -> dict:
        order: list[str] = []
        visible: list[str] = []
        for index in range(self.card_list.count()):
            item = self.card_list.item(index)
            key = str(item.data(Qt.ItemDataRole.UserRole))
            if key not in CARD_LABELS:
                continue
            order.append(key)
            if item.checkState() == Qt.CheckState.Checked:
                visible.append(key)
        return normalize_dashboard_preferences(
            order,
            visible,
            self.layout_combo.currentData(),
            self.density_combo.currentData(),
        )
