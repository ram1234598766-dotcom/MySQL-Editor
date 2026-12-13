import pytest

from mysql_editor.schema_compare import (
    MAX_SCHEMA_COMPARE_OBJECTS,
    compare_schema_object_maps,
    normalize_create_definition,
    rewrite_create_table_target,
    validate_schema_pair,
)


def test_schema_pair_requires_two_distinct_mysql_identifiers():
    assert validate_schema_pair(" source ", "target") == ("source", "target")
    with pytest.raises(ValueError, match="different"):
        validate_schema_pair("Sales", "sales")
    with pytest.raises(ValueError, match="both"):
        validate_schema_pair("", "target")
    with pytest.raises(ValueError, match="64"):
        validate_schema_pair("s" * 65, "target")


def test_definition_normalization_ignores_only_auto_increment_counter():
    q = chr(96)
    first = f"CREATE TABLE {q}orders{q} ({q}id{q} int NOT NULL) ENGINE=InnoDB AUTO_INCREMENT=4"
    second = f"CREATE TABLE {q}orders{q} ({q}id{q} int NOT NULL) ENGINE=InnoDB AUTO_INCREMENT=900"
    changed = f"CREATE TABLE {q}orders{q} ({q}id{q} bigint NOT NULL) ENGINE=InnoDB AUTO_INCREMENT=900"
    assert normalize_create_definition(first) == normalize_create_definition(second)
    assert normalize_create_definition(first) != normalize_create_definition(changed)

    literal_one = (
        f"CREATE TABLE {q}notes{q} ({q}note{q} varchar(40) "
        "DEFAULT 'AUTO_INCREMENT=4') ENGINE=InnoDB AUTO_INCREMENT=5"
    )
    literal_two = (
        f"CREATE TABLE {q}notes{q} ({q}note{q} varchar(40) "
        "DEFAULT 'AUTO_INCREMENT=8') ENGINE=InnoDB AUTO_INCREMENT=5"
    )
    assert normalize_create_definition(literal_one) != normalize_create_definition(literal_two)


def test_create_table_target_rewrite_quotes_destination_and_object_names():
    q = chr(96)
    source = (
        f"CREATE TABLE IF NOT EXISTS {q}old schema{q}.{q}odd{q}{q}table{q} ("
        f"{q}id{q} int NOT NULL) ENGINE=InnoDB AUTO_INCREMENT=22"
    )
    output = rewrite_create_table_target(source, "new schema", "odd" + q + "table")
    assert output.startswith(
        f"CREATE TABLE IF NOT EXISTS {q}new schema{q}.{q}odd{q}{q}{q}table{q} ("
    )
    assert output.endswith(";")
    assert f"{q}old schema{q}" not in output


def test_create_table_target_rewrite_fails_closed_on_unexpected_ddl():
    with pytest.raises(ValueError, match="recognizable"):
        rewrite_create_table_target("DROP TABLE users", "target", "users")


def test_schema_comparison_generates_only_missing_base_table_creates():
    q = chr(96)
    source = {
        "new_table": {
            "type": "BASE TABLE",
            "definition": f"CREATE TABLE {q}new_table{q} ({q}id{q} int NOT NULL) ENGINE=InnoDB",
        },
        "new_view": {
            "type": "VIEW",
            "definition": f"CREATE ALGORITHM=UNDEFINED VIEW {q}new_view{q} AS SELECT 1",
        },
        "changed_table": {
            "type": "BASE TABLE",
            "definition": f"CREATE TABLE {q}changed_table{q} ({q}id{q} int) ENGINE=InnoDB",
        },
        "same_table": {
            "type": "BASE TABLE",
            "definition": f"CREATE TABLE {q}same_table{q} ({q}id{q} int) ENGINE=InnoDB AUTO_INCREMENT=3",
        },
    }
    target = {
        "changed_table": {
            "type": "BASE TABLE",
            "definition": f"CREATE TABLE {q}changed_table{q} ({q}id{q} bigint) ENGINE=InnoDB",
        },
        "same_table": {
            "type": "BASE TABLE",
            "definition": f"CREATE TABLE {q}same_table{q} ({q}id{q} int) ENGINE=InnoDB AUTO_INCREMENT=80",
        },
        "destination_only": {
            "type": "BASE TABLE",
            "definition": f"CREATE TABLE {q}destination_only{q} ({q}id{q} int) ENGINE=InnoDB",
        },
    }

    result = compare_schema_object_maps("source", "target", source, target)
    status = {item["name"]: item["status"] for item in result["objects"]}
    assert status == {
        "changed_table": "changed",
        "destination_only": "target_only",
        "new_table": "source_only",
        "new_view": "source_only",
        "same_table": "same",
    }
    script = result["migration_sql"]
    assert f"CREATE TABLE {q}target{q}.{q}new_table{q}" in script
    assert "changed_table" not in script
    assert "new_view" not in script
    assert "destination_only" not in script
    assert "DROP " not in script.upper()
    assert "ALTER " not in script.upper()
    assert result["generated_table_count"] == 1
    assert result["counts"]["changed"] == 1
    assert result["counts"]["same"] == 1
    assert result["migration_notes"]


def test_schema_comparison_type_change_never_generates_ddl():
    q = chr(96)
    result = compare_schema_object_maps(
        "source",
        "target",
        {"thing": {"type": "BASE TABLE", "definition": f"CREATE TABLE {q}thing{q} (id int)"}},
        {"thing": {"type": "VIEW", "definition": f"CREATE VIEW {q}thing{q} AS SELECT 1"}},
    )
    assert result["objects"][0]["status"] == "type_changed"
    assert result["objects"][0]["diff"]
    assert result["migration_sql"] == ""


def test_schema_comparison_rejects_oversized_object_maps():
    too_many = {
        str(index): {"type": "BASE TABLE", "definition": ""}
        for index in range(MAX_SCHEMA_COMPARE_OBJECTS + 1)
    }
    with pytest.raises(ValueError, match="limited"):
        compare_schema_object_maps("source", "target", too_many, {})
