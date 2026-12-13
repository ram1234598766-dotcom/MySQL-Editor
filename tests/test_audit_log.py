from mysql_editor.ui.audit_log import csv_safe_cell


def test_csv_safe_cell_neutralizes_spreadsheet_formulas():
    for value in ("=HYPERLINK(\"https://example.invalid\")", "+cmd", "-1+1", "@SUM(A1)", "  =1+1", "\t=1+1", "\r=1+1"):
        assert csv_safe_cell(value) == "'" + value


def test_csv_safe_cell_preserves_normal_text_and_numeric_values():
    assert csv_safe_cell("Production finance") == "Production finance"
    assert csv_safe_cell("schema_name") == "schema_name"
    assert csv_safe_cell(123) == 123
    assert csv_safe_cell(None) is None
