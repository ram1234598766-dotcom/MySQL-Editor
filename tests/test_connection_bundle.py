"""Security and compatibility tests for portable connection-profile bundles."""

from __future__ import annotations

import json

import pytest

from mysql_editor.connection_bundle import (
    MAX_BUNDLE_BYTES,
    ProfileBundleError,
    export_connection_profile_bundle,
    parse_connection_profile_bundle,
    read_connection_profile_bundle,
    write_connection_profile_bundle,
)
from mysql_editor.storage import ConnectionProfile


def sample_profile(**overrides):
    values = {
        "id": "local-secret-profile-id",
        "name": "Production reporting",
        "host": "mysql.example.internal",
        "port": 3307,
        "username": "report_reader",
        "default_schema": "analytics",
        "tls_mode": "Verify server identity",
        "ca_file": "D:/private/company-ca.pem",
        "read_timeout": 60,
        "write_timeout": 30,
        "environment": "Production",
    }
    values.update(overrides)
    return ConnectionProfile(**values)


def test_export_bundle_excludes_credentials_local_ids_and_machine_ca_paths():
    serialized = export_connection_profile_bundle([sample_profile()])

    assert "mysql.example.internal" in serialized
    assert "report_reader" in serialized
    assert "Production" in serialized
    assert "local-secret-profile-id" not in serialized
    assert "company-ca.pem" not in serialized
    assert "ca_file" not in serialized
    assert "password" not in serialized.casefold()
    document = json.loads(serialized)
    assert document["format"] == "mysql-editor-connection-profiles"
    assert document["format_version"] == 1
    assert set(document["profiles"][0]) == {
        "name", "environment", "host", "port", "username",
        "default_schema", "tls_mode", "read_timeout", "write_timeout",
    }


def test_import_bundle_generates_fresh_local_ids_and_clears_ca_paths():
    exported = export_connection_profile_bundle([sample_profile()])
    imported = parse_connection_profile_bundle(exported)

    assert len(imported) == 1
    profile = imported[0]
    assert profile.id != "local-secret-profile-id"
    assert profile.id
    assert profile.ca_file == ""
    assert profile.environment == "Production"
    assert profile.tls_mode == "Verify server identity"


def test_import_renames_colliding_names_without_overwriting_existing_profiles():
    exported = export_connection_profile_bundle([
        sample_profile(name="Analytics"),
        sample_profile(name="Analytics"),
    ])
    imported = parse_connection_profile_bundle(
        exported,
        existing_names=["analytics"],
    )

    assert [profile.name for profile in imported] == [
        "Analytics copy",
        "Analytics copy 2",
    ]
    assert imported[0].id != imported[1].id


@pytest.mark.parametrize(
    "updates, message",
    [
        ({"environment": "unknown"}, "Unknown connection environment"),
        ({"environment": "Production", "tls_mode": "Automatic TLS"}, "Production profiles must use"),
        ({"tls_mode": "unknown"}, "Unknown TLS policy"),
        ({"port": True}, "port.*integer"),
        ({"port": 65536}, "port.*integer"),
        ({"read_timeout": 4}, "read_timeout.*integer"),
        ({"write_timeout": 3601}, "write_timeout.*integer"),
        ({"host": "mysql.example.internal\nmalicious"}, "control characters"),
        ({"username": ""}, "cannot be blank"),
    ],
)
def test_import_rejects_invalid_or_unsafe_profile_values(updates, message):
    profile = sample_profile(**updates)
    exported = export_connection_profile_bundle([sample_profile()])
    document = json.loads(exported)
    document["profiles"][0].update({
        key: getattr(profile, key)
        for key in updates
    })
    with pytest.raises(ProfileBundleError, match=message):
        parse_connection_profile_bundle(json.dumps(document))


def test_import_rejects_secret_and_machine_specific_fields():
    exported = json.loads(export_connection_profile_bundle([sample_profile()]))
    exported["profiles"][0]["password"] = "must-never-import"
    with pytest.raises(ProfileBundleError, match="Passwords"):
        parse_connection_profile_bundle(json.dumps(exported))

    exported = json.loads(export_connection_profile_bundle([sample_profile()]))
    exported["profiles"][0]["credential_id"] = "vault-entry"
    with pytest.raises(ProfileBundleError, match="Credential Manager"):
        parse_connection_profile_bundle(json.dumps(exported))


def test_import_rejects_duplicate_json_keys_and_unknown_bundle_fields():
    exported = export_connection_profile_bundle([sample_profile()])
    duplicate_key_payload = exported.replace(
        '"format_version": 1,',
        '"format_version": 1,\\n  "format_version": 1,',
        1,
    )
    with pytest.raises(ProfileBundleError, match="duplicate JSON key"):
        parse_connection_profile_bundle(duplicate_key_payload)

    document = json.loads(exported)
    document["unexpected"] = "not-supported"
    with pytest.raises(ProfileBundleError, match="header"):
        parse_connection_profile_bundle(json.dumps(document))


def test_import_rejects_unsupported_version_empty_and_oversized_bundles():
    exported = json.loads(export_connection_profile_bundle([sample_profile()]))
    exported["format_version"] = 2
    with pytest.raises(ProfileBundleError, match="Unsupported"):
        parse_connection_profile_bundle(json.dumps(exported))
    exported["format_version"] = 1
    exported["profiles"] = []
    with pytest.raises(ProfileBundleError, match="does not contain"):
        parse_connection_profile_bundle(json.dumps(exported))
    with pytest.raises(ProfileBundleError, match="1 MiB"):
        parse_connection_profile_bundle(b"x" * (MAX_BUNDLE_BYTES + 1))


def test_file_round_trip_and_atomic_write_preserves_existing_destination(tmp_path, monkeypatch):
    destination = tmp_path / "profiles.mysql-editor-profiles.json"
    profile = sample_profile()
    write_connection_profile_bundle(destination, [profile])
    imported = read_connection_profile_bundle(destination)

    assert len(imported) == 1
    assert imported[0].host == profile.host
    assert imported[0].ca_file == ""

    previous_content = destination.read_bytes()

    def fail_replace(*_args):
        raise OSError("simulated replace failure")

    monkeypatch.setattr("mysql_editor.connection_bundle.os.replace", fail_replace)
    with pytest.raises(OSError, match="simulated replace failure"):
        write_connection_profile_bundle(destination, [sample_profile(name="Different")])
    assert destination.read_bytes() == previous_content
    assert list(tmp_path.glob("*.tmp")) == []


def test_repository_saves_profile_batch_atomically(tmp_path):
    import sqlite3

    from mysql_editor.storage import LocalRepository

    repository = LocalRepository(tmp_path / "profiles.sqlite3")
    good = sample_profile(id="batch-good", name="Good")
    conflicting = sample_profile(id="batch-good", name="Conflicting")
    try:
        with pytest.raises(sqlite3.IntegrityError):
            repository.save_profiles([good, conflicting])
        assert repository.profiles() == []
        repository.save_profiles([good])
        assert [profile.id for profile in repository.profiles()] == ["batch-good"]
    finally:
        repository.close()
