"""Undo / redo history of a model, kept as snapshots (Model.to_dict()).

Every change to the model pushes a snapshot of the new state. Undo steps back to
the previous snapshot, redo forward again. Snapshots are plain dicts, so the
history also knows whether the current state is the one last saved.
"""

import copy
from typing import List, Optional


class UndoHistory:
    def __init__(self, state: dict, limit: int = 200):
        self.limit = limit
        self.reset(state)

    def reset(self, state: dict, saved: bool = True) -> None:
        """Start a new history (new, opened, generated or imported model)."""
        self._states: List[dict] = [copy.deepcopy(state)]
        self._index = 0
        self._saved: Optional[int] = 0 if saved else None

    def push(self, state: dict) -> bool:
        """Record the state after a change. Returns False if nothing changed."""
        if state == self._states[self._index]:
            return False
        del self._states[self._index + 1:]          # a new change drops the redo steps
        if self._saved is not None and self._saved > self._index:
            self._saved = None
        self._states.append(copy.deepcopy(state))
        self._index += 1
        if len(self._states) > self.limit:          # forget the oldest step
            self._states.pop(0)
            self._index -= 1
            self._saved = None if self._saved in (None, 0) else self._saved - 1
        return True

    @property
    def can_undo(self) -> bool:
        return self._index > 0

    @property
    def can_redo(self) -> bool:
        return self._index < len(self._states) - 1

    def undo(self) -> Optional[dict]:
        """The previous state, or None when there is nothing to undo."""
        if not self.can_undo:
            return None
        self._index -= 1
        return copy.deepcopy(self._states[self._index])

    def redo(self) -> Optional[dict]:
        if not self.can_redo:
            return None
        self._index += 1
        return copy.deepcopy(self._states[self._index])

    def mark_saved(self) -> None:
        self._saved = self._index

    @property
    def is_saved(self) -> bool:
        """True when the current state is the one last saved (or opened)."""
        return self._saved == self._index
