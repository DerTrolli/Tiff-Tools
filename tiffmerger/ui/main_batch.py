"""Batch mode of the merge tool: many dropped scans are grouped into drawings and processed
one after the other. Mixed into ``MainWindow``; uses its project, busy runner and widgets."""
from __future__ import annotations

import os

from PySide6.QtWidgets import QMessageBox

from ..core import batch as batchmod
from ..core import compose
from ..core.model import Project
from ..i18n import tr
from ..i18n import tr_n as _pl
from .widgets import exec_choice
from .workers import load_files_job


class BatchMixin:
    # =====================================================================================
    # batch mode: many dropped scans -> drawings, processed one after the other
    # =====================================================================================
    def _detect_batch(self, paths: list[str]) -> None:
        drawings, singles = batchmod.group_by_name(paths)

        def finish(content):
            ds, rest = list(drawings), list(singles)
            if content is not None:
                ds += content[0]
                rest = content[1]
            if len(ds) < 2:
                self._load_direct(paths)
            else:
                self._offer_batch(ds, rest, paths)

        if len(singles) >= 2:
            def run(progress, cancel):
                res = batchmod.group_by_content(singles, progress, cancel)
                if cancel():
                    raise compose.Cancelled()
                return res
            self._run_busy(run, tr("Sorting the scans into drawings…"), finish)
        else:
            finish(None)

    def _load_direct(self, paths: list[str]) -> None:
        n = len(paths)
        self._run_busy(load_files_job(paths), _pl(n, "Loading {n} file…", "Loading {n} files…"),
                       self._on_loaded)

    def _offer_batch(self, drawings: list, rest: list[str], paths: list[str]) -> None:
        lines = []
        for d in drawings:
            files = ", ".join(os.path.basename(f) for f in d.files)
            lines.append(f"  •  {d.name}   ({files})" + ("  – " + tr("matched by content") if d.by_content else ""))
        text = "\n".join(lines)
        if rest:
            text += "\n\n" + tr("Not assigned (opened on their own at the end): ") + \
                ", ".join(os.path.basename(f) for f in rest)
        box = QMessageBox(self)
        box.setWindowTitle(tr("Several drawings recognised"))
        box.setText(tr("<b>{n} drawings recognised.</b> Process them one after the other?", n=len(drawings)))
        box.setInformativeText(text)
        one_by_one = box.addButton(tr("One after the other"), QMessageBox.ButtonRole.AcceptRole)
        together = box.addButton(tr("Load all together"), QMessageBox.ButtonRole.NoRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(one_by_one)
        choice = exec_choice(box, {"one": one_by_one, "together": together})
        if choice == "one":
            self.start_batch(list(drawings) + [batchmod.Drawing(os.path.splitext(os.path.basename(f))[0], [f])
                                               for f in rest])
        elif choice == "together":
            self._load_direct(paths)

    def start_batch(self, drawings: list) -> None:
        self.batch = list(drawings)
        self.batch_states.clear()
        self.batch_saved.clear()
        self.batch_idx = -1
        self.batch_bar.show()
        self.open_batch(0)

    def _update_batch_bar(self) -> None:
        if not self.batch:
            self.batch_bar.hide()
            return
        self.batch_bar.set_state([d.name for d in self.batch], [len(d.files) for d in self.batch],
                                 self.batch_idx, set(self.batch_saved))
        self.batch_bar.show()

    def _stash_batch(self) -> None:
        if 0 <= self.batch_idx < len(self.batch) and self.project.layers:
            self.batch_states[self.batch_idx] = {
                "project": self.project.to_json(), "step": self.step, "selected": self.selected_id,
                "target": self.target_id, "dirty": self.dirty}

    def open_batch(self, i: int) -> None:
        if not (0 <= i < len(self.batch)) or self._busy_job is not None:
            return
        if i == self.batch_idx and self.project.layers:
            return
        if self.match_mode:
            self.exit_match_mode(False)
        self._stash_batch()
        self._reset_project(Project())
        self.batch_idx = i
        self._update_batch_bar()
        st = self.batch_states.get(i)
        if st is not None:
            def after():
                self.dirty = st.get("dirty", True)
                if i in self.batch_saved:
                    self.last_export = self.batch_saved[i]
                    self.page_export.result.set(tr("<b>Already saved</b> as {name}",
                                                   name=os.path.basename(self.batch_saved[i])),
                                                "success", tr("Open folder"))
                self.page_export.refresh()
            self._restore_from(st, after)
        else:
            self._batch_autoalign = True
            self.load_paths(self.batch[i].files)

    def batch_next(self) -> None:
        n = len(self.batch)
        order = list(range(self.batch_idx + 1, n)) + list(range(0, self.batch_idx))
        for j in order:
            if j not in self.batch_saved:
                self.open_batch(j)
                return
        QMessageBox.information(self, tr("Batch finished"), tr("All {n} drawings are saved.", n=n))
        self.end_batch(ask=False)

    def end_batch(self, ask: bool = True) -> None:
        if not self.batch:
            return
        if ask:
            self._stash_batch()
            open_ = [d.name for i, d in enumerate(self.batch) if i not in self.batch_saved]
            if open_:
                if QMessageBox.question(
                        self, tr("End batch"),
                        tr("These drawings have not been saved yet:") + "\n  •  " + "\n  •  ".join(open_)
                        + "\n\n" + tr("End the batch anyway?"),
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel
                        ) != QMessageBox.StandardButton.Yes:
                    return
        self.batch = []
        self.batch_idx = -1
        self.batch_states.clear()
        self.batch_saved.clear()
        self._batch_autoalign = False
        self.batch_bar.hide()
        self._reset_project(Project())
        self._remove_autosave()

    def batch_default_path(self) -> str | None:
        if not (self.batch and 0 <= self.batch_idx < len(self.batch)):
            return None
        d = self.batch[self.batch_idx]
        ext = ".tif" if self.export_fmt == "tiff" else ".pdf"
        return os.path.join(os.path.dirname(d.files[0]), f"{d.name}_merged{ext}")

    def export_primary(self) -> None:
        """Ctrl+E / big button: quick save in batch mode, otherwise the save dialog."""
        if self.batch_default_path():
            self.quick_save()
        else:
            self.export_now()

    def quick_save(self) -> None:
        path = self.batch_default_path()
        if not path or not self.project.layers:
            return
        if os.path.exists(path) and self.batch_saved.get(self.batch_idx) != path:
            if QMessageBox.question(self, tr("Replace file?"),
                                    tr("{name} already exists. Replace it?", name=os.path.basename(path)),
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel
                                    ) != QMessageBox.StandardButton.Yes:
                return
        self._export_to(path)
