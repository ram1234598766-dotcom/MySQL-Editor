"""SQL editor with line numbers, MySQL syntax highlighting and completion."""
from __future__ import annotations

import re

from PySide6.QtCore import QRect, QSize, QStringListModel, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QPainter,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
    QTextFormat,
)
from PySide6.QtWidgets import QCompleter, QPlainTextEdit, QTextEdit, QWidget

from mysql_editor.core import iter_statement_spans
from mysql_editor.ui.preferences import normalize_tab_width
from mysql_editor.ui.theme import EDITOR_PALETTES, resolve_theme


SQL_KEYWORDS = frozenset("""
ADD ALL ALTER ANALYZE AND AS ASC BEFORE BETWEEN BIGINT BINARY BOTH BY CALL CASCADE
CASE CHANGE CHAR CHARACTER CHECK COLLATE COLUMN COLUMNS COMMENT COMMIT CONDITION
CONSTRAINT CONTINUE CONVERT CREATE CROSS CUBE CUME_DIST CURRENT_DATE CURRENT_TIME
CURRENT_TIMESTAMP CURRENT_USER CURSOR DATABASE DATABASES DAY_HOUR DAY_MICROSECOND
DAY_MINUTE DAY_SECOND DEC DECIMAL DECLARE DEFAULT DELAYED DELETE DENSE_RANK DESC
DESCRIBE DETERMINISTIC DISTINCT DISTINCTROW DIV DOUBLE DROP DUAL EACH ELSE ELSEIF
EMPTY ENCLOSED END ESCAPE ESCAPED EXCEPT EXISTS EXIT EXPLAIN FALSE FETCH FIRST FLOAT
FOLLOWING FOR FORCE FOREIGN FROM FULLTEXT FUNCTION GENERATED GET GRANT GROUP GROUPING
HAVING HIGH_PRIORITY HOUR_MICROSECOND HOUR_MINUTE HOUR_SECOND IF IGNORE IN INDEX
INFILE INNER INOUT INSENSITIVE INSERT INT INTEGER INTERSECT INTERVAL INTO IO_AFTER_GTIDS
IO_BEFORE_GTIDS IS ITERATE JOIN JSON_TABLE KEY KEYS KILL LAG LAST_VALUE LATERAL LEAD
LEADING LEAVE LEFT LIKE LIMIT LINEAR LINES LOAD LOCALTIME LOCALTIMESTAMP LOCK LONG
LONGBLOB LONGTEXT LOOP LOW_PRIORITY MASTER_BIND MASTER_SSL_VERIFY_SERVER_CERT MATCH
MAXVALUE MEDIUMBLOB MEDIUMINT MEDIUMTEXT MIDDLEINT MINUTE_MICROSECOND MINUTE_SECOND
MOD MODIFIES NATURAL NOT NO_WRITE_TO_BINLOG NTH_VALUE NTILE NULL NUMERIC OF ON
OPTIMIZE OPTION OPTIONALLY OR ORDER OUT OUTER OUTFILE OVER PARTITION PERCENT_RANK
PRECISION PRIMARY PROCEDURE PURGE RANGE RANK READ READS READ_WRITE REAL RECURSIVE
REFERENCES REGEXP RELEASE RENAME REPEAT REPLACE REQUIRE RESIGNAL RESTRICT RETURN
REVOKE RIGHT RLIKE ROLE ROLLBACK ROLLUP ROW ROW_NUMBER ROWS SCHEMA SCHEMAS
SECOND_MICROSECOND SELECT SENSITIVE SEPARATOR SET SHOW SIGNAL SMALLINT SPATIAL SPECIFIC
SQL SQLEXCEPTION SQLSTATE SQLWARNING SQL_BIG_RESULT SQL_CALC_FOUND_ROWS SQL_SMALL_RESULT
SSL START STARTING STORED STRAIGHT_JOIN SYSTEM TABLE TABLES TERMINATED THEN TINYBLOB
TINYINT TINYTEXT TO TRAILING TRANSACTION TRIGGER TRUE UNDO UNION UNIQUE UNLOCK UNSIGNED
UPDATE USAGE USE USING UTC_DATE UTC_TIME UTC_TIMESTAMP VALUES VARBINARY VARCHAR
VARYING VIRTUAL WHEN WHERE WHILE WINDOW WITH WRITE XOR YEAR_MONTH ZEROFILL
""".split())

SQL_FUNCTIONS = frozenset("""
ABS ACOS ADDDATE ADDTIME AES_DECRYPT AES_ENCRYPT ANY_VALUE ASCII ASIN ATAN ATAN2 AVG
BENCHMARK BIN BINARY BINDING BIT_AND BIT_COUNT BIT_OR BIT_XOR CEIL CEILING CHAR
CHAR_LENGTH CHARACTER_LENGTH COALESCE COERCIBILITY COLLATION COMPRESS CONCAT CONCAT_WS
CONNECTION_ID CONV CONVERT_TZ COS COT COUNT CRC32 CURDATE CURRENT_ROLE CURTIME DATABASE
DATE DATE_ADD DATE_FORMAT DATE_SUB DATEDIFF DAY DAYNAME DAYOFMONTH DAYOFWEEK DAYOFYEAR
DECODE DEFAULT DEGREES ELT ENCODE ENCRYPT EXP EXPORT_SET EXTRACT FIELD FIND_IN_SET
FIRST_VALUE FLOOR FORMAT FOUND_ROWS FROM_BASE64 FROM_DAYS FROM_UNIXTIME GET_FORMAT
GREATEST GROUP_CONCAT HEX HOUR IF IFNULL INET_ATON INET_NTOA INET6_ATON INSTR JSON_ARRAY
JSON_ARRAYAGG JSON_CONTAINS JSON_EXTRACT JSON_OBJECT JSON_OBJECTAGG JSON_PRETTY JSON_QUOTE
JSON_SEARCH JSON_SET JSON_TYPE JSON_UNQUOTE JSON_VALID LCASE LEAST LEFT LENGTH LN LOAD_FILE
LOCALTIME LOCALTIMESTAMP LOCATE LOG LOG10 LOG2 LOWER LPAD LTRIM MAKEDATE MAKETIME MAKE_SET
MASTER_POS_WAIT MAX MD5 MICROSECOND MID MIN MINUTE MOD MONTH MONTHNAME NOW NULLIF OCT
OCTET_LENGTH ORD PASSWORD PERIOD_ADD PERIOD_DIFF PI POSITION POW POWER QUARTER QUOTE
RADIANS RAND REGEXP_REPLACE REPEAT REPLACE REVERSE RIGHT ROUND RPAD RTRIM SECOND SEC_TO_TIME
SESSION_USER SHA SHA1 SHA2 SIGN SIN SLEEP SOUNDEX SPACE SQRT STD STDDEV STDDEV_POP
STDDEV_SAMP STR_TO_DATE STRCMP SUBDATE SUBSTR SUBSTRING SUBSTRING_INDEX SUM SYSDATE SYSTEM_USER
TAN TIME TIME_FORMAT TIMEDIFF TIMESTAMP TIMESTAMPADD TIMESTAMPDIFF TO_BASE64 TRIM TRUNCATE
UCASE UNCOMPRESS UNHEX UNIX_TIMESTAMP UPPER USER UTC_DATE UTC_TIME UTC_TIMESTAMP UUID UUID_SHORT
VALUES VARIANCE VAR_POP VAR_SAMP VERSION WEEK WEEKDAY WEEKOFYEAR YEAR YEARWEEK
""".split())

SQL_COMPLETIONS = SQL_KEYWORDS | SQL_FUNCTIONS
_IDENTIFIER_COMPLETION = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")
_BRACKET_PAIRS = {"(": ")", "[": "]", "{": "}"}
_CLOSING_BRACKETS = {close: open_ for open_, close in _BRACKET_PAIRS.items()}


def _sql_code_mask(text: str, *, preserve_backtick_identifiers: bool = False) -> bytearray:
    """Mask strings/comments; optionally keep backtick-quoted identifiers as SQL code."""
    mask = bytearray(b"\x01" * len(text))
    index = 0
    while index < len(text):
        char = text[index]
        if preserve_backtick_identifiers and char == chr(96):
            # Backticks quote identifiers in MySQL. Keep these positions available for
            # metadata completion while correctly skipping escaped double backticks.
            index += 1
            while index < len(text):
                if text[index] == chr(96):
                    if index + 1 < len(text) and text[index + 1] == chr(96):
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            continue
        if char in ("'", '"', chr(96)):
            quote = char
            mask[index] = 0
            index += 1
            while index < len(text):
                mask[index] = 0
                if text[index] == "\\" and index + 1 < len(text):
                    mask[index + 1] = 0
                    index += 2
                    continue
                if text[index] == quote:
                    if index + 1 < len(text) and text[index + 1] == quote:
                        mask[index + 1] = 0
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            continue

        is_line_comment = char == "#" or (
            text.startswith("--", index)
            and (index + 2 >= len(text) or text[index + 2].isspace())
        )
        if is_line_comment:
            end = text.find("\n", index)
            end = len(text) if end < 0 else end
            mask[index:end] = b"\x00" * (end - index)
            index = end
            continue

        if text.startswith("/*", index):
            closing = text.find("*/", index + 2)
            end = len(text) if closing < 0 else closing + 2
            mask[index:end] = b"\x00" * (end - index)
            index = end
            continue

        index += 1
    return mask


def _completion_query_scope_texts(text: str, cursor_position: int) -> tuple[str, ...]:
    """Return current-query and enclosing-query SQL with child subqueries hidden.

    This is intentionally a small lexical scope finder, not a MySQL parser. Query
    blocks are recognized only when a balanced parenthesis begins with SELECT,
    WITH, or VALUES. A table alias from a sibling subquery is therefore not visible,
    while correlated outer aliases remain available as the lookup walks outward.
    """
    bounded_cursor = max(0, min(int(cursor_position), len(text)))
    structure_mask = _sql_code_mask(text)
    open_stack: list[int] = []
    pairs: list[tuple[int, int]] = []
    statement_terminators: list[int] = []

    for index, character in enumerate(text):
        if not structure_mask[index]:
            continue
        if character == "(":
            open_stack.append(index)
        elif character == ")" and open_stack:
            pairs.append((open_stack.pop(), index))
        elif character == ";" and not open_stack:
            statement_terminators.append(index)

    statement_start = 0
    statement_end = len(text)
    for terminator in statement_terminators:
        if terminator < bounded_cursor:
            statement_start = terminator + 1
        elif terminator >= bounded_cursor:
            statement_end = terminator
            break

    def starts_query_block(opening: int, closing: int) -> bool:
        body = "".join(
            text[position] if structure_mask[position] else " "
            for position in range(opening + 1, closing)
        ).lstrip()
        return re.match(r"(?:SELECT|WITH|VALUES)\b", body, re.IGNORECASE) is not None

    enclosing_queries = [
        (opening, closing)
        for opening, closing in pairs
        if statement_start <= opening < bounded_cursor <= closing < statement_end
        and starts_query_block(opening, closing)
    ]
    enclosing_queries.sort(key=lambda pair: pair[0], reverse=True)

    ranges: list[tuple[int, int]] = []
    for opening, closing in enclosing_queries:
        candidate = (opening + 1, closing)
        if candidate not in ranges:
            ranges.append(candidate)
    outer_statement = (statement_start, statement_end)
    if outer_statement not in ranges:
        ranges.append(outer_statement)

    text_mask = _sql_code_mask(text, preserve_backtick_identifiers=True)
    scopes: list[str] = []
    for start, end in ranges:
        characters = [
            text[position] if text_mask[position] else " "
            for position in range(start, end)
        ]
        # Keep each scope local: hide nested SELECT/WITH/VALUES blocks and their
        # delimiters so aliases from child or sibling subqueries cannot leak out.
        for opening, closing in pairs:
            if start <= opening < closing < end and starts_query_block(opening, closing):
                left = opening - start
                right = closing - start + 1
                characters[left:right] = [" "] * (right - left)
        scopes.append("".join(characters))
    return tuple(scopes)


def _python_index_from_utf16(text: str, utf16_position: int) -> int:
    """Translate a Qt cursor offset (UTF-16 code units) to a Python string index."""
    units = 0
    for index, char in enumerate(text):
        if units >= utf16_position:
            return index
        units += 2 if ord(char) > 0xFFFF else 1
    return len(text)


def _qt_position_from_python_index(text: str, python_index: int) -> int:
    """Translate a Python string index to a Qt cursor offset in UTF-16 code units."""
    bounded_index = max(0, min(python_index, len(text)))
    return sum(2 if ord(char) > 0xFFFF else 1 for char in text[:bounded_index])


def _cursor_is_in_sql_code(
    text: str, cursor_position: int, *, allow_backtick_identifier: bool = False
) -> bool:
    """Return whether the caret is in SQL code, with an optional identifier-aware backtick path.

    Completion can run inside an open backtick-quoted identifier because users often type
    those names incrementally. Other callers (such as bracket auto-pairing) retain the
    stricter default, where quoted text is not treated as code.
    """
    prefix = text[:max(0, min(cursor_position, len(text)))]
    quote: str | None = None
    line_comment = False
    block_comment = False
    index = 0
    while index < len(prefix):
        char = prefix[index]
        if line_comment:
            if char == "\n":
                line_comment = False
            index += 1
            continue
        if block_comment:
            if prefix.startswith("*/", index):
                block_comment = False
                index += 2
            else:
                index += 1
            continue
        if quote is not None:
            if char == "\\" and index + 1 < len(prefix):
                index += 2
                continue
            if char == quote:
                if index + 1 < len(prefix) and prefix[index + 1] == quote:
                    index += 2
                    continue
                quote = None
            index += 1
            continue
        if char == chr(96) and allow_backtick_identifier:
            # A doubled backtick escapes a backtick in a MySQL quoted identifier.
            # An unfinished identifier is still a valid place to offer completion.
            index += 1
            while index < len(prefix):
                if prefix[index] == chr(96):
                    if index + 1 < len(prefix) and prefix[index + 1] == chr(96):
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            continue
        if char in ("'", '"', chr(96)):
            quote = char
            index += 1
            continue
        if char == "#" or (
            prefix.startswith("--", index)
            and (index + 2 >= len(prefix) or prefix[index + 2].isspace())
        ):
            line_comment = True
            index += 1
            continue
        if prefix.startswith("/*", index):
            block_comment = True
            index += 2
            continue
        index += 1
    return quote is None and not line_comment and not block_comment


def _matching_bracket_positions(text: str, cursor_position: int) -> tuple[int, int] | None:
    """Return the opening/closing bracket positions adjacent to the cursor, if paired."""
    left = cursor_position - 1
    right = cursor_position
    if 0 <= left < len(text) and text[left] in _BRACKET_PAIRS:
        candidate = left
    elif 0 <= right < len(text) and text[right] in _CLOSING_BRACKETS:
        candidate = right
    elif 0 <= right < len(text) and text[right] in _BRACKET_PAIRS:
        candidate = right
    elif 0 <= left < len(text) and text[left] in _CLOSING_BRACKETS:
        candidate = left
    else:
        return None

    code_mask = _sql_code_mask(text)
    if not code_mask[candidate]:
        return None

    char = text[candidate]
    if char in _BRACKET_PAIRS:
        stack = [char]
        for position in range(candidate + 1, len(text)):
            if not code_mask[position]:
                continue
            current = text[position]
            if current in _BRACKET_PAIRS:
                stack.append(current)
            elif current in _CLOSING_BRACKETS:
                if not stack or _BRACKET_PAIRS[stack[-1]] != current:
                    return None
                stack.pop()
                if not stack:
                    return (candidate, position)
        return None

    stack = [char]
    for position in range(candidate - 1, -1, -1):
        if not code_mask[position]:
            continue
        current = text[position]
        if current in _CLOSING_BRACKETS:
            stack.append(current)
        elif current in _BRACKET_PAIRS:
            if not stack or _BRACKET_PAIRS[current] != stack[-1]:
                return None
            stack.pop()
            if not stack:
                return (position, candidate)
    return None


class SqlHighlighter(QSyntaxHighlighter):
    """Comment-aware SQL highlighting, including comments spanning multiple lines."""

    def __init__(self, document, theme: str = "dark"):
        super().__init__(document)
        alternatives = "|".join(
            re.escape(word) for word in sorted(SQL_KEYWORDS, key=len, reverse=True)
        )
        self._keyword_pattern = re.compile(r"\b(?:" + alternatives + r")\b", re.I)
        self._string_pattern = re.compile(
            r"""'(?:''|\\.|[^'])*'|"(?:\"\"|\\.|[^"])*\""""
        )
        self._number_pattern = re.compile(r"\b\d+(?:\.\d+)?\b")
        self._function_pattern = re.compile(r"\b[A-Za-z_$][\w$]*(?=\s*\()")
        self._line_comment_pattern = re.compile(r"--(?=\s|$)[^\r\n]*|#[^\r\n]*")
        self.theme_name = "dark"
        self.rules = []
        self._comment_format = QTextCharFormat()
        self.set_theme(theme)

    def set_theme(self, theme: str) -> None:
        """Update syntax colors without changing the document or cursor."""
        name = resolve_theme(theme)
        palette = EDITOR_PALETTES[name]

        keyword = QTextCharFormat()
        keyword.setForeground(QColor(palette["keyword"]))
        keyword.setFontWeight(QFont.Weight.DemiBold)

        string = QTextCharFormat()
        string.setForeground(QColor(palette["string"]))

        number = QTextCharFormat()
        number.setForeground(QColor(palette["number"]))

        function = QTextCharFormat()
        function.setForeground(QColor(palette["function"]))

        comment = QTextCharFormat()
        comment.setForeground(QColor(palette["comment"]))
        comment.setFontItalic(True)
        self._comment_format = comment
        self.rules = [
            (self._keyword_pattern, keyword),
            (self._string_pattern, string),
            (self._number_pattern, number),
            (self._function_pattern, function),
            (self._line_comment_pattern, comment),
        ]
        self.theme_name = name
        self.rehighlight()

    def highlightBlock(self, text: str) -> None:
        for pattern, style in self.rules:
            for match in pattern.finditer(text):
                self.setFormat(match.start(), match.end() - match.start(), style)
        self._highlight_block_comments(text)

    def _highlight_block_comments(self, text: str) -> None:
        start = 0
        if self.previousBlockState() == 1:
            end = text.find("*/")
            if end < 0:
                self.setFormat(0, len(text), self._comment_format)
                self.setCurrentBlockState(1)
                return
            self.setFormat(0, end + 2, self._comment_format)
            start = end + 2
        while True:
            opening = text.find("/*", start)
            if opening < 0:
                self.setCurrentBlockState(0)
                return
            closing = text.find("*/", opening + 2)
            if closing < 0:
                self.setFormat(opening, len(text) - opening, self._comment_format)
                self.setCurrentBlockState(1)
                return
            self.setFormat(opening, closing + 2 - opening, self._comment_format)
            start = closing + 2


class LineNumberArea(QWidget):
    def __init__(self, editor: SqlEditor):
        super().__init__(editor)
        self.editor = editor
        self.setAccessibleName("SQL editor line numbers and bookmarks")
        self.setAccessibleDescription(
            "Click a line number to toggle a bookmark. Use Ctrl+F2 to toggle, "
            "F2 for the next bookmark, and Shift+F2 for the previous bookmark."
        )
        self.setToolTip("Click to toggle a bookmark on this line.")

    def sizeHint(self):
        return QSize(self.editor.line_number_area_width(), 0)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            block = self.editor.block_at_gutter_y(event.position().y())
            if block.isValid():
                self.editor.toggle_bookmark(block.blockNumber())
                event.accept()
                return
        super().mousePressEvent(event)

    def paintEvent(self, event):
        self.editor.paint_line_numbers(event)


class SqlEditor(QPlainTextEdit):
    """SQL editor with Ctrl+Space and inline MySQL/schema-name completion."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._theme_name = "dark"
        self._theme_palette = EDITOR_PALETTES["dark"]
        self._tab_width_spaces = 4
        self._line_numbers_visible = True
        self._current_line_highlight_enabled = True
        self._bookmarks: list[QTextCursor] = []
        self.line_number_area = LineNumberArea(self)
        self.highlighter = SqlHighlighter(self.document())
        self.setObjectName("sqlEditor")
        self.setAccessibleName("SQL query editor")
        self.setAccessibleDescription(
            "Write MySQL queries here. Press Ctrl+Space to open completion and Ctrl+/ to toggle "
            "MySQL line comments on the current line or selected lines. Use Alt+Up/Down to move "
            "lines, Ctrl+Shift+D to duplicate lines, Tab/Shift+Tab to indent or outdent selected "
            "lines, Ctrl+G to go to a line/column, F6/Shift+F6 to navigate SQL statements, "
            "and Ctrl+F2/F2/Shift+F2 to manage bookmarks. Click the line-number gutter to toggle "
            "a bookmark; Ctrl+Shift+E selects the current SQL statement. Enter preserves "
            "indentation; matching brackets are highlighted."
        )
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        font = QFont("Cascadia Code")
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setPointSize(10)
        self.setFont(font)
        self.set_tab_width(4)
        self.setPlaceholderText(
            "-- Write a query after connecting to MySQL.\n"
            "SELECT table_name\nFROM information_schema.tables\n"
            "WHERE table_schema = DATABASE()\nORDER BY table_name;"
        )

        self._extra_completion_words: set[str] = set()
        self._completion_databases: set[str] = set()
        self._completion_tables: set[str] = set()
        self._completion_columns_by_table: dict[str, set[str]] = {}
        self._completion_tables_by_schema: dict[str, set[str]] = {}
        self._completion_columns_by_schema_and_table: dict[str, dict[str, set[str]]] = {}
        self._completion_active_schema = ""
        self._completion_model = QStringListModel(self)
        self._completer = QCompleter(self._completion_model, self)
        self._completer.setWidget(self)
        self._completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self._completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._completer.setFilterMode(Qt.MatchFlag.MatchStartsWith)
        self._completer.setMaxVisibleItems(14)
        self._completer.setWrapAround(False)
        self._completer.popup().setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # The editor must retain strong keyboard focus while the popup is visible.
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._completer.activated.connect(self.insert_completion)
        self._refresh_completions()

        self.blockCountChanged.connect(self.update_line_number_area_width)
        self.updateRequest.connect(self.update_line_number_area)
        self.cursorPositionChanged.connect(self.highlight_current_line)
        self.document().contentsChanged.connect(self.line_number_area.update)
        self.update_line_number_area_width(0)
        self.highlight_current_line()

    @property
    def theme_name(self) -> str:
        return self._theme_name

    @property
    def theme_palette(self) -> dict[str, str]:
        return dict(self._theme_palette)

    def set_editor_theme(self, theme: str) -> None:
        """Apply theme colors to syntax formats and custom-painted editor surfaces."""
        name = resolve_theme(theme)
        self._theme_name = name
        self._theme_palette = EDITOR_PALETTES[name]
        self.highlighter.set_theme(name)
        self.line_number_area.update()
        self.highlight_current_line()

    def set_tab_width(self, width: int) -> None:
        """Apply the configured indentation width to both tabs and automatic indentation."""
        self._tab_width_spaces = normalize_tab_width(width)
        space_width = max(1, self.fontMetrics().horizontalAdvance(" "))
        self.setTabStopDistance(space_width * self._tab_width_spaces)

    def set_line_numbers_visible(self, visible: bool) -> None:
        """Show or hide the line-number gutter without changing the SQL document."""
        self._line_numbers_visible = bool(visible)
        self.line_number_area.setVisible(self._line_numbers_visible)
        self.update_line_number_area_width(0)
        self.line_number_area.update()

    def set_current_line_highlight_enabled(self, enabled: bool) -> None:
        """Enable or disable the current-line background while preserving bracket matches."""
        self._current_line_highlight_enabled = bool(enabled)
        self.highlight_current_line()

    def set_cursor_line_column(self, line: int, column: int) -> tuple[int, int] | None:
        """Move the caret to a one-based line/column, clamping columns to the line end.

        Line numbers outside the current document and columns below one are rejected.
        Column positions use the same Qt text-position units as the editor status display.
        """
        try:
            target_line = int(line)
            target_column = int(column)
        except (TypeError, ValueError, OverflowError):
            return None
        if target_line < 1 or target_line > self.blockCount() or target_column < 1:
            return None

        block = self.document().findBlockByNumber(target_line - 1)
        if not block.isValid():
            return None
        end_cursor = QTextCursor(block)
        end_cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        maximum_column = max(1, end_cursor.positionInBlock() + 1)
        actual_column = min(target_column, maximum_column)

        cursor = QTextCursor(block)
        cursor.setPosition(block.position() + actual_column - 1)
        self.setTextCursor(cursor)
        self.ensureCursorVisible()
        self.highlight_current_line()
        return target_line, actual_column

    def select_current_statement(self) -> bool:
        """Select the complete parser-defined statement under the caret.

        Leading/trailing whitespace and the statement delimiter are excluded.
        MySQL client DELIMITER directives are interpreted by the same boundary
        scanner used for execution; malformed scripts raise ScriptParseError.
        """
        source = self.toPlainText()
        spans = list(iter_statement_spans(source))
        if not spans:
            return False

        position = _python_index_from_utf16(source, self.textCursor().position())
        active = next(
            (span for span in spans if span.start <= position <= span.start + len(span.sql)),
            None,
        )
        if active is None:
            active = next((span for span in spans if span.start > position), None)
        if active is None:
            active = next(
                (span for span in reversed(spans) if span.start + len(span.sql) < position),
                None,
            )
        if active is None:
            return False

        start = _qt_position_from_python_index(source, active.start)
        end = _qt_position_from_python_index(source, active.start + len(active.sql))
        cursor = QTextCursor(self.document())
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        self.setTextCursor(cursor)
        self.ensureCursorVisible()
        self.highlight_current_line()
        return True

    def navigate_statement(self, direction: int) -> bool:
        """Move to the adjacent SQL statement using the MySQL script delimiter scanner.

        The editor does not execute or modify SQL. DELIMITER directives are interpreted
        exactly as they are for script execution, so a stored-program body is one stop.
        Returns False at either end of the script; malformed directives raise ValueError.
        """
        if direction not in (-1, 1):
            return False

        source = self.toPlainText()
        spans = list(iter_statement_spans(source))
        if not spans:
            return False

        current_position = _python_index_from_utf16(
            source,
            self.textCursor().position(),
        )
        active_index = next(
            (
                index
                for index, span in enumerate(spans)
                if span.start <= current_position <= span.end
            ),
            None,
        )

        if active_index is not None:
            target_index = active_index + direction
        elif direction > 0:
            target_index = next(
                (
                    index
                    for index, span in enumerate(spans)
                    if span.start > current_position
                ),
                len(spans),
            )
        else:
            preceding = [
                index
                for index, span in enumerate(spans)
                if span.end < current_position
            ]
            target_index = preceding[-1] if preceding else -1

        if target_index < 0 or target_index >= len(spans):
            return False

        target_position = _qt_position_from_python_index(
            source,
            spans[target_index].start,
        )
        cursor = QTextCursor(self.document())
        cursor.setPosition(target_position)
        self.setTextCursor(cursor)
        self.ensureCursorVisible()
        self.highlight_current_line()
        return True

    @staticmethod
    def _safe_identifiers(words) -> set[str]:
        """Normalize optional metadata without treating strings as character iterables."""
        if words is None:
            return set()
        if isinstance(words, (str, bytes)):
            candidates = (words,)
        else:
            try:
                candidates = iter(words)
            except TypeError:
                return set()

        safe: set[str] = set()
        for word in candidates:
            # Database identifiers are text. Do not turn malformed values such as
            # None into plausible names like "None" by stringifying arbitrary objects.
            if not isinstance(word, str):
                continue
            if _IDENTIFIER_COMPLETION.fullmatch(word):
                safe.add(word)
        return safe

    def set_completion_words(self, words) -> None:
        """Backwards-compatible setter for safe schema/result identifiers."""
        self._extra_completion_words = self._safe_identifiers(words)
        self._refresh_completions()

    def set_completion_context(
        self, *, databases=(), tables=(), columns_by_table=None,
        extra_words=(), active_schema: str = "", tables_by_schema=None,
        columns_by_schema_and_table=None,
    ) -> None:
        """Set bounded schema metadata used for context-sensitive suggestions."""
        self._completion_databases = self._safe_identifiers(databases)
        self._completion_tables = self._safe_identifiers(tables)
        raw_columns_by_table = (
            columns_by_table if isinstance(columns_by_table, dict) else {}
        )
        self._completion_columns_by_table = {
            str(table): self._safe_identifiers(columns)
            for table, columns in raw_columns_by_table.items()
            if _IDENTIFIER_COMPLETION.fullmatch(str(table))
        }
        self._completion_active_schema = str(active_schema or "")
        self._completion_tables_by_schema = {}
        if isinstance(tables_by_schema, dict):
            for schema, schema_tables in tables_by_schema.items():
                schema_name = str(schema)
                if _IDENTIFIER_COMPLETION.fullmatch(schema_name):
                    self._completion_tables_by_schema[schema_name] = self._safe_identifiers(
                        schema_tables
                    )
        self._completion_columns_by_schema_and_table = {}
        if isinstance(columns_by_schema_and_table, dict):
            for schema, schema_columns in columns_by_schema_and_table.items():
                schema_name = str(schema)
                if not _IDENTIFIER_COMPLETION.fullmatch(schema_name):
                    continue
                if not isinstance(schema_columns, dict):
                    continue
                self._completion_columns_by_schema_and_table[schema_name] = {
                    str(table): self._safe_identifiers(columns)
                    for table, columns in schema_columns.items()
                    if _IDENTIFIER_COMPLETION.fullmatch(str(table))
                }
        self._extra_completion_words = self._safe_identifiers(extra_words)
        self._refresh_completions()

    def _tables_for_schema(self, schema: str) -> set[str]:
        """Return only the table/view names cached for this exact schema."""
        key = str(schema or "").casefold()
        if key == self._completion_active_schema.casefold():
            return set(self._completion_tables)
        for known_schema, tables in self._completion_tables_by_schema.items():
            if known_schema.casefold() == key:
                return set(tables)
        return set()

    def _columns_for_schema_table(self, schema: str, table: str) -> set[str]:
        """Resolve columns for a schema/table pair without crossing schema boundaries."""
        schema_key = str(schema or "").casefold()
        table_key = str(table or "").casefold()
        for known_schema, tables in self._completion_columns_by_schema_and_table.items():
            if known_schema.casefold() != schema_key:
                continue
            for known_table, columns in tables.items():
                if known_table.casefold() == table_key:
                    return set(columns)
            # The schema was loaded, but column metadata for this object is unavailable.
            return set()

        active_schema = self._completion_active_schema.casefold()
        if schema_key and active_schema and schema_key != active_schema:
            return set()
        for known_table, columns in self._completion_columns_by_table.items():
            if known_table.casefold() == table_key:
                return set(columns)
        return set()

    def _schema_table_available(self, schema: str, table: str) -> bool:
        """Check a table against metadata for the requested schema, not a name collision."""
        schema_key = str(schema or "").casefold()
        table_key = str(table or "").casefold()
        known_schemas = (
            set(self._completion_tables_by_schema)
            | set(self._completion_columns_by_schema_and_table)
        )
        for known_schema in known_schemas:
            if known_schema.casefold() != schema_key:
                continue
            names = set(self._completion_tables_by_schema.get(known_schema, set()))
            names.update(self._completion_columns_by_schema_and_table.get(known_schema, {}))
            return any(name.casefold() == table_key for name in names)

        active_schema = self._completion_active_schema.casefold()
        if schema_key and active_schema and schema_key != active_schema:
            return False
        names = set(self._completion_tables)
        names.update(self._completion_columns_by_table)
        return any(name.casefold() == table_key for name in names)

    def _all_completion_words(self) -> set[str]:
        words = set(SQL_COMPLETIONS)
        words.update(self._extra_completion_words)
        words.update(self._completion_databases)
        words.update(self._completion_tables)
        for columns in self._completion_columns_by_table.values():
            words.update(columns)
        return words

    def completion_words(self) -> tuple[str, ...]:
        """Expose all available suggestions for regression tests and diagnostics."""
        return tuple(sorted(self._all_completion_words(), key=str.casefold))

    def _table_for_qualifier(self, qualifier: str) -> tuple[str, str] | None:
        """Resolve a table or alias in the local query scope, then correlated outer scopes."""
        key = qualifier.strip("`").replace("``", "`").casefold()
        sql = self.toPlainText()
        cursor_position = min(
            _python_index_from_utf16(sql, self.textCursor().position()), len(sql)
        )

        reserved = {
            "AS", "JOIN", "LEFT", "RIGHT", "INNER", "OUTER", "CROSS", "STRAIGHT_JOIN",
            "WHERE", "ON", "USING", "GROUP", "ORDER", "HAVING", "LIMIT", "OFFSET",
            "UNION", "EXCEPT", "INTERSECT", "SET", "VALUES", "FOR", "LOCK", "SELECT",
            "WITH", "LATERAL",
        }
        table_pattern = re.compile(
            r"\b(?:FROM|JOIN)\s+"
            r"((?:`?[A-Za-z_$][A-Za-z0-9_$]*`?\s*\.\s*)?"
            r"`?[A-Za-z_$][A-Za-z0-9_$]*`?)"
            r"(?:\s+(?:AS\s+)?`?([A-Za-z_$][A-Za-z0-9_$]*)`?)?",
            re.IGNORECASE,
        )

        # Resolve the innermost query first. A local declaration shadows outer
        # scopes even when its table metadata is not loaded. Duplicate declarations
        # remain ambiguous rather than falling through to an outer alias.
        for statement in _completion_query_scope_texts(sql, cursor_position):
            resolved: set[tuple[str, str]] = set()
            matching_declarations = 0
            for match in table_pattern.finditer(statement):
                table_ref = re.sub(r"\s", "", match.group(1))
                parts = table_ref.split(".")
                schema = (
                    parts[-2].strip("`")
                    if len(parts) > 1
                    else self._completion_active_schema
                )
                table = parts[-1].strip("`")
                alias = match.group(2)
                declared_qualifier = (
                    alias
                    if alias and alias.upper() not in reserved
                    else table
                )
                if declared_qualifier.casefold() != key:
                    continue

                matching_declarations += 1
                if self._schema_table_available(schema, table):
                    resolved.add((schema, table))

            if matching_declarations:
                if matching_declarations == 1 and len(resolved) == 1:
                    return next(iter(resolved))
                return None

        active_schema = self._completion_active_schema
        if self._schema_table_available(active_schema, qualifier):
            return (active_schema, qualifier.strip("`").replace("``", "`"))
        return None

    def _referenced_tables_in_current_statement(self) -> set[str]:
        """Return known tables in visible query scopes, excluding sibling subqueries.

        The innermost query scope is included first, followed by its enclosing
        scopes so correlated references remain eligible. Nested child queries are
        masked when their parent scope is scanned. This avoids leaking columns from
        a sibling subquery while keeping the completion logic deliberately lighter
        than a full MySQL semantic engine.
        """
        sql = self.toPlainText()
        cursor_position = min(
            _python_index_from_utf16(sql, self.textCursor().position()), len(sql)
        )

        reserved_aliases = {
            "ALL", "AND", "AS", "BY", "CROSS", "EXCEPT", "FOR", "GROUP",
            "HAVING", "INNER", "INTERSECT", "JOIN", "LEFT", "LIMIT", "LOCK",
            "OFFSET", "ON", "OR", "ORDER", "OUTER", "RIGHT", "SET", "UNION",
            "USE", "USING", "WHERE", "WINDOW", "WITH", "SELECT", "LATERAL",
        }
        table_pattern = re.compile(
            r"\b(?:FROM|JOIN|UPDATE|INTO|REFERENCES|TABLE)\s+"
            r"(?:`?([A-Za-z_$][A-Za-z0-9_$]*)`?\s*\.\s*)?"
            r"`?([A-Za-z_$][A-Za-z0-9_$]*)`?"
            r"(?:\s+(?:AS\s+)?`?([A-Za-z_$][A-Za-z0-9_$]*)`?)?",
            re.IGNORECASE,
        )
        known_tables = {
            name.casefold(): name for name in self._completion_columns_by_table
        }
        referenced: set[str] = set()
        for statement in _completion_query_scope_texts(sql, cursor_position):
            for match in table_pattern.finditer(statement):
                name = known_tables.get(match.group(2).casefold())
                if name is None:
                    continue
                referenced.add(name.casefold())
                alias = match.group(3)
                if alias and alias.upper() not in reserved_aliases:
                    referenced.add(name.casefold())
        return referenced

    def _context_completion_words(self) -> tuple[str, ...]:
        """Choose suggestions for the SQL clause around the cursor without parsing all MySQL."""
        sql = self.toPlainText()
        python_position = _python_index_from_utf16(sql, self.textCursor().position())
        if not _cursor_is_in_sql_code(
            sql, python_position, allow_backtick_identifier=True
        ):
            return ()
        all_words = self._all_completion_words()
        before = sql[:python_position]
        database_context = re.search(
            r"\bUSE\s+`?[A-Za-z_$0-9]*$", before, re.IGNORECASE
        )
        if database_context:
            return tuple(sorted(self._completion_databases or all_words, key=str.casefold))

        schema_qualified = re.search(
            r"(`?[A-Za-z_$][A-Za-z0-9_$]*`?)\s*\.\s*"
            r"(`?[A-Za-z_$][A-Za-z0-9_$]*`?)\s*\.\s*`?[A-Za-z_$0-9]*$",
            before,
        )
        if schema_qualified:
            schema = schema_qualified.group(1).strip("`").replace("``", "`")
            table = schema_qualified.group(2).strip("`").replace("``", "`")
            columns = self._columns_for_schema_table(schema, table)
            return tuple(sorted(columns, key=str.casefold))

        qualified = re.search(
            r"(`?[A-Za-z_$][A-Za-z0-9_$]*`?)\s*\.\s*`?[A-Za-z_$0-9]*$",
            before,
        )
        if qualified:
            qualifier = qualified.group(1).strip("`").replace("``", "`")
            resolved_table = self._table_for_qualifier(qualifier)
            if resolved_table is not None:
                schema, table = resolved_table
                columns = self._columns_for_schema_table(schema, table)
                return tuple(sorted(columns, key=str.casefold))
            if (
                self._completion_active_schema
                and qualifier.casefold() == self._completion_active_schema.casefold()
            ):
                return tuple(sorted(self._tables_for_schema(qualifier), key=str.casefold))
            if any(db.casefold() == qualifier.casefold() for db in self._completion_databases):
                # The requested schema may not be loaded yet. Do not suggest the
                # active schema's unrelated tables or columns as a fallback.
                return tuple(sorted(self._tables_for_schema(qualifier), key=str.casefold))
            # An unknown qualifier must not fall through to unrelated global words.
            return ()

        table_context = re.search(
            r"\b(?:FROM|JOIN|UPDATE|INTO|REFERENCES|TABLE)\s+"
            r"(?:`?[A-Za-z_$][A-Za-z0-9_$]*`?)?$",
            before,
            re.IGNORECASE,
        )
        if table_context:
            tables = self._completion_tables | self._completion_databases
            return tuple(sorted(tables or all_words, key=str.casefold))

        column_context = re.search(
            r"\b(?:SELECT|WHERE|ON|AND|OR|HAVING|SET|BY|RETURNING)\s+[A-Za-z_$0-9]*$",
            before,
            re.IGNORECASE,
        )

        # Keep column suggestions useful after comma-separated expressions such
        # as SELECT a, b; GROUP BY a, b; ORDER BY a, b; and UPDATE ... SET a=1, b.
        # This is intentionally a lightweight context heuristic, not a full parser.
        comma_column_context = False
        if not column_context:
            code_mask = _sql_code_mask(sql[:python_position])
            code_before = "".join(
                character if code_mask[position] else " "
                for position, character in enumerate(sql[:python_position])
            )
            statement_prefix = code_before[code_before.rfind(";") + 1:]
            comma_match = re.search(r",\s*[A-Za-z_$0-9]*$", statement_prefix)
            if comma_match:
                clause_prefix = statement_prefix[:comma_match.start()]
                last_select = max(
                    (
                        match.start()
                        for match in re.finditer(
                            r"\bSELECT\b", clause_prefix, re.IGNORECASE
                        )
                    ),
                    default=-1,
                )
                last_from = max(
                    (
                        match.start()
                        for match in re.finditer(
                            r"\bFROM\b", clause_prefix, re.IGNORECASE
                        )
                    ),
                    default=-1,
                )
                if last_select > last_from:
                    comma_column_context = True
                else:
                    sort_clauses = [
                        match.start()
                        for match in re.finditer(
                            r"\b(?:GROUP|ORDER)\s+BY\b", clause_prefix, re.IGNORECASE
                        )
                    ]
                    last_sort_clause = max(sort_clauses, default=-1)
                    if last_sort_clause > last_from:
                        comma_column_context = True
                    else:
                        set_clauses = [
                            match.start()
                            for match in re.finditer(r"\bSET\b", clause_prefix, re.IGNORECASE)
                        ]
                        last_set = max(set_clauses, default=-1)
                        where_after_set = (
                            last_set >= 0
                            and re.search(r"\bWHERE\b", clause_prefix[last_set:], re.IGNORECASE)
                            is not None
                        )
                        if last_set >= 0 and not where_after_set:
                            comma_column_context = True

        if column_context or comma_column_context:
            columns = set(self._extra_completion_words)
            referenced_tables = self._referenced_tables_in_current_statement()
            for table, table_columns in self._completion_columns_by_table.items():
                if not referenced_tables or table.casefold() in referenced_tables:
                    columns.update(table_columns)
            return tuple(sorted(set(SQL_COMPLETIONS) | columns, key=str.casefold))

        return tuple(sorted(all_words, key=str.casefold))

    def _refresh_completions(self) -> None:
        self._completion_model.setStringList(
            sorted(self._all_completion_words(), key=str.casefold)
        )

    def _completion_prefix(self) -> str:
        cursor = self.textCursor()
        cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        return cursor.selectedText()

    def _show_completion(self, force: bool = False) -> None:
        prefix = self._completion_prefix()
        if not force and len(prefix) < 2:
            self._completer.popup().hide()
            return
        self._completion_model.setStringList(list(self._context_completion_words()))
        self._completer.setCompletionPrefix(prefix)
        popup = self._completer.popup()
        if self._completer.completionCount() == 0:
            popup.hide()
            return
        popup.setCurrentIndex(self._completer.completionModel().index(0, 0))
        rectangle = self.cursorRect()
        rectangle.setWidth(
            popup.sizeHintForColumn(0) + popup.verticalScrollBar().sizeHint().width()
        )
        self._completer.complete(rectangle)

    def insert_completion(self, completion: str) -> None:
        if self._completer.widget() is not self:
            return
        cursor = self.textCursor()
        text = self.toPlainText()
        python_position = _python_index_from_utf16(text, cursor.position())

        # Select the identifier token explicitly instead of relying on Qt's
        # WordUnderCursor at punctuation boundaries such as a closing backtick.
        start = end = python_position
        while start > 0 and re.fullmatch(r"[A-Za-z0-9_$]", text[start - 1]):
            start -= 1
        while end < len(text) and re.fullmatch(r"[A-Za-z0-9_$]", text[end]):
            end += 1

        if start < end:
            cursor.setPosition(_qt_position_from_python_index(text, start))
            cursor.setPosition(
                _qt_position_from_python_index(text, end),
                QTextCursor.MoveMode.KeepAnchor,
            )
        else:
            cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        cursor.insertText(completion)
        self.setTextCursor(cursor)

    def _accept_current_completion(self) -> bool:
        """Insert the selected suggestion, with a deterministic first-item fallback."""
        completion_model = self._completer.completionModel()
        index = self._completer.popup().currentIndex()
        if not index.isValid():
            index = completion_model.index(0, 0)
        if not index.isValid():
            self._completer.popup().hide()
            return False
        value = index.data()
        if value is None:
            self._completer.popup().hide()
            return False
        self.insert_completion(str(value))
        self._completer.popup().hide()
        return True

    def _insert_newline_with_indentation(self) -> None:
        """Carry leading whitespace and indent one level after common SQL block openers."""
        cursor = self.textCursor()
        current_line = cursor.block().text()
        prefix = current_line[:cursor.positionInBlock()]
        leading = re.match(r"[ \t]*", current_line).group(0)
        trimmed = prefix.rstrip()
        opens_block = trimmed.endswith("(") or bool(re.search(
            r"\b(?:BEGIN|THEN|ELSE|CASE|LOOP|REPEAT|WHILE|DO)\s*$",
            trimmed,
            re.IGNORECASE,
        ))
        indent = leading + (" " * self._tab_width_spaces if opens_block else "")
        cursor.beginEditBlock()
        cursor.insertText("\n" + indent)
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self.ensureCursorVisible()
        self.highlight_current_line()

    def bookmarked_line_numbers(self) -> tuple[int, ...]:
        """Return sorted one-based bookmark lines, discarding invalid document cursors."""
        lines: set[int] = set()
        valid: list[QTextCursor] = []
        for bookmark in self._bookmarks:
            block = bookmark.block()
            if not bookmark.isNull() and block.isValid():
                valid.append(bookmark)
                lines.add(block.blockNumber() + 1)
        self._bookmarks = valid
        return tuple(sorted(lines))

    def toggle_bookmark(self, block_number: int | None = None) -> bool:
        """Toggle a bookmark on a document block; return True when one was added."""
        block = (
            self.document().findBlockByNumber(int(block_number))
            if block_number is not None
            else self.textCursor().block()
        )
        if not block.isValid():
            return False

        target_line = block.blockNumber()
        for index, bookmark in enumerate(self._bookmarks):
            if not bookmark.isNull() and bookmark.blockNumber() == target_line:
                self._bookmarks.pop(index)
                self.line_number_area.update()
                return False

        bookmark = QTextCursor(block)
        bookmark.setKeepPositionOnInsert(False)
        self._bookmarks.append(bookmark)
        self._bookmarks.sort(key=lambda item: item.blockNumber() if not item.isNull() else -1)
        self.line_number_area.update()
        return True

    def navigate_bookmark(self, direction: int) -> bool:
        """Move to the adjacent bookmark without wrapping around the document."""
        if direction not in (-1, 1):
            return False
        self.bookmarked_line_numbers()
        current_line = self.textCursor().blockNumber()
        ordered = sorted(
            (bookmark for bookmark in self._bookmarks if not bookmark.isNull() and bookmark.block().isValid()),
            key=lambda item: item.blockNumber(),
        )
        candidates = (
            [bookmark for bookmark in ordered if bookmark.blockNumber() > current_line]
            if direction > 0
            else [bookmark for bookmark in reversed(ordered) if bookmark.blockNumber() < current_line]
        )
        if not candidates:
            return False

        target = QTextCursor(candidates[0])
        target.clearSelection()
        self.setTextCursor(target)
        self.ensureCursorVisible()
        self.highlight_current_line()
        self.line_number_area.update()
        return True

    def line_number_area_width(self) -> int:
        if not self._line_numbers_visible:
            return 0
        digits = max(2, len(str(max(1, self.blockCount()))))
        # Reserve a compact marker lane before the right-aligned line numbers.
        return 30 + self.fontMetrics().horizontalAdvance("9") * digits

    def block_at_gutter_y(self, y: float):
        """Return the visible QTextBlock under a line-number gutter click."""
        block = self.firstVisibleBlock()
        top = self.blockBoundingGeometry(block).translated(self.contentOffset()).top()
        while block.isValid():
            height = self.blockBoundingRect(block).height()
            bottom = top + height
            if block.isVisible() and top <= y < bottom:
                return block
            block = block.next()
            top = bottom
            if top > self.line_number_area.height():
                break
        return self.document().findBlockByNumber(-1)

    def update_line_number_area_width(self, _):
        self.setViewportMargins(self.line_number_area_width(), 0, 0, 0)

    def update_line_number_area(self, rect, dy):
        if dy:
            self.line_number_area.scroll(0, dy)
        else:
            self.line_number_area.update(0, rect.y(), self.line_number_area.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self.update_line_number_area_width(0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        content = self.contentsRect()
        self.line_number_area.setGeometry(
            QRect(content.left(), content.top(), self.line_number_area_width(), content.height())
        )

    def paint_line_numbers(self, event):
        if not self._line_numbers_visible:
            return
        painter = QPainter(self.line_number_area)
        painter.fillRect(event.rect(), QColor(self._theme_palette["gutter_background"]))
        bookmarked_lines = set(self.bookmarked_line_numbers())
        block = self.firstVisibleBlock()
        number = block.blockNumber()
        top = int(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + int(self.blockBoundingRect(block).height())
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                if number + 1 in bookmarked_lines:
                    marker_size = 6
                    marker_top = int(top + (self.fontMetrics().height() - marker_size) / 2)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(self._theme_palette["keyword"]))
                    painter.drawEllipse(4, marker_top, marker_size, marker_size)
                    painter.setBrush(Qt.BrushStyle.NoBrush)

                color = (
                    self._theme_palette["gutter_active_text"]
                    if number == self.textCursor().blockNumber()
                    else self._theme_palette["gutter_text"]
                )
                painter.setPen(QColor(color))
                painter.drawText(
                    12, top, self.line_number_area.width() - 20, self.fontMetrics().height(),
                    Qt.AlignmentFlag.AlignRight, str(number + 1),
                )
            block = block.next()
            top = bottom
            bottom = top + int(self.blockBoundingRect(block).height())
            number += 1

    def highlight_current_line(self):
        selections = []
        if not self.isReadOnly() and self._current_line_highlight_enabled:
            line_selection = QTextEdit.ExtraSelection()
            line_selection.format.setBackground(
                QColor(self._theme_palette["current_line_background"])
            )
            line_selection.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
            line_selection.cursor = self.textCursor()
            line_selection.cursor.clearSelection()
            selections.append(line_selection)

        # Bracket matching remains visible when current-line highlighting is disabled.
        matched = _matching_bracket_positions(
            self.toPlainText(), self.textCursor().position()
        )
        if matched is not None:
            for position in matched:
                bracket_selection = QTextEdit.ExtraSelection()
                bracket_selection.format.setBackground(
                    QColor(self._theme_palette["bracket_background"])
                )
                bracket_selection.format.setForeground(
                    QColor(self._theme_palette["bracket_foreground"])
                )
                bracket_selection.format.setFontWeight(QFont.Weight.Bold)
                bracket_selection.cursor = QTextCursor(self.document())
                bracket_selection.cursor.setPosition(position)
                bracket_selection.cursor.setPosition(
                    position + 1, QTextCursor.MoveMode.KeepAnchor
                )
                selections.append(bracket_selection)

        self.setExtraSelections(selections)

    def _handle_bracket_typing(self, event) -> bool:
        """Auto-pair SQL brackets in code, wrap selections, and skip existing closers."""
        if self.isReadOnly():
            return False
        modifiers = event.modifiers()
        forbidden = (
            Qt.KeyboardModifier.ControlModifier
            | Qt.KeyboardModifier.AltModifier
            | Qt.KeyboardModifier.MetaModifier
        )
        if modifiers & forbidden:
            return False

        typed = event.text()
        if typed not in _BRACKET_PAIRS and typed not in _CLOSING_BRACKETS:
            return False

        cursor = self.textCursor()
        text = self.toPlainText()
        qt_position = cursor.selectionStart() if cursor.hasSelection() else cursor.position()
        position = _python_index_from_utf16(text, qt_position)
        if not _cursor_is_in_sql_code(text, position):
            return False

        if typed in _BRACKET_PAIRS:
            closing = _BRACKET_PAIRS[typed]
            cursor.beginEditBlock()
            if cursor.hasSelection():
                start = cursor.selectionStart()
                end = cursor.selectionEnd()
                cursor.setPosition(end)
                cursor.insertText(closing)
                cursor.setPosition(start)
                cursor.insertText(typed)
                cursor.setPosition(end + 1)
            else:
                cursor.insertText(typed + closing)
                cursor.setPosition(qt_position + 1)
            cursor.endEditBlock()
            self.setTextCursor(cursor)
            self.ensureCursorVisible()
            self.highlight_current_line()
            return True

        # Typing a closer already placed by pairing moves over it instead of duplicating it.
        if position < len(text) and text[position] == typed:
            code_mask = _sql_code_mask(text)
            if code_mask[position]:
                cursor.setPosition(qt_position + 1)
                self.setTextCursor(cursor)
                self.highlight_current_line()
                return True
        return False

    def _toggle_line_comments(self) -> bool:
        """Toggle MySQL line comments on the current line or selected block.

        The edit is a single undo operation. Original indentation, selection direction,
        and cursor positions relative to the SQL text are preserved.
        """
        cursor = self.textCursor()
        document = self.document()
        selection_start = cursor.selectionStart()
        selection_end = cursor.selectionEnd()
        has_selection = cursor.hasSelection()
        last_position = max(selection_start, selection_end - 1) if has_selection else cursor.position()

        probe = QTextCursor(document)
        probe.setPosition(selection_start)
        first_block = probe.block()
        probe.setPosition(last_position)
        last_block = probe.block()

        blocks = []
        block = first_block
        while block.isValid():
            blocks.append(block)
            if block == last_block:
                break
            block = block.next()
        if not blocks:
            return False

        source_lines = [block.text() for block in blocks]
        indentation = [len(line) - len(line.lstrip(" \t")) for line in source_lines]
        bodies = [line[offset:] for line, offset in zip(source_lines, indentation, strict=True)]
        already_commented = all(
            body.startswith("-- ") or body.startswith("--\t")
            for body in bodies
        )
        delta = -3 if already_commented else 3

        edits = []
        position_changes = []
        for line_block, line, offset, body in zip(
            blocks, source_lines, indentation, bodies, strict=True
        ):
            marker_position = line_block.position() + offset
            if already_commented:
                changed_line = line[:offset] + body[3:]
                # Positions at or after the original SQL text shift left with the removed prefix.
                threshold = marker_position + 3
            else:
                changed_line = line[:offset] + "-- " + body
                # A cursor at the first SQL character follows that character after insertion.
                threshold = marker_position
            edits.append((line_block, changed_line))
            position_changes.append((threshold, delta))

        def map_position(
            original_position: int, *, keep_left_edge: bool = False
        ) -> int:
            mapped = original_position
            for threshold, change in position_changes:
                at_boundary = original_position == threshold
                if original_position > threshold or (
                    at_boundary and (change < 0 or not keep_left_edge)
                ):
                    mapped += change
            return max(0, min(mapped, document.characterCount() - 1))

        anchor = cursor.anchor()
        position = cursor.position()
        anchor_is_left_edge = has_selection and anchor == selection_start
        position_is_left_edge = has_selection and position == selection_start
        edit_cursor = QTextCursor(document)
        edit_cursor.beginEditBlock()
        try:
            for line_block, changed_line in reversed(edits):
                edit_cursor.setPosition(line_block.position())
                edit_cursor.setPosition(
                    line_block.position() + line_block.length() - 1,
                    QTextCursor.MoveMode.KeepAnchor,
                )
                edit_cursor.insertText(changed_line)
        finally:
            edit_cursor.endEditBlock()

        restored = QTextCursor(document)
        restored.setPosition(
            map_position(anchor, keep_left_edge=anchor_is_left_edge)
        )
        restored.setPosition(
            map_position(position, keep_left_edge=position_is_left_edge),
            QTextCursor.MoveMode.KeepAnchor,
        )
        self.setTextCursor(restored)
        self.ensureCursorVisible()
        self.highlight_current_line()
        return True

    @staticmethod
    def _utf16_length(value: str) -> int:
        """Return the number of UTF-16 code units used by Qt cursor positions."""
        return sum(2 if ord(character) > 0xFFFF else 1 for character in value)

    def _selected_line_bounds(self) -> tuple[int, int]:
        """Return inclusive document blocks touched by the active selection.

        When a selection ends at column zero of a later block, that block is
        only the exclusive boundary; the preceding block is the last selected line.
        """
        cursor = self.textCursor()
        if not cursor.hasSelection():
            block = self.document().findBlock(cursor.position())
            return block.blockNumber(), block.blockNumber()

        first = self.document().findBlock(cursor.selectionStart())
        last = self.document().findBlock(cursor.selectionEnd())
        if last.isValid() and cursor.selectionEnd() == last.position():
            previous = last.previous()
            if previous.isValid():
                last = previous
        return first.blockNumber(), last.blockNumber()

    def _replace_lines_preserving_cursor(
        self,
        lines: list[str],
        map_line,
        map_column,
    ) -> None:
        """Replace document lines as one undo step and restore UTF-16 cursor positions."""
        original_lines = self.toPlainText().split("\n")
        cursor = self.textCursor()
        endpoints = (cursor.anchor(), cursor.position())
        endpoint_locations = []
        for position in endpoints:
            block = self.document().findBlock(position)
            line_number = max(0, min(block.blockNumber(), len(original_lines) - 1))
            column = max(0, position - block.position())
            endpoint_locations.append((line_number, column))

        def absolute_position(line_number: int, column: int) -> int:
            if line_number >= len(lines):
                return sum(self._utf16_length(line) for line in lines) + len(lines) - 1
            bounded_line = max(0, line_number)
            preceding = sum(self._utf16_length(line) + 1 for line in lines[:bounded_line])
            return preceding + min(max(0, column), self._utf16_length(lines[bounded_line]))

        mapped = []
        for line_number, column in endpoint_locations:
            target_line = max(0, min(map_line(line_number, column), len(lines)))
            target_column = max(0, map_column(line_number, column))
            mapped.append(absolute_position(target_line, target_column))

        new_text = "\n".join(lines)
        if new_text == self.toPlainText():
            return

        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        try:
            edit.select(QTextCursor.SelectionType.Document)
            edit.insertText(new_text)
        finally:
            edit.endEditBlock()

        restored = QTextCursor(self.document())
        restored.setPosition(min(mapped[0], self.document().characterCount() - 1))
        restored.setPosition(
            min(mapped[1], self.document().characterCount() - 1),
            QTextCursor.MoveMode.KeepAnchor,
        )
        self.setTextCursor(restored)
        self.ensureCursorVisible()
        self.highlight_current_line()

    def indent_selected_lines(self) -> bool:
        """Indent every line touched by the selection as one undoable edit."""
        lines = self.toPlainText().split("\n")
        start, end = self._selected_line_bounds()
        prefix = " " * self._tab_width_spaces
        updated = list(lines)
        for line_number in range(start, end + 1):
            updated[line_number] = prefix + updated[line_number]

        def map_column(line_number: int, column: int) -> int:
            # A selection anchored at column zero should continue to include the
            # newly inserted indentation, rather than jumping past the prefix.
            if start <= line_number <= end and column > 0:
                return column + len(prefix)
            return column

        self._replace_lines_preserving_cursor(updated, lambda line, _column: line, map_column)
        return True

    def outdent_selected_lines(self) -> bool:
        """Remove one indentation level from each selected line as one undoable edit."""
        lines = self.toPlainText().split("\n")
        start, end = self._selected_line_bounds()
        updated = list(lines)
        removed_by_line: dict[int, int] = {}
        for line_number in range(start, end + 1):
            line = updated[line_number]
            if line.startswith("\t"):
                removed = 1
            else:
                removed = min(
                    self._tab_width_spaces,
                    len(line) - len(line.lstrip(" ")),
                )
            removed_by_line[line_number] = removed
            updated[line_number] = line[removed:]

        def map_column(line_number: int, column: int) -> int:
            removed = removed_by_line.get(line_number, 0)
            return max(0, column - removed)

        self._replace_lines_preserving_cursor(updated, lambda line, _column: line, map_column)
        return True

    def duplicate_lines(self) -> bool:
        """Duplicate the active line or selected line block below itself."""
        lines = self.toPlainText().split("\n")
        start, end = self._selected_line_bounds()
        count = end - start + 1
        copied = lines[start : end + 1]
        updated = lines[: end + 1] + copied + lines[end + 1 :]

        def map_line(line_number: int, _column: int) -> int:
            return line_number + count if line_number >= start else line_number

        self._replace_lines_preserving_cursor(
            updated,
            map_line,
            lambda _line, column: column,
        )
        return True

    def move_lines(self, direction: int) -> bool:
        """Move the active line or selected line block one position up or down."""
        if direction not in (-1, 1):
            return False
        lines = self.toPlainText().split("\n")
        start, end = self._selected_line_bounds()
        if direction < 0:
            if start == 0:
                return False
            updated = (
                lines[: start - 1]
                + lines[start : end + 1]
                + [lines[start - 1]]
                + lines[end + 1 :]
            )

            def map_line(line_number: int, column: int) -> int:
                if start <= line_number <= end:
                    return line_number - 1
                if line_number == start - 1:
                    return end
                if line_number == end + 1 and column == 0:
                    return end
                return line_number
        else:
            if end >= len(lines) - 1:
                return False
            updated = (
                lines[:start]
                + [lines[end + 1]]
                + lines[start : end + 1]
                + lines[end + 2 :]
            )

            def map_line(line_number: int, column: int) -> int:
                if start <= line_number <= end:
                    return line_number + 1
                if line_number == end + 1 and column == 0:
                    return end + 2
                if line_number == end + 1:
                    return start
                return line_number

        self._replace_lines_preserving_cursor(
            updated,
            map_line,
            lambda _line, column: column,
        )
        return True

    def keyPressEvent(self, event):
        key = event.key()
        popup = self._completer.popup()
        modifiers = event.modifiers()
        if key == Qt.Key.Key_F2:
            popup.hide()
            if modifiers & Qt.KeyboardModifier.ControlModifier:
                self.toggle_bookmark()
            elif modifiers & Qt.KeyboardModifier.ShiftModifier:
                self.navigate_bookmark(-1)
            elif modifiers == Qt.KeyboardModifier.NoModifier:
                self.navigate_bookmark(1)
            else:
                super().keyPressEvent(event)
                return
            event.accept()
            return
        if (
            key in (Qt.Key.Key_Slash, Qt.Key.Key_Question)
            and modifiers & Qt.KeyboardModifier.ControlModifier
        ):
            popup.hide()
            self._toggle_line_comments()
            event.accept()
            return
        if (
            key == Qt.Key.Key_D
            and modifiers & Qt.KeyboardModifier.ControlModifier
            and modifiers & Qt.KeyboardModifier.ShiftModifier
        ):
            popup.hide()
            self.duplicate_lines()
            event.accept()
            return
        if (
            modifiers & Qt.KeyboardModifier.AltModifier
            and key in (Qt.Key.Key_Up, Qt.Key.Key_Down)
        ):
            popup.hide()
            self.move_lines(-1 if key == Qt.Key.Key_Up else 1)
            event.accept()
            return
        if key == Qt.Key.Key_Space and modifiers & Qt.KeyboardModifier.ControlModifier:
            self._show_completion(force=True)
            event.accept()
            return
        if popup.isVisible():
            if key == Qt.Key.Key_Escape:
                popup.hide()
                event.accept()
                return
            if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                model = self._completer.completionModel()
                count = model.rowCount()
                if count:
                    current = popup.currentIndex()
                    row = current.row() if current.isValid() else 0
                    delta = -1 if key == Qt.Key.Key_Up else 1
                    popup.setCurrentIndex(model.index(max(0, min(count - 1, row + delta)), 0))
                event.accept()
                return
            if key in (Qt.Key.Key_Enter, Qt.Key.Key_Return, Qt.Key.Key_Tab):
                self._accept_current_completion()
                event.accept()
                return
            if key == Qt.Key.Key_Backtab:
                popup.hide()
                event.accept()
                return
        if not popup.isVisible() and self._handle_bracket_typing(event):
            event.accept()
            return
        if (
            key in (Qt.Key.Key_Enter, Qt.Key.Key_Return)
            and not self.textCursor().hasSelection()
        ):
            self._insert_newline_with_indentation()
            event.accept()
            return
        if key == Qt.Key.Key_Backtab or (
            key == Qt.Key.Key_Tab
            and modifiers & Qt.KeyboardModifier.ShiftModifier
        ):
            self.outdent_selected_lines()
            event.accept()
            return
        if key == Qt.Key.Key_Tab and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            cursor = self.textCursor()
            if cursor.hasSelection():
                self.indent_selected_lines()
                event.accept()
                return
            cursor.insertText(" " * self._tab_width_spaces)
            self.setTextCursor(cursor)
            event.accept()
            return
        super().keyPressEvent(event)
        typed = event.text()
        if typed and (typed[-1].isalnum() or typed[-1] in "_$"):
            self._show_completion()
