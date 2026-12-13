"""Read-only schema comparison and conservative migration-draft generation."""
from __future__ import annotations

import difflib
import re
from collections.abc import Mapping
from typing import Any

from mysql_editor.core import safe_identifier


MAX_SCHEMA_COMPARE_OBJECTS = 500
MAX_SCHEMA_COMPARE_DDL_BYTES = 8 * 1024 * 1024


_CREATE_TABLE_HEADER = re.compile(
    r"\A(\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?)"
    r"((?:`(?:``|[^`])+`\s*\.\s*)?`(?:``|[^`])+`)",
    re.IGNORECASE,
)


def validate_schema_pair(source_schema: object, target_schema: object) -> tuple[str, str]:
    """Validate two distinct MySQL schema identifiers without changing session state."""
    source = str(source_schema or "").strip()
    target = str(target_schema or "").strip()
    if not source or not target:
        raise ValueError("Choose both a source schema and a destination schema.")
    if len(source) > 64 or len(target) > 64:
        raise ValueError("MySQL schema names cannot exceed 64 characters.")
    if source.casefold() == target.casefold():
        raise ValueError("Source and destination schemas must be different.")
    return source, target


def normalize_create_definition(definition: object) -> str:
    """Normalize harmless formatting and table AUTO_INCREMENT state for comparison."""
    value = str(definition or "").replace("\r\n", "\n").replace("\r", "\n")
    value = re.sub(
        r"(?i)(\)\s*ENGINE\s*=\s*[A-Z0-9_]+\s+AUTO_INCREMENT\s*=\s*)\d+",
        r"\1<value>",
        value,
    )
    return "\n".join(line.rstrip() for line in value.splitlines()).strip().rstrip(";").strip()


def rewrite_create_table_target(
    definition: object,
    target_schema: str,
    table_name: str,
) -> str:
    """Retarget a server-returned CREATE TABLE header using quoted identifiers."""
    source = str(definition or "")
    match = _CREATE_TABLE_HEADER.match(source)
    if match is None:
        raise ValueError("MySQL did not return a recognizable CREATE TABLE definition.")
    prefix = match.group(1)
    replacement = prefix + (
        f"{safe_identifier(target_schema)}.{safe_identifier(table_name)}"
    )
    rewritten = replacement + source[match.end():]
    return rewritten.rstrip().rstrip(";") + ";"


def compare_schema_object_maps(
    source_schema: str,
    target_schema: str,
    source_objects: Mapping[str, Mapping[str, Any]],
    target_objects: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Compare two already-fetched object maps and produce a safe, review-only draft."""
    source_schema, target_schema = validate_schema_pair(source_schema, target_schema)
    if len(source_objects) > MAX_SCHEMA_COMPARE_OBJECTS or len(target_objects) > MAX_SCHEMA_COMPARE_OBJECTS:
        raise ValueError(
            f"Schema comparison is limited to {MAX_SCHEMA_COMPARE_OBJECTS} objects per schema."
        )

    names = sorted(set(source_objects) | set(target_objects), key=str.casefold)
    changes: list[dict[str, Any]] = []
    migration_statements: list[str] = []
    migration_notes: list[str] = []

    for name in names:
        source = source_objects.get(name)
        target = target_objects.get(name)
        source_type = str((source or {}).get("type") or "").upper()
        target_type = str((target or {}).get("type") or "").upper()
        source_definition = str((source or {}).get("definition") or "")
        target_definition = str((target or {}).get("definition") or "")
        migration_sql = ""

        if source is not None and target is None:
            status = "source_only"
            detail = f"Object exists in {source_schema} but not in {target_schema}."
            if source_type == "BASE TABLE":
                try:
                    migration_sql = rewrite_create_table_target(
                        source_definition, target_schema, name
                    )
                    migration_statements.append(migration_sql)
                except ValueError as exc:
                    migration_notes.append(f"{name}: {exc}")
            elif source_type == "VIEW":
                migration_notes.append(
                    f"{name}: view DDL was not generated. Review its DEFINER, SQL SECURITY, "
                    "and referenced objects before creating it manually."
                )
            else:
                migration_notes.append(
                    f"{name}: unsupported source object type {source_type or '(unknown)'}."
                )
        elif source is None and target is not None:
            status = "target_only"
            detail = f"Object exists only in {target_schema}; it will be preserved."
        elif source_type != target_type:
            status = "type_changed"
            detail = (
                f"Object type differs: source is {source_type or 'unknown'}, "
                f"destination is {target_type or 'unknown'}. No automatic DDL generated."
            )
        elif normalize_create_definition(source_definition) == normalize_create_definition(target_definition):
            status = "same"
            detail = "Definitions match after normalizing the AUTO_INCREMENT counter."
        else:
            status = "changed"
            detail = "Definitions differ. Review the complete DDL diff; no ALTER or DROP is generated."

        diff_text = ""
        if status in {"changed", "type_changed"}:
            diff_text = "\n".join(difflib.unified_diff(
                source_definition.splitlines(),
                target_definition.splitlines(),
                fromfile=f"{source_schema}.{name}",
                tofile=f"{target_schema}.{name}",
                lineterm="",
            ))

        changes.append({
            "name": name,
            "source_type": source_type,
            "target_type": target_type,
            "status": status,
            "detail": detail,
            "diff": diff_text,
            "migration_sql": migration_sql,
        })

    script = ""
    if migration_statements:
        script = (
            f"-- MySQL Editor schema migration draft\n"
            f"-- Source schema: {safe_identifier(source_schema)}\n"
            f"-- Destination schema: {safe_identifier(target_schema)}\n"
            "-- Review this script and object dependencies before execution.\n"
            "-- Only source-only BASE TABLE objects are generated.\n"
            "-- No DROP, ALTER, VIEW, data-copy, or automatic execution is included.\n\n"
            + "\n\n".join(migration_statements)
            + "\n"
        )
        if len(script.encode("utf-8")) > MAX_SCHEMA_COMPARE_DDL_BYTES:
            raise ValueError("The generated migration draft exceeds the 8 MiB safety limit.")

    counts = {
        key: sum(item["status"] == key for item in changes)
        for key in ("source_only", "target_only", "changed", "type_changed", "same")
    }
    return {
        "ok": True,
        "source_schema": source_schema,
        "target_schema": target_schema,
        "objects": changes,
        "counts": counts,
        "migration_sql": script,
        "migration_notes": migration_notes,
        "generated_table_count": len(migration_statements),
        "source_object_count": len(source_objects),
        "target_object_count": len(target_objects),
    }
