import pytest

from mysql_editor.schema_compare import (
    MAX_SCHEMA_COMPARE_OBJECTS,
    assess_structure_risk,
    compare_schema_object_maps,
    compare_table_structure,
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


def test_table_structure_diff_reports_columns_indexes_and_foreign_keys():
    source = {
        "columns": [
            {"name": "id", "column_type": "int", "nullable": "NO", "default": None},
            {"name": "legacy_code", "column_type": "varchar(10)", "nullable": "YES", "default": None},
            {"name": "required_note", "column_type": "varchar(40)", "nullable": "NO", "default": None},
        ],
        "indexes": [
            {"name": "PRIMARY", "unique": True, "index_type": "BTREE", "columns": [{"name": "id"}]},
            {"name": "idx_note", "unique": False, "index_type": "BTREE", "columns": [{"name": "required_note"}]},
        ],
        "foreign_keys": [
            {
                "name": "fk_owner",
                "columns": [{"name": "owner_id"}],
                "referenced_schema": "source",
                "referenced_table": "owners",
                "referenced_columns": [{"name": "id"}],
            }
        ],
    }
    target = {
        "columns": [
            {"name": "id", "column_type": "bigint", "nullable": "NO", "default": None},
            {"name": "kept", "column_type": "varchar(10)", "nullable": "YES", "default": None},
        ],
        "indexes": [
            {"name": "PRIMARY", "unique": True, "index_type": "BTREE", "columns": [{"name": "id"}]},
        ],
        "foreign_keys": [],
    }

    diff = compare_table_structure(source, target)
    assert {item["name"] for item in diff["columns"]["added"]} == {"legacy_code", "required_note"}
    assert [item["name"] for item in diff["columns"]["removed"]] == ["kept"]
    assert diff["columns"]["changed"][0]["fields"] == ["column_type"]
    assert [item["name"] for item in diff["indexes"]["added"]] == ["idx_note"]
    assert [item["name"] for item in diff["foreign_keys"]["added"]] == ["fk_owner"]

    risk = assess_structure_risk(diff)
    assert risk["level"] == "critical"
    assert any("destroy stored data" in reason for reason in risk["reasons"])


def test_table_structure_risk_flags_not_null_additions_and_constraint_changes():
    diff = {
        "columns": {
            "added": [{"name": "required", "nullable": "NO", "default": None, "extra": ""}],
            "removed": [],
            "changed": [],
        },
        "indexes": {
            "added": [{"name": "uq_email", "unique": True}],
            "removed": [],
            "changed": [],
        },
        "foreign_keys": {
            "added": [{"name": "fk_parent"}],
            "removed": [],
            "changed": [],
        },
    }
    risk = assess_structure_risk(diff)
    assert risk["level"] == "high"
    assert any("NOT NULL" in reason for reason in risk["reasons"])
    assert any("foreign key" in reason for reason in risk["reasons"])


def test_schema_migration_qualifies_local_foreign_keys_and_orders_parents_first():
    q = chr(96)
    source = {
        "child": {
            "type": "BASE TABLE",
            "definition": (
                f"CREATE TABLE {q}child{q} ({q}parent_id{q} int, "
                f"CONSTRAINT {q}fk_parent{q} FOREIGN KEY ({q}parent_id{q}) "
                f"REFERENCES {q}parent{q} ({q}id{q})) ENGINE=InnoDB"
            ),
            "structure": {
                "foreign_keys": [{
                    "name": "fk_parent",
                    "columns": [{"name": "parent_id"}],
                    "referenced_schema": "source",
                    "referenced_table": "parent",
                    "referenced_columns": [{"name": "id"}],
                }]
            },
        },
        "parent": {
            "type": "BASE TABLE",
            "definition": f"CREATE TABLE {q}parent{q} ({q}id{q} int PRIMARY KEY) ENGINE=InnoDB",
            "structure": {"foreign_keys": []},
        },
    }

    result = compare_schema_object_maps("source", "target", source, {})
    assert result["dependency_order"] == ["parent", "child"]
    assert result["generated_table_count"] == 2
    assert result["migration_sql"].index("CREATE TABLE " + q + "target" + q + "." + q + "parent" + q) < result[
        "migration_sql"
    ].index("CREATE TABLE " + q + "target" + q + "." + q + "child" + q)
    assert f"REFERENCES {q}target{q}.{q}parent{q}" in result["migration_sql"]
    generated_child = next(item for item in result["objects"] if item["name"] == "child")
    assert f"CREATE TABLE {q}target{q}.{q}child{q}" in generated_child["migration_sql"]


def test_schema_migration_withholds_cyclic_foreign_key_dependencies():
    q = chr(96)
    source = {
        "alpha": {
            "type": "BASE TABLE",
            "definition": f"CREATE TABLE {q}alpha{q} (id int)",
            "structure": {"foreign_keys": [{
                "name": "fk_beta", "referenced_schema": "source", "referenced_table": "beta"
            }]},
        },
        "beta": {
            "type": "BASE TABLE",
            "definition": f"CREATE TABLE {q}beta{q} (id int)",
            "structure": {"foreign_keys": [{
                "name": "fk_alpha", "referenced_schema": "source", "referenced_table": "alpha"
            }]},
        },
    }
    result = compare_schema_object_maps("source", "target", source, {})
    assert result["generated_table_count"] == 0
    assert result["withheld_table_count"] == 2
    assert result["migration_sql"] == ""
    assert any("cycle" in note.lower() for note in result["migration_notes"])


def test_foreign_key_rule_changes_are_explicit_in_structural_diff():
    source = {
        "columns": [],
        "indexes": [],
        "foreign_keys": [{
            "name": "fk_owner",
            "columns": [{"name": "owner_id"}],
            "referenced_schema": "source",
            "referenced_table": "owners",
            "referenced_columns": [{"name": "id"}],
            "match_option": "NONE",
            "update_rule": "CASCADE",
            "delete_rule": "RESTRICT",
        }],
    }
    target = {
        "columns": [],
        "indexes": [],
        "foreign_keys": [{
            "name": "fk_owner",
            "columns": [{"name": "owner_id"}],
            "referenced_schema": "target",
            "referenced_table": "owners",
            "referenced_columns": [{"name": "id"}],
            "match_option": "NONE",
            "update_rule": "RESTRICT",
            "delete_rule": "RESTRICT",
        }],
    }
    diff = compare_table_structure(
        source, target, source_schema="source", target_schema="target"
    )
    assert diff["foreign_keys"]["changed"][0]["fields"] == ["update_rule"]

    equivalent_target = {
        **target,
        "foreign_keys": [{
            **target["foreign_keys"][0],
            "update_rule": "CASCADE",
        }],
    }
    equivalent = compare_table_structure(
        source, equivalent_target, source_schema="source", target_schema="target"
    )
    assert equivalent["foreign_keys"]["changed"] == []


def test_create_table_rewrite_qualifies_only_real_reference_clauses():
    q = chr(96)
    definition = (
        f"CREATE TABLE {q}child{q} ("
        f"{q}note{q} varchar(100) DEFAULT 'REFERENCES {q}parent{q}', "
        f"{q}parent_id{q} int, "
        f"CONSTRAINT {q}fk_parent{q} FOREIGN KEY ({q}parent_id{q}) "
        f"REFERENCES {q}parent{q} ({q}id{q}), "
        f"{q}description{q} varchar(100) COMMENT 'references {q}parent{q}') "
        + "/* REFERENCES " + q + "comment_only" + q + " */"
    )
    output = rewrite_create_table_target(
        definition,
        "target",
        "child",
        source_schema="source",
        referenced_schemas={"parent": "target"},
    )
    assert f"DEFAULT 'REFERENCES {q}parent{q}'" in output
    assert f"REFERENCES {q}target{q}.{q}parent{q} ({q}id{q})" in output
    assert "references " + q + "parent" + q in output
    assert "comment_only" in output


def test_create_table_rewrite_preserves_cross_schema_foreign_key_target():
    q = chr(96)
    definition = (
        f"CREATE TABLE {q}child{q} ({q}external_id{q} int, "
        f"CONSTRAINT {q}fk_external{q} FOREIGN KEY ({q}external_id{q}) "
        f"REFERENCES {q}external_parent{q} ({q}id{q}))"
    )
    output = rewrite_create_table_target(
        definition,
        "target",
        "child",
        source_schema="source",
        referenced_schemas={"external_parent": "shared"},
    )
    assert f"REFERENCES {q}shared{q}.{q}external_parent{q}" in output



def test_untracked_table_option_changes_are_review_required_not_low_risk():
    q = chr(96)
    structure = {
        "columns": [{"name": "id", "column_type": "int", "nullable": "NO", "position": 1}],
        "indexes": [],
        "foreign_keys": [],
    }
    result = compare_schema_object_maps(
        "source",
        "target",
        {
            "thing": {
                "type": "BASE TABLE",
                "definition": f"CREATE TABLE {q}thing{q} (id int) ENGINE=InnoDB",
                "structure": structure,
            }
        },
        {
            "thing": {
                "type": "BASE TABLE",
                "definition": f"CREATE TABLE {q}thing{q} (id int) ENGINE=MyISAM",
                "structure": structure,
            }
        },
    )
    item = result["objects"][0]
    assert item["status"] == "changed"
    assert item["risk_level"] == "unknown"
    assert any("partitioning" in reason for reason in item["risk_reasons"])
    assert result["risk_counts"]["unknown"] == 1



def test_schema_migration_withholds_unresolved_foreign_key_parent_and_dependents():
    q = chr(96)
    source = {
        "child": {
            "type": "BASE TABLE",
            "definition": f"CREATE TABLE {q}child{q} (parent_id int)",
            "structure": {"foreign_keys": [{
                "name": "fk_missing",
                "referenced_schema": "source",
                "referenced_table": "invisible_parent",
            }]},
        },
        "grandchild": {
            "type": "BASE TABLE",
            "definition": f"CREATE TABLE {q}grandchild{q} (child_id int)",
            "structure": {"foreign_keys": [{
                "name": "fk_child",
                "referenced_schema": "source",
                "referenced_table": "child",
            }]},
        },
    }
    result = compare_schema_object_maps("source", "target", source, {})
    assert result["generated_table_count"] == 0
    assert result["withheld_table_count"] == 2
    assert result["migration_sql"] == ""
    assert any("not visible" in note.lower() for note in result["migration_notes"])


def test_schema_migration_withholds_child_when_destination_parent_is_not_a_table():
    q = chr(96)
    source = {
        "child": {
            "type": "BASE TABLE",
            "definition": f"CREATE TABLE {q}child{q} (parent_id int)",
            "structure": {"foreign_keys": [{
                "name": "fk_parent",
                "referenced_schema": "source",
                "referenced_table": "parent",
            }]},
        },
        "parent": {
            "type": "BASE TABLE",
            "definition": f"CREATE TABLE {q}parent{q} (id int)",
            "structure": {"foreign_keys": []},
        },
    }
    target = {
        "parent": {"type": "VIEW", "definition": "CREATE VIEW parent AS SELECT 1"}
    }
    result = compare_schema_object_maps("source", "target", source, target)
    assert result["generated_table_count"] == 0
    assert result["withheld_table_count"] == 1
    assert result["migration_sql"] == ""
    assert any("rather than a base table" in note for note in result["migration_notes"])
