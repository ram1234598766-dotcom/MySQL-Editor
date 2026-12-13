"""Portable, credential-free MySQL connection profile bundles."""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mysql_editor.storage import (
    PROFILE_ENVIRONMENTS,
    ConnectionProfile,
    duplicate_profile_name,
    new_profile_id,
    normalize_profile_environment,
)

BUNDLE_FORMAT = "mysql-editor-connection-profiles"
BUNDLE_VERSION = 1
MAX_BUNDLE_BYTES = 1_048_576
MAX_BUNDLE_PROFILES = 100
TLS_MODES = ("Automatic TLS", "Verify server identity", "Disabled")
_PROFILE_FIELDS = {
    "name",
    "environment",
    "host",
    "port",
    "username",
    "default_schema",
    "tls_mode",
    "read_timeout",
    "write_timeout",
}


class ProfileBundleError(ValueError):
    """A connection-profile bundle is invalid or violates import policy."""


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ProfileBundleError(f"The bundle contains a duplicate JSON key: {key}.")
        result[key] = value
    return result


def _text_field(
    profile: dict[str, Any],
    key: str,
    *,
    maximum: int,
    required: bool = True,
) -> str:
    value = profile.get(key)
    if not isinstance(value, str):
        raise ProfileBundleError(f"Profile field '{key}' must be text.")
    value = value.strip()
    if required and not value:
        raise ProfileBundleError(f"Profile field '{key}' cannot be blank.")
    if len(value) > maximum:
        raise ProfileBundleError(f"Profile field '{key}' exceeds {maximum} characters.")
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise ProfileBundleError(f"Profile field '{key}' contains control characters.")
    return value


def _integer_field(
    profile: dict[str, Any],
    key: str,
    *,
    minimum: int,
    maximum: int,
) -> int:
    value = profile.get(key)
    if type(value) is not int or not minimum <= value <= maximum:
        raise ProfileBundleError(
            f"Profile field '{key}' must be an integer between {minimum} and {maximum}."
        )
    return value


def _validated_profile_fields(profile: object) -> dict[str, Any]:
    if not isinstance(profile, dict):
        raise ProfileBundleError("Each connection profile must be a JSON object.")
    supplied = set(profile)
    if supplied != _PROFILE_FIELDS:
        secret_fields = supplied.intersection({
            "password", "passwd", "secret", "token", "credential",
            "credential_id", "master_password", "ca_file", "id",
        })
        if secret_fields:
            raise ProfileBundleError(
                "The bundle contains credential or machine-specific fields. "
                "Passwords, Credential Manager identifiers, profile IDs and CA paths "
                "must never be imported."
            )
        missing = sorted(_PROFILE_FIELDS - supplied)
        unknown = sorted(supplied - _PROFILE_FIELDS)
        details = []
        if missing:
            details.append("missing: " + ", ".join(missing))
        if unknown:
            details.append("unsupported: " + ", ".join(unknown))
        raise ProfileBundleError("Invalid profile fields (" + "; ".join(details) + ").")

    name = _text_field(profile, "name", maximum=100)
    host = _text_field(profile, "host", maximum=253)
    if any(character.isspace() for character in host):
        raise ProfileBundleError("Profile host cannot contain whitespace.")
    username = _text_field(profile, "username", maximum=128)
    default_schema = _text_field(
        profile, "default_schema", maximum=64, required=False
    )
    environment_value = _text_field(profile, "environment", maximum=32)
    environment = next(
        (
            allowed
            for allowed in PROFILE_ENVIRONMENTS
            if environment_value.casefold() == allowed.casefold()
        ),
        None,
    )
    if environment is None:
        raise ProfileBundleError(
            "Unknown connection environment. Use Unclassified, Development, Staging, or Production."
        )
    tls_mode = _text_field(profile, "tls_mode", maximum=64)
    if tls_mode not in TLS_MODES:
        raise ProfileBundleError(
            "Unknown TLS policy. Choose Automatic TLS, Verify server identity, or Disabled."
        )
    if environment == "Production" and tls_mode != "Verify server identity":
        raise ProfileBundleError(
            "Production profiles must use Verify server identity TLS."
        )

    return {
        "name": name,
        "environment": environment,
        "host": host,
        "port": _integer_field(profile, "port", minimum=1, maximum=65535),
        "username": username,
        "default_schema": default_schema,
        "tls_mode": tls_mode,
        "read_timeout": _integer_field(
            profile, "read_timeout", minimum=5, maximum=3600
        ),
        "write_timeout": _integer_field(
            profile, "write_timeout", minimum=5, maximum=3600
        ),
    }


def export_connection_profile_bundle(profiles: Iterable[ConnectionProfile]) -> str:
    """Serialize non-secret, portable profile settings; never include local IDs or CA paths."""
    profile_list = list(profiles)
    if not profile_list:
        raise ProfileBundleError("There are no saved connection profiles to export.")
    if len(profile_list) > MAX_BUNDLE_PROFILES:
        raise ProfileBundleError(
            f"A bundle can contain at most {MAX_BUNDLE_PROFILES} connection profiles."
        )
    entries = []
    for item in profile_list:
        if not isinstance(item, ConnectionProfile):
            raise ProfileBundleError("Only saved connection profiles can be exported.")
        entry = {
            "name": item.name,
            "environment": normalize_profile_environment(item.environment),
            "host": item.host,
            "port": item.port,
            "username": item.username,
            "default_schema": item.default_schema,
            "tls_mode": item.tls_mode,
            "read_timeout": item.read_timeout,
            "write_timeout": item.write_timeout,
        }
        entries.append(_validated_profile_fields(entry))
    payload = {
        "format": BUNDLE_FORMAT,
        "format_version": BUNDLE_VERSION,
        "exported_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "profiles": entries,
    }
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if len(serialized.encode("utf-8")) > MAX_BUNDLE_BYTES:
        raise ProfileBundleError("The exported connection bundle exceeds the 1 MiB size limit.")
    return serialized


def parse_connection_profile_bundle(
    payload: str | bytes,
    *,
    existing_names: Iterable[str] = (),
) -> list[ConnectionProfile]:
    """Validate a bundle and create fresh local identities without imported credentials."""
    if isinstance(payload, bytes):
        raw = payload
    elif isinstance(payload, str):
        raw = payload.encode("utf-8")
    else:
        raise ProfileBundleError("The connection bundle must be UTF-8 JSON.")
    if len(raw) > MAX_BUNDLE_BYTES:
        raise ProfileBundleError("The connection bundle exceeds the 1 MiB size limit.")
    try:
        text = raw.decode("utf-8-sig")
        document = json.loads(text, object_pairs_hook=_reject_duplicate_keys)
    except UnicodeDecodeError as exc:
        raise ProfileBundleError("The connection bundle is not valid UTF-8.") from exc
    except json.JSONDecodeError as exc:
        raise ProfileBundleError(
            f"The connection bundle is not valid JSON (line {exc.lineno}, column {exc.colno})."
        ) from exc

    if not isinstance(document, dict):
        raise ProfileBundleError("The connection bundle root must be a JSON object.")
    expected_keys = {"format", "format_version", "exported_at", "profiles"}
    if set(document) != expected_keys:
        raise ProfileBundleError("The connection bundle header has missing or unsupported fields.")
    if document.get("format") != BUNDLE_FORMAT:
        raise ProfileBundleError("This file is not a MySQL Editor connection-profile bundle.")
    if type(document.get("format_version")) is not int:
        raise ProfileBundleError("The connection bundle version is invalid.")
    if document["format_version"] != BUNDLE_VERSION:
        raise ProfileBundleError(
            f"Unsupported connection bundle version: {document['format_version']}."
        )
    if not isinstance(document.get("exported_at"), str) or not document["exported_at"].strip():
        raise ProfileBundleError("The connection bundle export timestamp is missing.")
    profiles = document.get("profiles")
    if not isinstance(profiles, list) or not profiles:
        raise ProfileBundleError("The connection bundle does not contain any profiles.")
    if len(profiles) > MAX_BUNDLE_PROFILES:
        raise ProfileBundleError(
            f"A bundle can contain at most {MAX_BUNDLE_PROFILES} connection profiles."
        )

    occupied_names = [str(name) for name in existing_names]
    imported: list[ConnectionProfile] = []
    for entry in profiles:
        values = _validated_profile_fields(entry)
        name = values["name"]
        if any(name.casefold() == existing.casefold() for existing in occupied_names):
            name = duplicate_profile_name(name, occupied_names)
        occupied_names.append(name)
        imported.append(
            ConnectionProfile(
                id=new_profile_id(),
                name=name,
                host=values["host"],
                port=values["port"],
                username=values["username"],
                default_schema=values["default_schema"],
                tls_mode=values["tls_mode"],
                ca_file="",
                read_timeout=values["read_timeout"],
                write_timeout=values["write_timeout"],
                environment=values["environment"],
            )
        )
    return imported


def read_connection_profile_bundle(
    path: str | Path,
    *,
    existing_names: Iterable[str] = (),
) -> list[ConnectionProfile]:
    """Read a bounded bundle file and validate it before any local profile is written."""
    source = Path(path)
    with source.open("rb") as stream:
        raw = stream.read(MAX_BUNDLE_BYTES + 1)
    if len(raw) > MAX_BUNDLE_BYTES:
        raise ProfileBundleError("The connection bundle exceeds the 1 MiB size limit.")
    return parse_connection_profile_bundle(raw, existing_names=existing_names)


def write_connection_profile_bundle(
    path: str | Path,
    profiles: Iterable[ConnectionProfile],
) -> None:
    """Write a complete bundle through a sibling temporary file and atomic replacement."""
    destination = Path(path)
    serialized = export_connection_profile_bundle(profiles)
    payload = serialized.encode("utf-8")
    temporary_path: Path | None = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{destination.name}.",
            suffix=".tmp",
            dir=str(destination.parent),
        )
        temporary_path = Path(temporary_name)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, destination)
        temporary_path = None
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass
