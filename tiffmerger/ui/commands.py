"""Undo support: every edit is a before/after snapshot of the (pixel-free) project state."""
from __future__ import annotations

from typing import Callable

from PySide6.QtGui import QUndoCommand

from ..core.model import Project, ProjectState

_MERGE_ID = 4242


class SnapshotCommand(QUndoCommand):
    """The change is already applied when the command is pushed; the first redo() is a no-op."""

    def __init__(self, project: Project, before: ProjectState, after: ProjectState, text: str,
                 on_restore: Callable[[], None], merge_key=None):
        super().__init__(text)
        self.project = project
        self.before = before
        self.after = after
        self.on_restore = on_restore
        self.merge_key = merge_key
        self._first = True

    def id(self) -> int:  # noqa: A003 - Qt API
        return _MERGE_ID if self.merge_key is not None else -1

    def mergeWith(self, other: QUndoCommand) -> bool:
        if not isinstance(other, SnapshotCommand) or other.merge_key is None or other.merge_key != self.merge_key:
            return False
        self.after = other.after
        return True

    def redo(self) -> None:
        if self._first:
            self._first = False
            return
        self.project.restore(self.after)
        self.on_restore()

    def undo(self) -> None:
        self.project.restore(self.before)
        self.on_restore()
