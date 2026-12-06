"""Live view of the OpenSeesPy script the model will produce.

The text is regenerated on every model change. New or changed lines flash
green, and the lines belonging to the selected object are highlighted.
"""

import difflib
import re

from PySide6.QtCore import QRegularExpression, Qt, QTimer
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QGuiApplication,
                           QSyntaxHighlighter, QTextCharFormat, QTextCursor,
                           QTextFormat)
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
                               QTextEdit, QVBoxLayout, QWidget)

from ..codegen import generate_script
from ..core.model import Model
from .viewport import normalize_selection

CHANGED_COLOR = QColor("#d8f3dc")
SELECTED_COLOR = QColor("#ffe8d6")
FLASH_MS = 1500


def _fmt(color, bold=False, italic=False):
    f = QTextCharFormat()
    f.setForeground(QColor(color))
    if bold:
        f.setFontWeight(QFont.Bold)
    f.setFontItalic(italic)
    return f


class PythonHighlighter(QSyntaxHighlighter):
    KEYWORDS = ("import", "from", "def", "for", "in", "if", "else", "return",
                "lambda", "and", "or", "not", "True", "False", "None")

    def __init__(self, document):
        super().__init__(document)
        self.rules = [
            (QRegularExpression(r"\b(" + "|".join(self.KEYWORDS) + r")\b"), _fmt("#7c3aed", bold=True)),
            (QRegularExpression(r"\bops\.\w+"), _fmt("#1d4ed8")),
            (QRegularExpression(r"\b\w+(?=\()"), _fmt("#0f766e")),
            (QRegularExpression(r"\b-?\d+(\.\d+)?([eE][-+]?\d+)?\b"), _fmt("#b45309")),
            (QRegularExpression(r"'[^']*'"), _fmt("#15803d")),
            (QRegularExpression(r"#[^\n]*"), _fmt("#6b7280", italic=True)),
        ]
        self.docstring = _fmt("#6b7280", italic=True)

    def highlightBlock(self, text):
        for pattern, fmt in self.rules:
            it = pattern.globalMatch(text)
            while it.hasNext():
                m = it.next()
                self.setFormat(m.capturedStart(), m.capturedLength(), fmt)
        # Triple-quoted docstring spanning several lines.
        inside = self.previousBlockState() == 1
        quotes = text.count('"""')
        if inside or quotes:
            self.setFormat(0, len(text), self.docstring)
        self.setCurrentBlockState(1 if inside != (quotes % 2 == 1) else 0)


class CodePanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.editor = QPlainTextEdit()
        self.editor.setReadOnly(True)
        self.editor.setLineWrapMode(QPlainTextEdit.NoWrap)
        font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        font.setPointSize(9)
        self.editor.setFont(font)
        self.highlighter = PythonHighlighter(self.editor.document())

        self.status = QLabel()
        copy = QPushButton("Copy")
        copy.setToolTip("Copy the whole script to the clipboard")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.editor.toPlainText()))

        bar = QHBoxLayout()
        bar.addWidget(self.status, 1)
        bar.addWidget(copy)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addLayout(bar)
        layout.addWidget(self.editor)

        self._changed_lines: list[int] = []
        self._selected_lines: list[int] = []
        self._flash_timer = QTimer(self, singleShot=True, interval=FLASH_MS)
        self._flash_timer.timeout.connect(self._end_flash)

    # ------------------------------------------------------------------
    def update_code(self, model: Model, selection=None):
        code = generate_script(model, strict=False)
        old = self.editor.toPlainText()
        problems = len(model.validate())
        self.status.setText("Ready to run" if not problems else f"{problems} problem(s) - see top")
        self.status.setStyleSheet(f"color: {'#15803d' if not problems else '#b91c1c'};")

        if code != old:
            self._changed_lines = self._diff_lines(old, code) if old else []
            scroll = self.editor.verticalScrollBar().value()
            self.editor.setPlainText(code)
            self.editor.verticalScrollBar().setValue(scroll)
            if self._changed_lines:
                self._flash_timer.start()
                if not selection:
                    self._scroll_to(self._changed_lines[0])
        self.show_selection(model, selection)

    def show_selection(self, model: Model, selection):
        items = normalize_selection(selection)
        self._selected_lines = sorted({n for item in items for n in self._lines_for(item)})
        if self._selected_lines:
            self._scroll_to(self._selected_lines[0])
        self._apply_highlights()

    # ------------------------------------------------------------------
    @staticmethod
    def _diff_lines(old: str, new: str) -> list[int]:
        a, b = old.splitlines(), new.splitlines()
        lines = []
        for tag, _i1, _i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
            if tag in ("replace", "insert"):
                lines.extend(range(j1, j2))
        return [n for n in lines if not b[n].startswith('"""OpenSeesPy model generated')]

    def _lines_for(self, selection) -> list[int]:
        kind, tag = selection
        patterns = {
            "nodes": [rf"^ops\.node\({tag},", rf"^ops\.fix\({tag},", rf"^ops\.load\({tag},",
                      rf"^beam_column\(\d+, ({tag}, \d+|\d+, {tag}),"],
            "sections": [rf"^# {tag}: ", rf"^sec{tag} = ", rf"^beam_column\(.*, sec{tag},"],
            "elements": [rf"^beam_column\({tag},"],
            "loads": [rf"^# load {tag}$"],
            "member_loads": [rf"^# member load {tag}:"],
        }[kind]
        regexes = [re.compile(p) for p in patterns]
        lines = self.editor.toPlainText().splitlines()
        hits = [i for i, line in enumerate(lines) if any(r.search(line) for r in regexes)]
        if kind in ("loads", "member_loads") and hits:
            hits.append(hits[0] + 1)  # the ops.load / ops.eleLoad line under the comment
        return hits

    def _scroll_to(self, line: int):
        block = self.editor.document().findBlockByNumber(line)
        cursor = QTextCursor(block)
        self.editor.setTextCursor(cursor)
        self.editor.centerCursor()

    def _end_flash(self):
        self._changed_lines = []
        self._apply_highlights()

    def _apply_highlights(self):
        selections = []
        for lines, color in ((self._changed_lines, CHANGED_COLOR),
                             (self._selected_lines, SELECTED_COLOR)):
            for n in lines:
                block = self.editor.document().findBlockByNumber(n)
                if not block.isValid():
                    continue
                sel = QTextEdit.ExtraSelection()
                sel.format.setBackground(color)
                sel.format.setProperty(QTextFormat.FullWidthSelection, True)
                sel.cursor = QTextCursor(block)
                selections.append(sel)
        self.editor.setExtraSelections(selections)
