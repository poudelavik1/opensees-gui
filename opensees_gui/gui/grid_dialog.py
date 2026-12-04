"""ETABS-style "Grid data" dialog: X grid, Y grid and story tables."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QGridLayout, QGroupBox,
                               QHBoxLayout, QHeaderView, QLabel, QMessageBox,
                               QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
                               QVBoxLayout)

from ..core.grid import GridLine, GridSystem, Story, letter_label
from .widgets import NumberEdit


def _item(text, editable=True):
    item = QTableWidgetItem(text)
    if not editable:
        item.setFlags(item.flags() & ~Qt.ItemIsEditable)
        item.setForeground(Qt.gray)
    return item


def _table(headers):
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    table.verticalHeader().setVisible(False)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.setMinimumHeight(220)
    return table


class GridDialog(QDialog):
    """Edit grid lines and stories. Uniform spacing fills the tables in one go;
    every ordinate, label, story name and height can then be edited."""

    def __init__(self, grid: GridSystem, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Grid data")
        self._updating = False

        # Quick start: uniform spacing
        quick = QGroupBox("Uniform grid spacing")
        q = QGridLayout(quick)
        self.nx, self.ny, self.ns = QSpinBox(), QSpinBox(), QSpinBox()
        for spin, value in ((self.nx, max(len(grid.x), 1)), (self.ny, max(len(grid.y), 1)),
                            (self.ns, max(len(grid.stories) - 1, 1))):
            spin.setRange(1, 200)
            spin.setValue(value)
        self.dx = NumberEdit(self._spacing(grid.x))
        self.dy = NumberEdit(self._spacing(grid.y))
        heights = [b.elevation - a.elevation for a, b in zip(grid.stories, grid.stories[1:])]
        self.dh = NumberEdit(heights[0] if heights else 3.5)
        q.addWidget(QLabel("Number of X grid lines"), 0, 0)
        q.addWidget(self.nx, 0, 1)
        q.addWidget(QLabel("spacing"), 0, 2)
        q.addWidget(self.dx, 0, 3)
        q.addWidget(QLabel("Number of Y grid lines"), 1, 0)
        q.addWidget(self.ny, 1, 1)
        q.addWidget(QLabel("spacing"), 1, 2)
        q.addWidget(self.dy, 1, 3)
        q.addWidget(QLabel("Number of stories"), 2, 0)
        q.addWidget(self.ns, 2, 1)
        q.addWidget(QLabel("story height"), 2, 2)
        q.addWidget(self.dh, 2, 3)
        fill = QPushButton("Fill tables")
        fill.setToolTip("Replace the tables below with an evenly spaced grid")
        fill.clicked.connect(self._fill_uniform)
        q.addWidget(fill, 0, 4, 3, 1)

        # Tables
        self.x_table = _table(["Grid ID", "X ordinate"])
        self.y_table = _table(["Grid ID", "Y ordinate"])
        self.s_table = _table(["Story", "Height", "Elevation"])
        self.s_table.itemChanged.connect(self._story_edited)

        tables = QHBoxLayout()
        tables.addWidget(self._box("X grid lines", self.x_table, self._add_x, self._delete_rows))
        tables.addWidget(self._box("Y grid lines", self.y_table, self._add_y, self._delete_rows))
        tables.addWidget(self._box("Stories (top first)", self.s_table, self._add_story,
                                   self._delete_stories), 3)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(quick)
        layout.addLayout(tables)
        layout.addWidget(QLabel("Edit any cell. Story elevations follow from the heights; "
                                "edit the Base elevation to move the whole building."))
        layout.addWidget(buttons)
        self.resize(820, 560)
        self._load(grid)

    # ----------------------------------------------------------- helpers
    @staticmethod
    def _spacing(lines):
        return lines[1].ordinate - lines[0].ordinate if len(lines) > 1 else 6.0

    def _box(self, title, table, add, delete):
        box = QGroupBox(title)
        v = QVBoxLayout(box)
        v.addWidget(table)
        row = QHBoxLayout()
        add_btn, del_btn = QPushButton("Add"), QPushButton("Delete")
        add_btn.clicked.connect(add)
        del_btn.clicked.connect(lambda: delete(table))
        row.addWidget(add_btn)
        row.addWidget(del_btn)
        v.addLayout(row)
        return box

    def _load(self, grid):
        for table, lines in ((self.x_table, grid.x), (self.y_table, grid.y)):
            table.setRowCount(0)
            for g in lines:
                self._append_line(table, g.label, g.ordinate)
        self._updating = True
        self.s_table.setRowCount(0)
        stories = sorted(grid.stories, key=lambda s: s.elevation)
        for k, s in enumerate(reversed(stories)):   # top first, like ETABS
            below = stories[len(stories) - 2 - k] if k < len(stories) - 1 else None
            self._insert_story_row(self.s_table.rowCount(), s.name,
                                   None if below is None else s.elevation - below.elevation,
                                   s.elevation)
        self._updating = False

    @staticmethod
    def _append_line(table, label, ordinate):
        r = table.rowCount()
        table.insertRow(r)
        table.setItem(r, 0, _item(label))
        table.setItem(r, 1, _item(f"{ordinate:g}"))

    def _insert_story_row(self, row, name, height, elevation):
        self.s_table.insertRow(row)
        self.s_table.setItem(row, 0, _item(name))
        is_base = height is None
        self.s_table.setItem(row, 1, _item("" if is_base else f"{height:g}", not is_base))
        self.s_table.setItem(row, 2, _item(f"{elevation:g}", is_base))

    # ----------------------------------------------------------- actions
    def _fill_uniform(self):
        base = self._base_elevation()
        self._load(GridSystem.uniform(self.nx.value(), self.dx.value(), self.ny.value(),
                                      self.dy.value(), self.ns.value(), self.dh.value(),
                                      base))

    def _add_line(self, table, label_for):
        rows = table.rowCount()
        values = [self._number(table, r, 1) for r in range(rows)]
        values = [v for v in values if v is not None]
        step = values[-1] - values[-2] if len(values) > 1 else 6.0
        self._append_line(table, label_for(rows), (values[-1] + step) if values else 0.0)

    def _add_x(self):
        self._add_line(self.x_table, letter_label)

    def _add_y(self):
        self._add_line(self.y_table, lambda i: str(i + 1))

    def _add_story(self):
        top_height = self._number(self.s_table, 0, 1) if self.s_table.rowCount() > 1 else None
        height = top_height or self.dh.value() or 3.5
        n = self.s_table.rowCount()
        self._updating = True
        self._insert_story_row(0, f"Story{n}", height, 0.0)
        self._updating = False
        self._recompute_elevations()

    @staticmethod
    def _delete_rows(table):
        for r in sorted({i.row() for i in table.selectedIndexes()}, reverse=True):
            table.removeRow(r)

    def _delete_stories(self, table):
        base = table.rowCount() - 1
        for r in sorted({i.row() for i in table.selectedIndexes()}, reverse=True):
            if r != base:  # the Base level stays
                table.removeRow(r)
        self._recompute_elevations()

    def _story_edited(self, item):
        if not self._updating and item.column() in (1, 2):
            self._recompute_elevations()

    def _base_elevation(self):
        rows = self.s_table.rowCount()
        return (self._number(self.s_table, rows - 1, 2) or 0.0) if rows else 0.0

    def _recompute_elevations(self):
        """Elevation of each story = base elevation + heights of the stories below."""
        self._updating = True
        rows = self.s_table.rowCount()
        elevation = self._base_elevation()
        for r in range(rows - 2, -1, -1):
            elevation += self._number(self.s_table, r, 1) or 0.0
            self.s_table.setItem(r, 2, _item(f"{elevation:g}", False))
        self._updating = False

    @staticmethod
    def _number(table, row, col):
        item = table.item(row, col)
        try:
            return float(item.text()) if item else None
        except ValueError:
            return None

    # ------------------------------------------------------------ result
    def grid(self) -> GridSystem:
        """The grid in the tables. Raises ValueError on a bad cell."""
        def lines(table, name):
            out = []
            for r in range(table.rowCount()):
                label = (table.item(r, 0).text() if table.item(r, 0) else "").strip()
                value = self._number(table, r, 1)
                if not label or value is None:
                    raise ValueError(f"{name} grid row {r + 1} needs a label and a number.")
                out.append(GridLine(label, value))
            return out

        stories = []
        for r in range(self.s_table.rowCount()):
            name = (self.s_table.item(r, 0).text() if self.s_table.item(r, 0) else "").strip()
            elevation = self._number(self.s_table, r, 2)
            if not name or elevation is None:
                raise ValueError(f"Story row {r + 1} needs a name and a valid height.")
            if r < self.s_table.rowCount() - 1 and (self._number(self.s_table, r, 1) or 0) <= 0:
                raise ValueError(f"Story '{name}' needs a positive height.")
            stories.append(Story(name, elevation))
        grid = GridSystem(lines(self.x_table, "X"), lines(self.y_table, "Y"), stories)
        grid.sort()
        problems = grid.problems()
        if problems:
            raise ValueError("\n".join(problems))
        return grid

    def accept(self):
        try:
            self.grid()
        except ValueError as exc:
            QMessageBox.warning(self, "Grid data", str(exc))
            return
        super().accept()
