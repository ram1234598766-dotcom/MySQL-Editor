"""Connect dialog and first-run master-password setup."""
from __future__ import annotations
import uuid
from pathlib import Path
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)
from mysql_editor.connection_bundle import (
    ProfileBundleError,
    read_connection_profile_bundle,
    write_connection_profile_bundle,
)
from mysql_editor.core import redact_secrets
from mysql_editor.storage import (
    ConnectionProfile, CredentialStore, LocalRepository, MasterPasswordStore,
    duplicate_profile_name, new_profile_id,
)
from mysql_editor.ui.tutorial import ProductTourDialog

class ConnectionDialog(QDialog):
    connected = Signal(dict, dict, dict)
    TLS_OPTIONS = ["Automatic TLS", "Verify server identity", "Disabled"]
    ENVIRONMENT_OPTIONS = ["Unclassified", "Development", "Staging", "Production"]

    def __init__(
        self, worker, repository: LocalRepository, credentials: CredentialStore, parent=None,
        *, master_unlocked: bool = False, preferred_profile_id: str | None = None,
        before_connect=None,
    ):
        super().__init__(parent)
        self.master_unlocked = master_unlocked
        self.preferred_profile_id = preferred_profile_id
        self.before_connect = before_connect
        self.worker = worker
        self.repository = repository
        self.credentials = credentials
        self.master = MasterPasswordStore(repository)
        self._pending: dict[str, str] = {}
        self._pending_config: dict[str, dict] = {}
        self._profile_id: str | None = None
        self.setWindowTitle("Connect to MySQL — MySQL Editor")
        self.setModal(True)
        self.setMinimumWidth(540)
        self.setMaximumWidth(660)
        self.setMinimumHeight(665)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self._build_ui()
        self.worker.completed.connect(self._on_worker_completed)
        self._load_profiles()
        self._update_master_mode()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)
        brand = QHBoxLayout()
        logo = QLabel()
        logo.setFixedSize(48, 48)
        self._set_logo(logo)
        brand.addWidget(logo)
        text = QVBoxLayout()
        title = QLabel("Connect to MySQL")
        title.setObjectName("dialogTitle")
        subtitle = QLabel("A direct connection from this PC to your database.")
        subtitle.setObjectName("mutedText")
        text.addWidget(title)
        text.addWidget(subtitle)
        brand.addLayout(text, 1)
        root.addLayout(brand)
        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.HLine)
        divider.setObjectName("separator")
        root.addWidget(divider)

        self.profile = QComboBox()
        self.profile.setAccessibleName("Saved MySQL connection profile")
        self.profile.setAccessibleDescription(
            "Select an existing connection or choose New connection to enter server details."
        )
        self.profile.addItem("+ New connection", "")
        self.profile.currentIndexChanged.connect(self._profile_selected)
        profile_row = QHBoxLayout()
        profile_row.addWidget(QLabel("Saved profile"))
        profile_row.addWidget(self.profile, 1)
        self.duplicate_profile_button = QPushButton("Duplicate")
        self.duplicate_profile_button.setAccessibleName("Duplicate saved connection profile")
        self.duplicate_profile_button.setToolTip("Copy the selected profile into a new unsaved connection.")
        self.duplicate_profile_button.clicked.connect(self._duplicate_profile)
        self.delete_profile_button = QPushButton("Delete")
        self.delete_profile_button.setAccessibleName("Delete saved connection profile")
        self.delete_profile_button.setToolTip("Delete the selected profile and its stored database password.")
        self.delete_profile_button.clicked.connect(self._delete_profile)
        profile_row.addWidget(self.duplicate_profile_button)
        profile_row.addWidget(self.delete_profile_button)
        root.addLayout(profile_row)

        bundle_row = QHBoxLayout()
        bundle_hint = QLabel("Share connection settings without sharing passwords.")
        bundle_hint.setObjectName("mutedText")
        bundle_hint.setWordWrap(True)
        bundle_row.addWidget(bundle_hint, 1)
        self.import_profiles_button = QPushButton("Import…")
        self.import_profiles_button.setAccessibleName("Import MySQL connection profiles")
        self.import_profiles_button.setToolTip(
            "Import a validated profile bundle. Passwords and local certificate paths are not imported."
        )
        self.import_profiles_button.clicked.connect(self._import_profiles)
        self.export_profiles_button = QPushButton("Export…")
        self.export_profiles_button.setAccessibleName("Export MySQL connection profiles")
        self.export_profiles_button.setToolTip(
            "Export profile settings only. Passwords, Credential Manager identifiers and local CA paths are excluded."
        )
        self.export_profiles_button.clicked.connect(self._export_profiles)
        bundle_row.addWidget(self.import_profiles_button)
        bundle_row.addWidget(self.export_profiles_button)
        root.addLayout(bundle_row)

        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(9)
        self.profile_name = QLineEdit("Local MySQL")
        self.profile_name.setAccessibleName("Connection profile name")
        self.environment = QComboBox()
        self.environment.addItems(self.ENVIRONMENT_OPTIONS)
        self.environment.setCurrentText("Development")
        self.environment.setAccessibleName("Connection environment")
        self.environment.setAccessibleDescription(
            "Classifies this saved profile as Unclassified, Development, Staging, or Production. "
            "Production profiles require explicit confirmation before potentially mutating SQL."
        )
        self.environment.setToolTip(
            "Local safety label. It is not a MySQL permission or server-side access control."
        )
        self.host = QLineEdit("127.0.0.1")
        self.host.setAccessibleName("MySQL server hostname or IP address")
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(3306)
        self.port.setAccessibleName("MySQL server port")
        self.username = QLineEdit("root")
        self.username.setAccessibleName("MySQL database username")
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("Database account password")
        self.password.setAccessibleName("MySQL database account password")
        self.password.setAccessibleDescription(
            "Password for the database account. It is not the local master password."
        )
        self.schema = QLineEdit()
        self.schema.setPlaceholderText("Optional default database")
        self.schema.setAccessibleName("Default MySQL schema, optional")
        self.tls = QComboBox()
        self.tls.addItems(self.TLS_OPTIONS)
        self.tls.setAccessibleName("MySQL transport security policy")
        self.tls.setAccessibleDescription(
            "Automatic TLS, strict server-identity verification, or disabled TLS."
        )
        self.tls_hint = QLabel()
        self.tls_hint.setWordWrap(True)
        self.tls_hint.setObjectName("noticeText")
        self.tls_hint.setAccessibleName("TLS policy explanation")
        self.tls.currentTextChanged.connect(self._update_tls_hint)
        self.ca_file = QLineEdit()
        self.ca_file.setPlaceholderText("Optional CA file for strict verification")
        self.ca_file.setAccessibleName("CA certificate file path")
        self.ca_file.setAccessibleDescription(
            "Optional certificate authority file used by strict server verification."
        )
        ca_row = QHBoxLayout()
        ca_row.addWidget(self.ca_file, 1)
        self.browse_ca_button = QPushButton("Browse…")
        self.browse_ca_button.setAccessibleName("Browse for CA certificate file")
        self.browse_ca_button.setToolTip("Choose the CA certificate file used for TLS verification.")
        self.browse_ca_button.clicked.connect(self._browse_ca)
        ca_row.addWidget(self.browse_ca_button)
        self.read_timeout = QSpinBox()
        self.read_timeout.setRange(5, 3600)
        self.read_timeout.setValue(60)
        self.read_timeout.setAccessibleName("MySQL read timeout in seconds")
        self.write_timeout = QSpinBox()
        self.write_timeout.setRange(5, 3600)
        self.write_timeout.setValue(30)
        self.write_timeout.setAccessibleName("MySQL write timeout in seconds")
        form.addRow("Profile name", self.profile_name)
        form.addRow("Environment", self.environment)
        form.addRow("Host / IP address", self.host)
        form.addRow("Port", self.port)
        form.addRow("Username", self.username)
        form.addRow("Database password", self.password)
        form.addRow("Default schema", self.schema)
        form.addRow("TLS policy", self.tls)
        form.addRow("CA certificate", ca_row)
        timeout_row = QHBoxLayout()
        timeout_row.addWidget(QLabel("Read"))
        timeout_row.addWidget(self.read_timeout)
        timeout_row.addSpacing(8)
        timeout_row.addWidget(QLabel("Write"))
        timeout_row.addWidget(self.write_timeout)
        form.addRow("Timeout (seconds)", timeout_row)
        root.addLayout(form)
        root.addWidget(self.tls_hint)

        security = QFrame()
        security.setObjectName("securityCard")
        security_form = QFormLayout(security)
        security_form.setContentsMargins(14, 10, 14, 10)
        self.master_label = QLabel("Create local master password")
        self.master_password = QLineEdit()
        self.master_password.setEchoMode(QLineEdit.EchoMode.Password)
        self.master_password.setPlaceholderText("At least 10 characters")
        self.master_password.setAccessibleName("Create local master password")
        self.master_password.setAccessibleDescription(
            "Unlocks MySQL Editor on this PC; it is separate from the database password."
        )
        self.confirm_label = QLabel("Confirm master password")
        self.master_confirm = QLineEdit()
        self.master_confirm.setEchoMode(QLineEdit.EchoMode.Password)
        self.master_confirm.setPlaceholderText("Type it again to confirm")
        self.master_confirm.setAccessibleName("Confirm local master password")
        security_form.addRow(self.master_label, self.master_password)
        security_form.addRow(self.confirm_label, self.master_confirm)
        self.security_card = security
        root.addWidget(security)
        self.save_profile_check = QCheckBox(
            "Remember this connection and save its password in Windows Credential Manager"
        )
        self.save_profile_check.setChecked(True)
        self.save_profile_check.setAccessibleName("Remember this connection profile")
        self.save_profile_check.setAccessibleDescription(
            "Stores profile settings locally and saves the database password in Windows Credential Manager."
        )
        root.addWidget(self.save_profile_check)
        self.status = QLabel("The local master password unlocks this app on this PC. It is not your MySQL password.")
        self.status.setObjectName("mutedText")
        self.status.setWordWrap(True)
        self.status.setAccessibleName("Connection and master-password status")
        self.status.setAccessibleDescription(
            "Reports connection validation, master-password setup, and recovery instructions."
        )
        root.addWidget(self.status)
        buttons = QHBoxLayout()
        self.tour_button = QPushButton("Guided tour")
        self.tour_button.setAccessibleName("Open MySQL Editor guided tour")
        self.tour_button.clicked.connect(self._show_product_tour)
        self.test_button = QPushButton("Test connection")
        self.test_button.setAccessibleName("Test MySQL connection")
        self.test_button.clicked.connect(self._test_connection)
        self.save_profile_button = QPushButton("Save profile")
        self.save_profile_button.setAccessibleName("Save connection profile")
        self.save_profile_button.setToolTip("Save profile settings without connecting to the MySQL server.")
        self.save_profile_button.clicked.connect(self._save_profile)
        self.connect_button = QPushButton("Connect")
        self.connect_button.setObjectName("primaryButton")
        self.connect_button.setAccessibleName("Connect to the selected MySQL server")
        self.connect_button.setAccessibleDescription(
            "Connect using the selected profile, or the server settings entered in this form."
        )
        self.connect_button.clicked.connect(self._connect)
        self.exit_button = QPushButton("Exit")
        self.exit_button.setAccessibleName("Close connection dialog")
        self.exit_button.clicked.connect(self.reject)
        buttons.addWidget(self.tour_button)
        buttons.addWidget(self.test_button)
        buttons.addWidget(self.save_profile_button)
        buttons.addStretch(1)
        buttons.addWidget(self.exit_button)
        buttons.addWidget(self.connect_button)
        root.addLayout(buttons)
        self._update_tls_hint()
        self._configure_keyboard_focus_order()

    def _configure_keyboard_focus_order(self) -> None:
        """Keep keyboard traversal aligned with the form's visual workflow."""
        controls = (
            self.profile,
            self.duplicate_profile_button,
            self.delete_profile_button,
            self.profile_name,
            self.environment,
            self.host,
            self.port,
            self.username,
            self.password,
            self.schema,
            self.tls,
            self.ca_file,
            self.browse_ca_button,
            self.read_timeout,
            self.write_timeout,
            self.master_password,
            self.master_confirm,
            self.save_profile_check,
            self.tour_button,
            self.test_button,
            self.save_profile_button,
            self.exit_button,
            self.connect_button,
        )
        for first, second in zip(controls, controls[1:], strict=False):
            QWidget.setTabOrder(first, second)

    @staticmethod
    def _logo_candidates() -> list[Path]:
        import sys
        roots = [Path(__file__).resolve().parents[3], Path(getattr(sys, "_MEIPASS", "."))]
        return [
            root / "assets" / filename
            for root in roots
            for filename in ("mysql-editor-logo-transparent.png", "mysql-editor-logo.webp")
        ]

    def _set_logo(self, label: QLabel):
        for path in self._logo_candidates():
            if path.is_file():
                pixmap = QPixmap(str(path))
                if not pixmap.isNull():
                    label.setPixmap(pixmap.scaled(
                        44, 44, Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    ))
                    return

    def _load_profiles(self):
        preferred = self.preferred_profile_id or self.repository.get_setting("last_profile_id")
        self._reload_profiles(preferred)

    def _reload_profiles(self, selected_profile_id: str | None = None, *, apply_selection: bool = True):
        self.profile.blockSignals(True)
        self.profile.clear()
        self.profile.addItem("+ New connection", "")
        profiles = self.repository.profiles()
        for item in profiles:
            self.profile.addItem(
                f"[{item.environment.upper()}] {item.name} — {item.username}@{item.host}:{item.port}",
                item.id,
            )
        index = self.profile.findData(selected_profile_id) if selected_profile_id else 0
        if index < 0:
            index = 0
        self.profile.setCurrentIndex(index)
        self.profile.blockSignals(False)
        if apply_selection:
            self._profile_selected(index)

    def _reset_profile_fields(self):
        self._profile_id = None
        self.profile_name.setText("Local MySQL")
        self.environment.setCurrentText("Development")
        self.host.setText("127.0.0.1")
        self.port.setValue(3306)
        self.username.setText("root")
        self.password.clear()
        self.schema.clear()
        self.tls.setCurrentText("Automatic TLS")
        self.ca_file.clear()
        self.read_timeout.setValue(60)
        self.write_timeout.setValue(30)
        self.save_profile_check.setChecked(True)
        self._update_profile_action_buttons()

    def _update_profile_action_buttons(self):
        has_saved_profile = bool(self._profile_id)
        self.duplicate_profile_button.setEnabled(has_saved_profile)
        self.delete_profile_button.setEnabled(has_saved_profile)

    def _export_profiles(self):
        """Export saved profile metadata without credentials or workstation certificate paths."""
        profiles = self.repository.profiles()
        if not profiles:
            QMessageBox.information(
                self, "No saved profiles", "Save at least one connection profile before exporting."
            )
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export MySQL connection profiles",
            "mysql-editor-profiles.mysql-editor-profiles.json",
            "MySQL Editor profiles (*.mysql-editor-profiles.json);;JSON files (*.json)",
        )
        if not path:
            return
        destination = Path(path)
        if destination.suffix.casefold() != ".json":
            destination = destination.with_name(destination.name + ".mysql-editor-profiles.json")
        try:
            write_connection_profile_bundle(destination, profiles)
        except (OSError, ProfileBundleError, ValueError) as exc:
            QMessageBox.warning(
                self,
                "Profiles not exported",
                "The profile bundle could not be written. The selected destination was left intact.\n\n"
                + redact_secrets(str(exc)),
            )
            return
        self.status.setText(
            f"Exported {len(profiles)} connection profile(s). No passwords or local CA paths were included."
        )
        QMessageBox.information(
            self,
            "Profiles exported",
            f"Exported {len(profiles)} connection profile(s) to:\n{destination}\n\n"
            "Database passwords and Windows Credential Manager entries remain on this PC. "
            "Each recipient must enter their own password and configure any machine-specific CA path.",
        )

    def _import_profiles(self):
        """Validate and explicitly confirm a complete profile bundle before atomic import."""
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Import MySQL connection profiles",
            "",
            "MySQL Editor profiles (*.mysql-editor-profiles.json);;JSON files (*.json)",
        )
        if not path:
            return
        existing = self.repository.profiles()
        try:
            imported = read_connection_profile_bundle(
                path,
                existing_names=[profile.name for profile in existing],
            )
        except (OSError, ProfileBundleError, ValueError) as exc:
            QMessageBox.warning(
                self,
                "Profiles not imported",
                "The connection bundle was rejected. No local profiles were changed.\n\n"
                + redact_secrets(str(exc)),
            )
            return

        summary = "\n".join(
            f"• {profile.name} · {profile.environment} · {profile.host}:{profile.port} · {profile.tls_mode}"
            for profile in imported
        )
        answer = QMessageBox.question(
            self,
            "Confirm profile import",
            f"Import {len(imported)} connection profile(s)?\n\n{summary}\n\n"
            "No saved profiles will be overwritten. Imported profiles receive new local IDs and "
            "have no saved passwords. Certificate-authority file paths are not portable and must "
            "be configured on this PC. Production profiles must retain identity-verified TLS.\n\n"
            "Only import connection bundles from a trusted source.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            self.status.setText("Profile import cancelled. No local profiles were changed.")
            return
        try:
            self.repository.save_profiles(imported)
        except Exception as exc:
            QMessageBox.warning(
                self,
                "Profiles not imported",
                "The profile batch could not be saved. The local database transaction was rolled back.\n\n"
                + redact_secrets(str(exc)),
            )
            return
        self._reload_profiles(imported[0].id)
        self.status.setText(
            f"Imported {len(imported)} connection profile(s). Enter a database password before connecting."
        )
        QMessageBox.information(
            self,
            "Profiles imported",
            f"Imported {len(imported)} profile(s). No credentials were imported or saved.",
        )

    def _duplicate_profile(self):
        if not self._profile_id:
            return
        existing = [profile.name for profile in self.repository.profiles()]
        new_name = duplicate_profile_name(self.profile_name.text(), existing)
        self.profile.blockSignals(True)
        self.profile.setCurrentIndex(0)
        self.profile.blockSignals(False)
        self._profile_id = None
        self.profile_name.setText(new_name)
        self._update_profile_action_buttons()
        self.status.setText(
            "Profile copied into a new connection draft. Save profile to keep it, "
            "or Connect to test and use it."
        )

    def _delete_profile(self):
        profile_id = self._profile_id
        if not profile_id:
            return
        profile_name = self.profile_name.text().strip() or "this profile"
        answer = QMessageBox.question(
            self,
            "Delete saved profile",
            f"Delete '{profile_name}' and its saved database password from Windows Credential Manager? "
            "This cannot be undone. An existing connected session will not be disconnected.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.credentials.delete(profile_id)
        except Exception as exc:
            QMessageBox.warning(
                self, "Profile not deleted",
                "The saved password could not be removed securely, so the profile metadata was kept. "
                "No plaintext fallback was used.\n\n" + redact_secrets(str(exc)),
            )
            return
        try:
            self.repository.delete_profile(profile_id)
            if self.repository.get_setting("last_profile_id") == profile_id:
                self.repository.set_setting("last_profile_id", "")
        except Exception as exc:
            QMessageBox.warning(
                self, "Profile metadata not deleted",
                "The credential entry was removed, but the local profile metadata could not be deleted.\n\n"
                + redact_secrets(str(exc)),
            )
            return

        self._reload_profiles(None)
        self.status.setText(
            f"Deleted saved profile '{profile_name}' and its Credential Manager entry. "
            "Any active connection remains open."
        )

    def _save_profile(self):
        config = self._validate()
        if config is None:
            return
        if not self.repository.has_master_password:
            try:
                self.master.create(self.master_password.text(), self.master_confirm.text())
            except ValueError as exc:
                QMessageBox.warning(self, "Master password", str(exc))
                return

        profile_id = self._profile_id or new_profile_id()
        profile = ConnectionProfile(
            id=profile_id,
            name=config["profile_name"],
            environment=config["environment"],
            host=config["host"],
            port=config["port"],
            username=config["username"],
            default_schema=config["default_schema"],
            tls_mode=config["tls_mode"],
            ca_file=config["ca_file"],
            read_timeout=config["read_timeout"],
            write_timeout=config["write_timeout"],
        )
        try:
            self.repository.save_profile(profile)
        except Exception as exc:
            QMessageBox.warning(
                self, "Profile not saved",
                "Profile metadata could not be saved locally.\n\n" + redact_secrets(str(exc)),
            )
            return

        credential_error = ""
        if config["save_profile"]:
            try:
                self.credentials.save(profile_id, config["password"])
            except Exception as exc:
                credential_error = redact_secrets(str(exc))
        self._profile_id = profile_id
        self._reload_profiles(profile_id, apply_selection=False)
        if credential_error:
            message = (
                "Profile details were saved locally, but the database password was not saved in "
                "Windows Credential Manager. Enter it manually next time. No plaintext fallback was used.\n\n"
                + credential_error
            )
            self.status.setText("Profile saved · password not saved securely.")
            QMessageBox.warning(self, "Password not saved", message)
        elif config["save_profile"]:
            self.status.setText("Profile and database password saved securely in Windows Credential Manager.")
        else:
            self.status.setText(
                "Profile metadata saved locally. Password saving is unchecked; this action did not "
                "change any existing Credential Manager entry."
            )
        self._update_profile_action_buttons()

    def _update_master_mode(self):
        first = not self.repository.has_master_password
        self.security_card.setVisible(not self.master_unlocked)
        self.master_label.setText("Create local master password" if first else "Master password")
        self.master_password.setPlaceholderText("At least 10 characters" if first else "Unlock MySQL Editor")
        self.master_confirm.setVisible(first)
        self.confirm_label.setVisible(first)
        if self.master_unlocked:
            self.status.setText(
                "Master password verified for this session. Database passwords are saved only in "
                "Windows Credential Manager when you enable connection saving."
            )

    def _update_tls_hint(self, *_):
        hints = {
            "Automatic TLS": "Negotiates TLS when supported. No certificate is required, but server identity is not verified in this mode.",
            "Verify server identity": "Enables certificate and hostname verification. Supply a CA file only for a private certificate authority.",
            "Disabled": "Disables TLS explicitly. Use only on trusted local networks; traffic is not encrypted.",
        }
        self.tls_hint.setText(hints[self.tls.currentText()])

    def _browse_ca(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select certificate authority file", "",
            "Certificates (*.pem *.crt *.cer);;All files (*)",
        )
        if path:
            self.ca_file.setText(path)

    def _profile_selected(self, index: int):
        profile_id = self.profile.itemData(index)
        if not profile_id:
            self._reset_profile_fields()
            return
        saved = next((p for p in self.repository.profiles() if p.id == profile_id), None)
        if not saved:
            return
        self._profile_id = saved.id
        self._update_profile_action_buttons()
        self.profile_name.setText(saved.name)
        self.environment.setCurrentText(
            saved.environment if saved.environment in self.ENVIRONMENT_OPTIONS else "Unclassified"
        )
        self.host.setText(saved.host)
        self.port.setValue(saved.port)
        self.username.setText(saved.username)
        self.schema.setText(saved.default_schema)
        self.tls.setCurrentText(saved.tls_mode if saved.tls_mode in self.TLS_OPTIONS else "Automatic TLS")
        self.ca_file.setText(saved.ca_file)
        self.read_timeout.setValue(saved.read_timeout)
        self.write_timeout.setValue(saved.write_timeout)
        try:
            self.password.setText(self.credentials.read(saved.id) or "")
        except Exception:
            self.password.clear()

    def _config(self) -> dict:
        return {
            "profile_name": self.profile_name.text().strip() or "MySQL connection",
            "environment": self.environment.currentText(),
            "host": self.host.text().strip() or "127.0.0.1",
            "port": self.port.value(), "username": self.username.text().strip(),
            "password": self.password.text(), "default_schema": self.schema.text().strip(),
            "tls_mode": self.tls.currentText(), "ca_file": self.ca_file.text().strip(),
            "read_timeout": self.read_timeout.value(), "write_timeout": self.write_timeout.value(),
            "save_profile": self.save_profile_check.isChecked(),
        }

    def _validate(self) -> dict | None:
        config = self._config()
        if not config["username"]:
            QMessageBox.warning(self, "Username required", "Enter the MySQL account username.")
            return None
        if config["tls_mode"] == "Verify server identity" and config["ca_file"]:
            if not Path(config["ca_file"]).is_file():
                QMessageBox.warning(self, "Certificate file not found", "Select an existing CA certificate file.")
                return None
        if (
            config["environment"] == "Production"
            and config["tls_mode"] != "Verify server identity"
        ):
            QMessageBox.warning(
                self,
                "Production TLS policy",
                "Production profiles require Verify server identity TLS. Select a trusted "
                "CA certificate when the server uses a private certificate authority.",
            )
            return None
        if not self.master_unlocked:
            if not self.repository.has_master_password:
                try:
                    self.master.validate(self.master_password.text())
                    if self.master_password.text() != self.master_confirm.text():
                        raise ValueError("The master password and confirmation do not match.")
                except ValueError as exc:
                    QMessageBox.warning(self, "Master password", str(exc))
                    return None
            elif not self.master.verify(self.master_password.text()):
                QMessageBox.warning(self, "Master password", "The master password is incorrect.")
                return None
        return config

    def _queue(self, action: str, config: dict):
        task_id = uuid.uuid4().hex
        self._pending[task_id] = action
        self._pending_config[task_id] = config
        self._set_busy(True, "Testing connection…" if action == "test" else "Connecting…")
        self.worker.submit(action, {"config": config}, task_id)

    def _show_product_tour(self):
        ProductTourDialog(self, self.repository).exec()

    def _test_connection(self):
        config = self._validate()
        if config is not None:
            self._queue("test", config)

    def _connect(self):
        config = self._validate()
        if config is None:
            return
        profile_id = self._profile_id or new_profile_id()
        config["profile_id"] = profile_id
        if self.before_connect is not None and not self.before_connect(config):
            return
        if not self.repository.has_master_password:
            try:
                self.master.create(self.master_password.text(), self.master_confirm.text())
            except ValueError as exc:
                QMessageBox.warning(self, "Master password", str(exc))
                return
        self._queue("connect", config)

    def _set_busy(self, busy: bool, message: str):
        self.status.setText(message)
        self.connect_button.setEnabled(not busy)
        self.test_button.setEnabled(not busy)
        self.exit_button.setEnabled(not busy)
        self.tour_button.setEnabled(not busy)
        self.profile.setEnabled(not busy)

    def _on_worker_completed(self, task_id: str, action: str, result: dict):
        expected = self._pending.pop(task_id, None)
        config = self._pending_config.pop(task_id, None)
        if expected is None or config is None:
            return
        self._set_busy(False, "Ready.")
        if not result.get("ok"):
            self.status.setText(result.get("error", "Connection failed."))
            return
        if expected == "test":
            self.status.setText(f"Test succeeded — MySQL {result.get('server_version', 'server')} is reachable.")
            return
        profile_id = config.get("profile_id") or new_profile_id()
        profile = {
            "id": profile_id, "name": config["profile_name"],
            "environment": config["environment"], "host": config["host"],
            "port": config["port"], "username": config["username"],
            "default_schema": config["default_schema"], "tls_mode": config["tls_mode"],
            "ca_file": config["ca_file"], "read_timeout": config["read_timeout"],
            "write_timeout": config["write_timeout"],
        }
        self.connected.emit(profile, config, result)
        self.accept()
