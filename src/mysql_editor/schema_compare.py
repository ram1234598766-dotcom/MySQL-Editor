"""Read-only schema comparison and conservative migration-draft generation."""
from __future__ import annotations

import difflib
import re
from collections.abc import Mapping, Sequence
from typing import Any

from mysql_editor.core import safe_identifier


MAX_SCHEMA_COMPARE_OBJECTS = 500
MAX_SCHEMA_COMPARE_DDL_BYTES = 8 * 1024 * 1024
MAX_SCHEMA_COMPARE_COLUMNS = 20_000
MAX_SCHEMA_COMPARE_INDEX_COLUMNS = 20_000
MAX_SCHEMA_COMPARE_FOREIGN_KEYS = 5_000


_CREATE_TABLE_HEADER = re.compile(
    r"\A(\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?)"
    r"((?:`(?:``|[^`])+`\s*\.\s*)?`(?:``|[^`])+`)",
    re.IGNORECASE,
)
_COLUMN_FIELDS = (
    "column_type",
    "nullable",
    "default",
    "extra",
    "character_set",
    "collation",
    "comment",
    "generation_expression",
    "position",
)
_INDEX_FIELDS = ("unique", "index_type", "columns")
_FOREIGN_KEY_FIELDS = (
    "columns",
    "referenced_schema",
    "referenced_table",
    "referenced_columns",
    "match_option",
    "update_rule",
    "delete_rule",
)
_RISK_ORDER = {"none": 0, "low": 1, "medium": 2, "high": 3, "critical": 4, "unknown": 5}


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


def _parse_backtick_identifier(source: str, position: int) -> tuple[str, int] | None:
    if position >= len(source) or source[position] != "`":
        return None
    value: list[str] = []
    index = position + 1
    while index < len(source):
        char = source[index]
        if char == "`":
            if index + 1 < len(source) and source[index + 1] == "`":
                value.append("`")
                index += 2
                continue
            return "".join(value), index + 1
        value.append(char)
        index += 1
    return None


def _rewrite_reference_identifiers(
    definition: str,
    *,
    source_schema: str,
    target_schema: str,
    referenced_schemas: Mapping[str, str],
) -> str:
    """Rewrite REFERENCES identifiers outside strings and comments only."""
    result: list[str] = []
    index = 0
    length = len(definition)

    def skip_quoted(start: int, quote: str) -> int:
        cursor = start + 1
        while cursor < length:
            if definition[cursor] == "\\":
                cursor += 2
                continue
            if definition[cursor] == quote:
                if cursor + 1 < length and definition[cursor + 1] == quote:
                    cursor += 2
                    continue
                return cursor + 1
            cursor += 1
        return length

    def skip_space(start: int) -> int:
        while start < length and definition[start].isspace():
            start += 1
        return start

    while index < length:
        char = definition[index]
        if char == "`":
            identifier = _parse_backtick_identifier(definition, index)
            if identifier is not None:
                _identifier, end = identifier
                result.append(definition[index:end])
                index = end
                continue
        if char in {"'", '"'}:
            end = skip_quoted(index, char)
            result.append(definition[index:end])
            index = end
            continue
        if definition.startswith("--", index) and (
            index + 2 == length or definition[index + 2].isspace()
        ):
            end = definition.find("\n", index)
            if end < 0:
                end = length
            result.append(definition[index:end])
            index = end
            continue
        if char == "#":
            end = definition.find("\n", index)
            if end < 0:
                end = length
            result.append(definition[index:end])
            index = end
            continue
        if definition.startswith("/*", index):
            end = definition.find("*/", index + 2)
            end = length if end < 0 else end + 2
            result.append(definition[index:end])
            index = end
            continue

        keyword = "REFERENCES"
        after_keyword = index + len(keyword)
        before_boundary = index == 0 or not (
            definition[index - 1].isalnum() or definition[index - 1] in "_$"
        )
        after_boundary = after_keyword == length or not (
            definition[after_keyword].isalnum() or definition[after_keyword] in "_$"
        )
        if (
            before_boundary
            and after_boundary
            and definition[index:after_keyword].casefold() == keyword.casefold()
        ):
            name_start = skip_space(after_keyword)
            first = _parse_backtick_identifier(definition, name_start)
            if first is not None:
                first_name, first_end = first
                after_first = skip_space(first_end)
                qualified_schema: str | None = None
                table_name = first_name
                end = first_end
                if after_first < length and definition[after_first] == ".":
                    second = _parse_backtick_identifier(
                        definition, skip_space(after_first + 1)
                    )
                    if second is not None:
                        table_name, end = second
                        qualified_schema = first_name

                replacement_schema: str | None = None
                if qualified_schema is not None:
                    if qualified_schema.casefold() == source_schema.casefold():
                        replacement_schema = target_schema
                else:
                    replacement_schema = referenced_schemas.get(table_name.casefold())

                if replacement_schema:
                    result.append(
                        definition[index:after_keyword]
                        + definition[after_keyword:name_start]
                        + safe_identifier(replacement_schema)
                        + "."
                        + safe_identifier(table_name)
                    )
                    index = end
                    continue

        result.append(char)
        index += 1

    return "".join(result)


def rewrite_create_table_target(
    definition: object,
    target_schema: str,
    table_name: str,
    *,
    source_schema: str = "",
    referenced_schemas: Mapping[str, str] | None = None,
) -> str:
    """Retarget a server-returned CREATE TABLE header and FK references safely."""
    source = str(definition or "")
    match = _CREATE_TABLE_HEADER.match(source)
    if match is None:
        raise ValueError("MySQL did not return a recognizable CREATE TABLE definition.")
    prefix = match.group(1)
    replacement = prefix + f"{safe_identifier(target_schema)}.{safe_identifier(table_name)}"
    rewritten = replacement + source[match.end():]
    if source_schema and referenced_schemas:
        rewritten = _rewrite_reference_identifiers(
            rewritten,
            source_schema=source_schema,
            target_schema=target_schema,
            referenced_schemas=referenced_schemas,
        )
    return rewritten.rstrip().rstrip(";") + ";"


def _records_by_name(records: object) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    if not isinstance(records, Sequence) or isinstance(records, (str, bytes)):
        return result
    for record in records:
        if not isinstance(record, Mapping):
            continue
        name = str(record.get("name") or "").strip()
        if name:
            result[name.casefold()] = dict(record)
    return result


def _compare_named_records(
    source_records: object,
    target_records: object,
    fields: Sequence[str],
) -> dict[str, list[dict[str, Any]]]:
    source = _records_by_name(source_records)
    target = _records_by_name(target_records)
    added = [source[key] for key in sorted(source.keys() - target.keys())]
    removed = [target[key] for key in sorted(target.keys() - source.keys())]
    changed: list[dict[str, Any]] = []
    for key in sorted(source.keys() & target.keys()):
        before = source[key]
        after = target[key]
        changed_fields = [
            field for field in fields
            if before.get(field) != after.get(field)
        ]
        if changed_fields:
            changed.append({
                "name": str(before.get("name") or after.get("name") or key),
                "fields": changed_fields,
                "source": before,
                "target": after,
            })
    return {"added": added, "removed": removed, "changed": changed}


def compare_table_structure(
    source_structure: object,
    target_structure: object,
    *,
    source_schema: str = "",
    target_schema: str = "",
) -> dict[str, Any]:
    """Compare normalized column, index, and FK metadata without generating ALTER SQL."""
    if not isinstance(source_structure, Mapping) or not isinstance(target_structure, Mapping):
        return {}

    source_foreign_keys = source_structure.get("foreign_keys")
    if (
        source_schema
        and target_schema
        and isinstance(source_foreign_keys, Sequence)
        and not isinstance(source_foreign_keys, (str, bytes))
    ):
        normalized_foreign_keys: list[Any] = []
        for item in source_foreign_keys:
            if not isinstance(item, Mapping):
                normalized_foreign_keys.append(item)
                continue
            normalized = dict(item)
            referenced_schema = str(normalized.get("referenced_schema") or "")
            if referenced_schema.casefold() == source_schema.casefold():
                normalized["referenced_schema"] = target_schema
            normalized_foreign_keys.append(normalized)
        source_foreign_keys = normalized_foreign_keys

    return {
        "columns": _compare_named_records(
            source_structure.get("columns"), target_structure.get("columns"), _COLUMN_FIELDS
        ),
        "indexes": _compare_named_records(
            source_structure.get("indexes"), target_structure.get("indexes"), _INDEX_FIELDS
        ),
        "foreign_keys": _compare_named_records(
            source_foreign_keys,
            target_structure.get("foreign_keys"),
            _FOREIGN_KEY_FIELDS,
        ),
    }


def assess_structure_risk(structure_diff: Mapping[str, Any]) -> dict[str, Any]:
    """Assign conservative review labels; this is advisory, not a migration validator."""
    findings: list[tuple[str, str]] = []

    columns = structure_diff.get("columns") or {}
    for item in columns.get("removed", []):
        findings.append(("critical", f"Removing column {item.get('name')} can destroy stored data."))
    for item in columns.get("added", []):
        nullable = str(item.get("nullable") or "YES").upper() == "YES"
        extra = str(item.get("extra") or "").casefold()
        safe_default = item.get("default") is not None
        generated = bool(item.get("generation_expression"))
        if not nullable and not safe_default and "auto_increment" not in extra and not generated:
            findings.append((
                "high",
                f"Adding NOT NULL column {item.get('name')} without a default can fail on populated tables.",
            ))
        else:
            findings.append(("low", f"Adding column {item.get('name')} changes the table definition."))
    for item in columns.get("changed", []):
        fields = set(item.get("fields") or [])
        if fields & {"column_type", "nullable", "extra", "generation_expression"}:
            level = "high"
        elif fields & {"default", "character_set", "collation", "position"}:
            level = "medium"
        else:
            level = "low"
        findings.append((level, f"Changing column {item.get('name')} ({', '.join(sorted(fields))})."))

    indexes = structure_diff.get("indexes") or {}
    for item in indexes.get("added", []):
        level = "high" if bool(item.get("unique")) else "low"
        findings.append((level, f"Adding index {item.get('name')} affects write cost and query planning."))
    for item in indexes.get("removed", []):
        level = "high" if bool(item.get("unique")) else "medium"
        findings.append((level, f"Removing index {item.get('name')} may affect query performance or uniqueness."))
    for item in indexes.get("changed", []):
        findings.append(("high", f"Changing index {item.get('name')} may alter uniqueness or access paths."))

    foreign_keys = structure_diff.get("foreign_keys") or {}
    for item in foreign_keys.get("added", []):
        findings.append(("high", f"Adding foreign key {item.get('name')} requires data and dependency validation."))
    for item in foreign_keys.get("removed", []):
        findings.append(("high", f"Removing foreign key {item.get('name')} reduces referential enforcement."))
    for item in foreign_keys.get("changed", []):
        findings.append(("high", f"Changing foreign key {item.get('name')} changes referential rules."))

    if not findings:
        return {"level": "none", "reasons": []}
    highest = max(findings, key=lambda item: _RISK_ORDER[item[0]])[0]
    reasons = list(dict.fromkeys(reason for _level, reason in findings))
    return {"level": highest, "reasons": reasons[:20]}


def _source_only_table_order(
    source_schema: str,
    source_objects: Mapping[str, Mapping[str, Any]],
    target_objects: Mapping[str, Mapping[str, Any]],
) -> tuple[list[str], set[str], list[str]]:
    """Return parent-before-child order; withhold cycles and unresolved FK parents."""
    source_only = {
        name: item for name, item in source_objects.items()
        if name not in target_objects
        and str(item.get("type") or "").upper() == "BASE TABLE"
    }
    by_folded_name = {name.casefold(): name for name in source_only}
    source_by_folded = {name.casefold(): name for name in source_objects}
    target_by_folded = {name.casefold(): name for name in target_objects}
    dependencies: dict[str, set[str]] = {name: set() for name in source_only}
    notes: list[str] = []

    for table_name, item in source_only.items():
        structure = item.get("structure") or {}
        foreign_keys = structure.get("foreign_keys", []) if isinstance(structure, Mapping) else []
        for foreign_key in foreign_keys:
            referenced_schema = str(foreign_key.get("referenced_schema") or source_schema)
            referenced_table = str(foreign_key.get("referenced_table") or "")
            if not referenced_table:
                continue
            if referenced_schema.casefold() != source_schema.casefold():
                notes.append(
                    f"{table_name}: references external schema {referenced_schema}.{referenced_table}; "
                    "verify that dependency and its privileges exist in the destination environment."
                )
                continue

            folded_parent = referenced_table.casefold()
            parent = by_folded_name.get(folded_parent)
            if parent and parent.casefold() != table_name.casefold():
                dependencies[table_name].add(parent)
                continue
            if folded_parent == table_name.casefold():
                continue

            target_parent = target_by_folded.get(folded_parent)
            if target_parent is not None:
                target_type = str(target_objects[target_parent].get("type") or "").upper()
                if target_type == "BASE TABLE":
                    continue
                dependencies[table_name].add(f"__unusable_target__:{target_parent}")
                notes.append(
                    f"{table_name}: foreign key references {referenced_table}, but the destination "
                    f"object is {target_type or 'unknown'} rather than a base table; CREATE was withheld."
                )
                continue

            source_parent = source_by_folded.get(folded_parent)
            if source_parent is not None:
                source_type = str(source_objects[source_parent].get("type") or "").upper()
                dependencies[table_name].add(f"__unusable_source__:{source_parent}")
                notes.append(
                    f"{table_name}: foreign key references {referenced_table}, but the source object "
                    f"is {source_type or 'unknown'} and is not a migratable base table; CREATE was withheld."
                )
                continue

            dependencies[table_name].add(f"__unresolved__:{referenced_table.casefold()}")
            notes.append(
                f"{table_name}: foreign-key parent {referenced_table} in source schema "
                "was not visible in the comparison metadata; CREATE was withheld pending privilege review."
            )

    pending = {name: set(parents) for name, parents in dependencies.items()}
    ordered: list[str] = []
    while pending:
        ready = sorted(
            (name for name, parents in pending.items() if not parents),
            key=str.casefold,
        )
        if not ready:
            break
        for name in ready:
            ordered.append(name)
            pending.pop(name, None)
        for parents in pending.values():
            parents.difference_update(ready)

    blocked = set(pending)
    if blocked:
        blocked_names = sorted(
            (name for name in blocked if not name.startswith("__")),
            key=str.casefold,
        )
        if blocked_names:
            notes.append(
                "Foreign-key cycle or unresolved dependency chain blocks automatic CREATE ordering for: "
                + ", ".join(blocked_names)
                + ". Review these tables manually; no CREATE statements were generated for them."
            )
    return ordered, blocked, notes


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
    migration_notes: list[str] = []
    for name in names:
        source = source_objects.get(name)
        target = target_objects.get(name)
        source_type = str((source or {}).get("type") or "").upper()
        target_type = str((target or {}).get("type") or "").upper()
        source_definition = str((source or {}).get("definition") or "")
        target_definition = str((target or {}).get("definition") or "")
        migration_sql = ""
        structure_diff: dict[str, Any] = {}
        risk = {"level": "none", "reasons": []}

        if source is not None and target is None:
            status = "source_only"
            detail = f"Object exists in {source_schema} but not in {target_schema}."
            if source_type == "BASE TABLE":
                risk = {
                    "level": "medium",
                    "reasons": [
                        "New table creation requires review of engine/options, foreign-key dependencies, grants, and application impact."
                    ],
                }
            elif source_type == "VIEW":
                migration_notes.append(
                    f"{name}: view DDL was not generated. Review its DEFINER, SQL SECURITY, "
                    "and referenced objects before creating it manually."
                )
                risk = {
                    "level": "high",
                    "reasons": ["View DEFINER, SQL SECURITY, and referenced-object privileges require manual review."],
                }
            else:
                migration_notes.append(
                    f"{name}: unsupported source object type {source_type or '(unknown)'}.")
                risk = {"level": "unknown", "reasons": ["Object type is outside the generated migration scope."]}
        elif source is None and target is not None:
            status = "target_only"
            detail = f"Object exists only in {target_schema}; it will be preserved."
        elif source_type != target_type:
            status = "type_changed"
            detail = (
                f"Object type differs: source is {source_type or 'unknown'}, "
                f"destination is {target_type or 'unknown'}. No automatic DDL generated."
            )
            risk = {"level": "high", "reasons": ["Changing an object's type requires a manually designed migration."]}
        elif normalize_create_definition(source_definition) == normalize_create_definition(target_definition):
            status = "same"
            detail = "Definitions match after normalizing the AUTO_INCREMENT counter."
        else:
            status = "changed"
            detail = "Definitions differ. Review the complete DDL diff; no ALTER or DROP is generated."
            if source_type == "BASE TABLE":
                structure_diff = compare_table_structure(
                    (source or {}).get("structure"),
                    (target or {}).get("structure"),
                    source_schema=source_schema,
                    target_schema=target_schema,
                )
                if structure_diff:
                    risk = assess_structure_risk(structure_diff)
                    full_ddl_review = (
                        "This advisory does not model every DDL clause. Review the full definition "
                        "for engine, partitioning, CHECK constraints, table options, and other changes."
                    )
                    risk["reasons"] = list(risk["reasons"]) + [full_ddl_review]
                    if risk["level"] == "none":
                        risk["level"] = "unknown"
                else:
                    risk = {
                        "level": "unknown",
                        "reasons": ["Column, index, or foreign-key metadata was unavailable; review the complete DDL diff."],
                    }
            else:
                risk = {
                    "level": "high",
                    "reasons": ["View definition changes require manual DEFINER, SQL SECURITY, and dependency review."],
                }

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
            "structure_diff": structure_diff,
            "risk_level": risk["level"],
            "risk_reasons": risk["reasons"],
        })

    ordered_tables, cyclic_tables, dependency_notes = _source_only_table_order(
        source_schema, source_objects, target_objects
    )
    migration_notes.extend(dependency_notes)
    source_only_tables = {
        name: item for name, item in source_objects.items()
        if name not in target_objects and str(item.get("type") or "").upper() == "BASE TABLE"
    }
    failed_tables: set[str] = set(cyclic_tables)
    statements_by_table: dict[str, str] = {}
    for name, item in source_only_tables.items():
        foreign_keys = (item.get("structure") or {}).get("foreign_keys", [])
        reference_schemas: dict[str, str] = {}
        for foreign_key in foreign_keys:
            referenced_table = str(foreign_key.get("referenced_table") or "")
            referenced_schema = str(foreign_key.get("referenced_schema") or source_schema)
            if not referenced_table:
                continue
            reference_key = referenced_table.casefold()
            destination_reference = (
                target_schema
                if referenced_schema.casefold() == source_schema.casefold()
                else referenced_schema
            )
            previous_reference = reference_schemas.get(reference_key)
            if previous_reference and previous_reference.casefold() != destination_reference.casefold():
                reference_schemas.pop(reference_key, None)
                migration_notes.append(
                    f"{name}: reference to {referenced_table} has ambiguous schema metadata; "
                    "the generated SQL leaves that reference unchanged for manual review."
                )
            else:
                reference_schemas[reference_key] = destination_reference
        try:
            statements_by_table[name] = rewrite_create_table_target(
                item.get("definition", ""),
                target_schema,
                name,
                source_schema=source_schema,
                referenced_schemas=reference_schemas,
            )
        except ValueError as exc:
            failed_tables.add(name)
            migration_notes.append(f"{name}: {exc}")

    dependencies: dict[str, set[str]] = {}
    source_only_names = {
        table_name.casefold(): table_name for table_name in source_only_tables
    }
    for name, item in source_only_tables.items():
        references = set()
        for foreign_key in (item.get("structure") or {}).get("foreign_keys", []):
            if str(foreign_key.get("referenced_schema") or source_schema).casefold() == source_schema.casefold():
                referenced_table = str(foreign_key.get("referenced_table") or "")
                parent = source_only_names.get(referenced_table.casefold())
                if parent and parent.casefold() != name.casefold():
                    references.add(parent)
        dependencies[name] = references

    changed_blocked = True
    while changed_blocked:
        changed_blocked = False
        for name, parents in dependencies.items():
            if name not in failed_tables and parents & failed_tables:
                failed_tables.add(name)
                migration_notes.append(
                    f"{name}: CREATE was withheld because a required source table dependency could not be ordered or generated."
                )
                changed_blocked = True

    migration_statements = [
        statements_by_table[name]
        for name in ordered_tables
        if name not in failed_tables and name in statements_by_table
    ]
    for item in changes:
        if item["status"] == "source_only" and item["source_type"] == "BASE TABLE":
            item["migration_sql"] = (
                statements_by_table.get(item["name"], "")
                if item["name"] not in failed_tables else ""
            )
    script = ""
    if migration_statements:
        script = (
            f"-- MySQL Editor schema migration draft\n"
            f"-- Source schema: {safe_identifier(source_schema)}\n"
            f"-- Destination schema: {safe_identifier(target_schema)}\n"
            "-- Review this script and object dependencies before execution.\n"
            "-- Only source-only BASE TABLE objects are generated, parent tables first.\n"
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
    risk_counts = {
        key: sum(item["risk_level"] == key for item in changes)
        for key in ("low", "medium", "high", "critical", "unknown")
    }
    return {
        "ok": True,
        "source_schema": source_schema,
        "target_schema": target_schema,
        "objects": changes,
        "counts": counts,
        "risk_counts": risk_counts,
        "migration_sql": script,
        "migration_notes": migration_notes,
        "generated_table_count": len(migration_statements),
        "source_object_count": len(source_objects),
        "target_object_count": len(target_objects),
        "withheld_table_count": len(failed_tables),
        "dependency_order": [
            name for name in ordered_tables if name not in failed_tables and name in statements_by_table
        ],
    }
