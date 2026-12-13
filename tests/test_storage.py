from pathlib import Path
from mysql_editor.storage import ConnectionProfile, LocalRepository, MasterPasswordStore, new_profile_id

def test_master_password_verifier_is_not_plaintext(tmp_path: Path):
    repo = LocalRepository(tmp_path / "settings.sqlite3")
    store = MasterPasswordStore(repo)
    store.create("long enough phrase", "long enough phrase")
    digest = repo.get_setting("master_password_hash")
    assert digest and digest != "long enough phrase"
    assert "$argon2id$" in digest
    assert store.verify("long enough phrase")
    assert not store.verify("wrong phrase")
    repo.close()

def test_master_password_validation_and_confirmation(tmp_path: Path):
    repo = LocalRepository(tmp_path / "settings.sqlite3")
    store = MasterPasswordStore(repo)
    try:
        store.create("short", "short")
    except ValueError:
        pass
    else:
        raise AssertionError("short password was accepted")
    try:
        store.create("a long enough password", "different confirmation")
    except ValueError:
        pass
    else:
        raise AssertionError("mismatched confirmation was accepted")
    repo.close()

def test_profiles_never_have_password_column(tmp_path: Path):
    repo = LocalRepository(tmp_path / "settings.sqlite3")
    profile = ConnectionProfile(
        id=new_profile_id(), name="Local", host="localhost", environment="Production"
    )
    repo.save_profile(profile)
    columns = [row[1] for row in repo._db.execute("PRAGMA table_info(profiles)")]
    assert "password" not in columns
    assert "environment" in columns
    assert repo.profiles()[0].environment == "Production"
    assert len(repo.profiles()) == 1
    repo.close()

def test_history_is_opt_in_and_cleared_when_disabled(tmp_path: Path):
    repo = LocalRepository(tmp_path / "settings.sqlite3")
    repo.add_history("Local", "SELECT 1", 1, "success")
    assert repo.history() == []
    repo.set_history_enabled(True)
    repo.add_history("Local", "SELECT 2", 2, "success")
    assert len(repo.history()) == 1
    repo.set_history_enabled(False)
    assert repo.history() == []
    repo.close()


def test_saved_profile_builds_complete_connection_config_without_changing_tls_policy():
    from mysql_editor.storage import connection_config_from_profile

    profile = ConnectionProfile(
        id="profile-123",
        name="Production read-only",
        host="db.example.invalid",
        port=3307,
        username="reporter",
        default_schema="analytics",
        tls_mode="Verify server identity",
        ca_file="D:/certs/private-ca.pem",
        read_timeout=90,
        write_timeout=45,
    )
    config = connection_config_from_profile(profile, "sample-secret")

    assert config == {
        "profile_name": "Production read-only",
        "profile_id": "profile-123",
        "host": "db.example.invalid",
        "port": 3307,
        "username": "reporter",
        "password": "sample-secret",
        "default_schema": "analytics",
        "tls_mode": "Verify server identity",
        "ca_file": "D:/certs/private-ca.pem",
        "read_timeout": 90,
        "write_timeout": 45,
        "save_profile": True,
    }
    assert not hasattr(profile, "password")


def test_last_profile_setting_is_persisted_without_database_password(tmp_path: Path):
    repo = LocalRepository(tmp_path / "settings.sqlite3")
    profile = ConnectionProfile(id="recent-profile", name="Recent connection", username="reporter")
    repo.save_profile(profile)
    repo.set_setting("last_profile_id", profile.id)
    repo.close()

    reopened = LocalRepository(tmp_path / "settings.sqlite3")
    assert reopened.get_setting("last_profile_id") == "recent-profile"
    assert "password" not in {row[1] for row in reopened._db.execute("PRAGMA table_info(profiles)")}
    reopened.close()



def test_duplicate_profile_names_are_unique_case_insensitively():
    from mysql_editor.storage import duplicate_profile_name

    assert duplicate_profile_name("Analytics", ["Production"]) == "Analytics copy"
    assert duplicate_profile_name("Analytics", ["Analytics copy"]) == "Analytics copy 2"
    assert duplicate_profile_name("Analytics", ["analytics COPY", "ANALYTICS copy 2"]) == "Analytics copy 3"
    assert duplicate_profile_name("   ", []) == "MySQL connection copy"

def test_credential_store_refuses_to_save_on_non_windows_without_fallback(monkeypatch):
    import platform

    import pytest

    from mysql_editor.storage import CredentialStore

    monkeypatch.setattr(platform, "system", lambda: "Linux")
    store = CredentialStore()
    with pytest.raises(RuntimeError, match="Windows Credential Manager"):
        store.save("profile-secret-test", "never-write-this-plaintext")


def test_credential_store_rejects_similarly_named_untrusted_backend(monkeypatch):
    import platform

    import keyring
    import pytest

    from mysql_editor.storage import CredentialStore

    class NotReallyWinVaultKeyring:
        def get_password(self, *_args):
            return "should-not-be-read"

    monkeypatch.setattr(platform, "system", lambda: "Windows")
    monkeypatch.setattr(keyring, "get_keyring", lambda: NotReallyWinVaultKeyring())
    with pytest.raises(RuntimeError, match="Credential Manager is unavailable"):
        CredentialStore().read("profile-id")


def test_credential_store_propagates_backend_failures_without_plaintext_fallback(monkeypatch):
    import pytest

    from mysql_editor.storage import CredentialStore

    delete_error_type = type("PasswordDeleteError", (Exception,), {})

    class BackendErrors:
        PasswordDeleteError = delete_error_type

    class FailingKeyring:
        errors = BackendErrors

        @staticmethod
        def set_password(*_args):
            raise RuntimeError("vault write failed")

        @staticmethod
        def get_password(*_args):
            raise RuntimeError("vault read failed")

        @staticmethod
        def delete_password(*_args):
            raise RuntimeError("vault delete failed")

    monkeypatch.setattr(CredentialStore, "_backend", staticmethod(lambda: FailingKeyring))
    store = CredentialStore()
    with pytest.raises(RuntimeError, match="vault write failed"):
        store.save("profile", "database-secret")
    with pytest.raises(RuntimeError, match="vault read failed"):
        store.read("profile")
    with pytest.raises(RuntimeError, match="vault delete failed"):
        store.delete("profile")


def test_credential_store_ignores_only_missing_credential_on_delete(monkeypatch):
    from mysql_editor.storage import CredentialStore

    delete_error_type = type("PasswordDeleteError", (Exception,), {})

    class BackendErrors:
        PasswordDeleteError = delete_error_type

    class MissingKeyring:
        errors = BackendErrors

        @staticmethod
        def delete_password(*_args):
            raise delete_error_type("credential not found")

    monkeypatch.setattr(CredentialStore, "_backend", staticmethod(lambda: MissingKeyring))
    CredentialStore().delete("already-removed-profile")



def test_legacy_profiles_migrate_to_unclassified_environment(tmp_path: Path):
    import sqlite3

    path = tmp_path / "legacy-settings.sqlite3"
    connection = sqlite3.connect(path)
    connection.execute("""
        CREATE TABLE profiles (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, host TEXT NOT NULL,
            port INTEGER NOT NULL, username TEXT NOT NULL,
            default_schema TEXT NOT NULL DEFAULT '',
            tls_mode TEXT NOT NULL DEFAULT 'Automatic TLS',
            ca_file TEXT NOT NULL DEFAULT '', read_timeout INTEGER NOT NULL DEFAULT 60,
            write_timeout INTEGER NOT NULL DEFAULT 30,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        )
    """)
    connection.execute(
        "INSERT INTO profiles VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        ("legacy-prod", "Legacy database", "db.example", 3306, "operator", "app", 
         "Automatic TLS", "", 60, 30, "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"),
    )
    connection.execute("PRAGMA user_version=1")
    connection.commit()
    connection.close()

    repo = LocalRepository(path)
    try:
        legacy = repo.profiles()[0]
        assert legacy.id == "legacy-prod"
        assert legacy.environment == "Unclassified"
        assert repo._db.execute("PRAGMA user_version").fetchone()[0] == 3
    finally:
        repo.close()


def test_profile_environment_normalization_fails_closed():
    from mysql_editor.storage import normalize_profile_environment

    assert normalize_profile_environment("PRODUCTION") == "Production"
    assert normalize_profile_environment("staging") == "Staging"
    assert normalize_profile_environment("unexpected") == "Unclassified"



def test_execution_audit_persists_allowlisted_metadata_only(tmp_path: Path):
    repo = LocalRepository(tmp_path / "settings.sqlite3")
    try:
        repo.add_audit_events(
            "Production finance",
            "Production",
            "ledger",
            [{
                "statement_index": 2,
                "statement_count": 3,
                "risk_level": "high",
                "status": "success",
                "duration_ms": 42,
                "rows_fetched": 0,
                "affected_rows": 7,
                "warning_count": 1,
                "sql_text": "ALTER USER admin IDENTIFIED BY 'do-not-store-this'",
                "result_rows": [["private customer data"]],
            }],
        )
        event = repo.audit_events()[0]
        assert len(repo.audit_events()) == 1
        assert event["profile_name"] == "Production finance"
        assert event["environment"] == "Production"
        assert event["schema_name"] == "ledger"
        assert event["statement_index"] == 2
        assert event["statement_count"] == 3
        assert event["risk_level"] == "high"
        assert event["outcome"] == "success"
        assert event["duration_ms"] == 42
        assert event["affected_rows"] == 7
        assert event["warning_count"] == 1
        assert "sql_text" not in event and "result_rows" not in event
        assert "do-not-store-this" not in repr(event)
        columns = {row[1] for row in repo._db.execute("PRAGMA table_info(execution_audit)")}
        assert "sql_text" not in columns and "password" not in columns
    finally:
        repo.close()


def test_execution_audit_rejects_unknown_labels_and_bounds_values(tmp_path: Path):
    repo = LocalRepository(tmp_path / "settings.sqlite3")
    try:
        repo.add_audit_events(
            "  ", "untrusted-environment", "x" * 300,
            [{
                "statement_index": True, "statement_count": 0,
                "risk_level": "critical", "status": "unknown-state",
                "duration_ms": -20, "rows_fetched": -3,
                "affected_rows": None, "warning_count": "invalid",
            }],
        )
        event = repo.audit_events()[0]
        assert event["profile_name"] == "Connection"
        assert event["environment"] == "Unclassified"
        assert len(event["schema_name"]) == 128
        assert event["statement_index"] == event["statement_count"] == 1
        assert event["risk_level"] == "unknown" and event["outcome"] == "failed"
        assert event["duration_ms"] == event["rows_fetched"] == event["warning_count"] == 0
        assert event["affected_rows"] is None
    finally:
        repo.close()


def test_execution_audit_retention_and_clear_are_bounded(tmp_path: Path):
    repo = LocalRepository(tmp_path / "settings.sqlite3")
    try:
        event = {
            "statement_index": 1, "statement_count": 1, "risk_level": "low",
            "status": "success", "duration_ms": 1, "rows_fetched": 0,
            "affected_rows": 0, "warning_count": 0,
        }
        for _ in range(20):
            repo.add_audit_events("Dev", "Development", "app", [event] * 100)
        repo.add_audit_events("Dev", "Development", "app", [event])
        rows = repo.audit_events(limit=2000)
        assert len(rows) == 2000
        assert rows[0]["id"] == 2001 and rows[-1]["id"] == 2
        repo.clear_audit_events()
        assert repo.audit_events() == []
    finally:
        repo.close()


def test_version_two_settings_database_migrates_execution_audit_table(tmp_path: Path):
    import sqlite3

    path = tmp_path / "settings.sqlite3"
    repo = LocalRepository(path)
    repo.close()
    connection = sqlite3.connect(path)
    connection.execute("DROP TABLE execution_audit")
    connection.execute("PRAGMA user_version=2")
    connection.commit()
    connection.close()

    migrated = LocalRepository(path)
    try:
        assert migrated._db.execute("PRAGMA user_version").fetchone()[0] == 3
        assert migrated.audit_events() == []
        columns = {row[1] for row in migrated._db.execute("PRAGMA table_info(execution_audit)")}
        assert "statement_index" in columns
    finally:
        migrated.close()



def test_execution_audit_keeps_latest_events_from_large_script_batch(tmp_path: Path):
    repo = LocalRepository(tmp_path / "settings.sqlite3")
    try:
        events = [
            {
                "statement_index": index,
                "statement_count": 2500,
                "risk_level": "low",
                "status": "success",
                "duration_ms": index,
                "rows_fetched": 0,
                "affected_rows": 0,
                "warning_count": 0,
            }
            for index in range(1, 2501)
        ]
        repo.add_audit_events("Dev", "Development", "app", events)
        rows = repo.audit_events(limit=2000)
        assert len(rows) == 2000
        assert rows[0]["statement_index"] == 2500
        assert rows[-1]["statement_index"] == 501
    finally:
        repo.close()
