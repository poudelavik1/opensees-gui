"""Live view of the OpenSeesPy script the model will produce, and editing it.

The text is regenerated on every model change. New or changed lines flash
green, and the lines belonging to the selected object are highlighted.

Edit makes the script editable (live updates pause). Done applies the edited
script to the model, Cancel throws the edits away, Execute runs the script as it
is in the panel (edited or not) and shows its results.
"""

import difflib
import re

from PySide6.QtCore import QRegularExpression, Qt, QTimer, Signal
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
    apply_requested = Signal(str)      # Done: the edited script, to apply to the model
    execute_requested = Signal(str)    # Execute: the script as it is in the panel

    def __init__(self, parent=None):
        super().__init__(parent)
        self.editing = False
        self._model = None
        self._selection = None
        self.editor = QPlainTextEdit()
        self.editor.setReadOnly(True)
        self.editor.setLineWrapMode(QPlainTextEdit.NoWrap)
        font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        font.setPointSize(9)
        self.editor.setFont(font)
        self.highlighter = PythonHighlighter(self.editor.document())

        self.status = QLabel()
        self.status.setWordWrap(True)          # long messages wrap instead of widening
        self.status.setMinimumWidth(60)        # the whole panel
        copy = QPushButton("Copy")
        copy.setToolTip("Copy the whole script to the clipboard")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.editor.toPlainText()))

        self.edit_button = QPushButton("Edit")
        self.edit_button.setToolTip("Edit the script here; live updates pause until Done "
                                    "or Cancel")
        self.edit_button.clicked.connect(self.start_editing)
        self.done_button = QPushButton("Done")
        self.done_button.setToolTip("Apply the edited script to the model (Ctrl+Z undoes it)")
        self.done_button.clicked.connect(lambda: self.apply_requested.emit(
            self.editor.toPlainText()))
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setToolTip("Throw the edits away and show the live script again")
        self.cancel_button.clicked.connect(self.cancel_editing)
        self.execute_button = QPushButton("Execute")
        self.execute_button.setToolTip("Run the script as it is here (edited or not) and "
                                       "show its results")
        self.execute_button.clicked.connect(lambda: self.execute_requested.emit(
            self.editor.toPlainText()))

        bar = QHBoxLayout()
        bar.addWidget(self.status, 1)
        for button in (self.edit_button, self.done_button, self.cancel_button,
                       self.execute_button, copy):
            bar.addWidget(button)
        self._show_buttons()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addLayout(bar)
        layout.addWidget(self.editor)

        self._changed_lines: list[int] = []
        self._selected_lines: list[int] = []
        self._flash_timer = QTimer(self, singleShot=True, interval=FLASH_MS)
        self._flash_timer.timeout.connect(self._end_flash)

    # ------------------------------------------------------------ editing
    def _show_buttons(self):
        self.edit_button.setVisible(not self.editing)
        self.done_button.setVisible(self.editing)
        self.cancel_button.setVisible(self.editing)
        self.editor.setReadOnly(not self.editing)
        self.editor.setStyleSheet("QPlainTextEdit { background: #fffdf2; }"
                                  if self.editing else "")

    def start_editing(self):
        self.editing = True
        self._show_buttons()
        self._changed_lines, self._selected_lines = [], []
        self._apply_highlights()
        self.status.setText("Editing - live updates paused. Done applies the edits to "
                            "the model; Cancel throws them away.")
        self.status.setStyleSheet("color: #b45309;")
        self.editor.setFocus()

    def finish_editing(self):
        """After Done worked (or on Cancel): back to the live script."""
        self.editing = False
        self._show_buttons()
        if self._model is not None:
            self.editor.setPlainText("")          # regenerate in full, no flash
            self.update_code(self._model, self._selection)

    def cancel_editing(self):
        self.finish_editing()

    # ------------------------------------------------------------------
    def update_code(self, model: Model, selection=None):
        self._model, self._selection = model, selection
        if self.editing:                # keep the user's text while they edit
            return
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
        self._selection = selection
        if self.editing:
            return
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
