"""Small reusable widgets."""

from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import QLineEdit


class NumberEdit(QLineEdit):
    """A line edit for floats that accepts scientific notation (e.g. 2e8)."""

    def __init__(self, value: float = 0.0, parent=None):
        super().__init__(parent)
        validator = QDoubleValidator(self)
        validator.setNotation(QDoubleValidator.ScientificNotation)
        self.setValidator(validator)
        self.setValue(value)

    def value(self) -> float:
        try:
            return float(self.text())
        except ValueError:
            return 0.0

    def setValue(self, value: float) -> None:
        self.setText(format(float(value), ".6g"))
