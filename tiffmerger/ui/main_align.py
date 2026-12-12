"""Alignment in the merge tool: automatic alignment (one pair or all sheets), the film-distortion
check, and the match-points mode. Mixed into ``MainWindow``; uses its project, busy runner and widgets."""
from __future__ import annotations

import traceback

import numpy as np
from PySide6.QtWidgets import QMessageBox

from ..core import align, compose
from ..core import geometry as G
from ..core.model import MatchSet
from ..i18n import num, tr, tr_core
from ..i18n import tr_n as _pl
from .workers import auto_align_chain_job, auto_align_job, flex_job


class AlignMixin:
    # automatic ----------------------------------------------------------------------------
    def auto_align(self) -> None:
        mov, tgt = self.project.layer(self.selected_id), self.project.layer(self.target_id)
        if mov is None or tgt is None:
            return
        inter = G.rect_area(G.intersect(mov.world_bounds(), tgt.world_bounds()))
        small = min(G.rect_area(mov.world_bounds()), G.rect_area(tgt.world_bounds()))
        guess = mov.matrix.copy() if small > 0 and inter > 0.05 * small else None
        self._run_busy(auto_align_job(tgt, mov, guess), tr("Step 1 of 2: looking for matching details…"),
                       lambda r: self._on_auto_aligned(r, mov.id, tgt.id))

    def auto_align_all(self) -> None:
        """Align all sheets automatically: every pair is compared, the strongest landmark
        connections decide which sheet goes onto which; film distortion is corrected per joint."""
        p = self.project
        if len(p.layers) < 2:
            return
        if self.match_mode:
            self.exit_match_mode(False)
        base = p.base() or p.layers[0]
        layers = [base] + [l for l in p.layers if l.id != base.id]
        keys = {l.id: l.base_key() for l in layers}
        n = len(layers)
        self._run_busy(auto_align_chain_job(layers),
                       _pl(n, "Aligning {n} sheet automatically…", "Aligning {n} sheets automatically…")
                       + "\n" + tr("Comparing every part with every other part and correcting film distortion."),
                       lambda res: self._on_chain_aligned(res, keys))

    def _on_chain_aligned(self, result, keys) -> None:
        results, unplaced = result
        p = self.project
        if any(p.layer(i) is None or p.layer(i).base_key() != k for i, k in keys.items()):
            self.toast.show_message(tr("The sheets changed meanwhile – please align again."), "warning")
            return
        before = p.snapshot()
        corrected = 0
        for r in results:
            mov, tgt = p.layer(r["mov"]), p.layer(r["tgt"])
            mov.matrix = np.array(r["matrix"], dtype=np.float64)
            mov.flex = r["warp"]
            if r["warp"] is not None:
                corrected += 1
                dst = [tuple(q) for q in G.apply(G.invert(tgt.matrix), np.array(r["dst"], dtype=np.float64))] \
                    if r["dst"] else []
                mov.match = MatchSet(tgt.id, list(r["src"]), dst, "flexible")
                mov.install_image(r["image"], r["pyramid"])
            else:
                mov.match = None
        self.push_done("Automatic alignment", before)
        self.after_edit(pixels=True)
        self._drafts.clear()
        self._pending_refine = None
        names = [p.layer(i).name for i in unplaced]
        joints = len(results)
        msg = _pl(joints, "<b>Aligned automatically</b> – {n} joint found.",
                  "<b>Aligned automatically</b> – {n} joints found.")
        if corrected:
            msg += " " + _pl(corrected, "Film distortion corrected at {n} joint.",
                             "Film distortion corrected at {n} joints.")
        self.canvas.fit_all()
        self.set_overlay("color")
        self._reset_pivot()
        if names:
            self.selected_id = unplaced[0]
            self.target_id = None
            self._ensure_align_pair(keep_selected=True)
            self._align_action = "match"
            self.page_align.notice.set(
                msg + "<br>" + tr("<b>No overlap found for:</b> {names}. Place it with <b>Match points</b> "
                                  "or by dragging.", names=", ".join(names)),
                "warning", tr("Match points"), primary=True)
        else:
            self._align_action = "check"
            self.page_align.notice.set(msg + " " + tr("Check the overlay: aligned lines turn dark."),
                                       "success", tr("Check at 100 %"))
        self.refresh_inspector()

    def _on_auto_aligned(self, r, mov_id: int, tgt_id: int) -> None:
        mov, tgt = self.project.layer(mov_id), self.project.layer(tgt_id)
        if mov is None or tgt is None:
            return
        if not r.ok or r.matrix is None:
            self.page_align.notice.set(f"<b>{tr_core(r.message)}</b>", "warning", tr("Match points"), primary=True)
            self._align_action = "match"
            return
        dst_local = [tuple(p) for p in G.apply(G.invert(tgt.matrix), r.pairs_dst)] if len(r.pairs_dst) else []
        src = [tuple(p) for p in r.pairs_src]
        had_flex = mov.flex is not None

        def fn():
            mov.matrix = np.array(r.matrix, dtype=np.float64)
            mov.flex = None
            mov.match = MatchSet(tgt.id, src, dst_local, "similarity")
        self.edit("Automatic alignment", fn, pixels=had_flex)
        self._drafts.pop((mov.id, tgt.id), None)
        self._after_alignment(tr("<b>Aligned automatically</b> – {n} matching details. "
                                 "Check the overlay: aligned lines turn dark.", n=r.inliers), "success",
                              mov.id, tgt.id)

    def _after_alignment(self, msg: str, kind: str, mov_id: int | None = None,
                         tgt_id: int | None = None, check: bool = True) -> None:
        self.canvas.fit_all()
        self.set_overlay("color")
        self._reset_pivot()
        self._pending_refine = None
        self._align_action = "check"
        self._align_msg = (msg, kind)
        mov = self.project.layer(mov_id)
        if check and mov is not None and mov.flex is None and hasattr(align, "refine_flexible"):
            self.page_align.notice.set(msg, kind, tr("Check at 100 %"))   # stays if the check is cancelled
            self._check_distortion(mov_id, tgt_id)
        else:
            self.page_align.notice.set(msg, kind, tr("Check at 100 %"))
        self.refresh_inspector()

    def _check_distortion(self, mov_id: int, tgt_id: int) -> None:
        """Measure the remaining (non-rigid) distortion in the background and offer to
        correct it."""
        mov, tgt = self.project.layer(mov_id), self.project.layer(tgt_id)
        if mov is None or tgt is None:
            return
        args = (tgt.image(), tgt.matrix.copy(), tuple(tgt.crop), mov.base_image(), tuple(mov.crop),
                mov.matrix.copy())

        def run(progress, cancel):
            try:
                return align.refine_flexible(*args, progress=progress, cancel=cancel)
            except compose.Cancelled:
                raise
            except Exception:
                traceback.print_exc()
                return None
        # Modal on purpose: the result must not pop up later while the user is already working on.
        self._run_busy(run, tr("Step 2 of 2: checking the film for distortion…"),
                       lambda res: self._on_refine_measured(res, mov_id, tgt_id, args[5]))

    def _on_refine_measured(self, res, mov_id, tgt_id, matrix_used) -> None:
        mov = self.project.layer(mov_id)
        if mov is None or not np.allclose(mov.matrix, matrix_used) or mov.flex is not None:
            return  # the sheet changed meanwhile: result is stale
        msg, kind = getattr(self, "_align_msg", ("", "success"))
        before, after = (getattr(res, "before_rms", 0.0), getattr(res, "after_rms", 0.0)) if res else (0, 0)
        if res is not None and getattr(res, "ok", False) and before > 0.9 and after < before * 0.75:
            tgt = self.project.layer(tgt_id)
            self._pending_refine = (res, mov_id, tgt_id, None if tgt is None else tgt.matrix.copy())
            self._align_action = "refine"
            self.page_align.notice.set(
                tr("<b>Aligned.</b> The film stretched slightly between the two shots – lines are "
                   "off by about {before} px. Correcting it brings that to about {after} px.",
                   before=num(before, 1), after=num(after, 1)),
                "warning", tr("Correct distortion"), primary=True)
            self.toast.show_message(tr("Film distortion found: about {before} px.", before=num(before, 1)),
                                    "warning", tr("Correct distortion"), self.apply_pending_refine, ms=12000)
        else:
            self._align_action = "check"
            self.page_align.notice.set(msg, kind, tr("Check at 100 %"))

    def on_align_notice_action(self) -> None:
        if self._align_action == "match":
            self.enter_match_mode()
        elif self._align_action == "check":
            self.check_overlap_100()
        elif self._align_action == "refine" and self._pending_refine is not None:
            self.apply_pending_refine()

    def apply_pending_refine(self) -> None:
        if self._pending_refine is None:
            return
        res, mov_id, tgt_id, tgt_m = self._pending_refine
        self._pending_refine = None
        tgt = self.project.layer(tgt_id)
        if tgt is None or tgt_m is None or not np.allclose(tgt.matrix, tgt_m):
            return
        msg = tr("<b>Distortion corrected</b> – {before} px → {after} px remaining.",
                 before=num(res.before_rms, 1), after=num(res.after_rms, 1))
        self._apply_flex_result(mov_id, tgt_id, res.matrix, res.warp,
                                [tuple(p) for p in res.pairs_src], [tuple(p) for p in res.pairs_dst],
                                "Correct distortion", msg)

    def check_overlap_100(self) -> None:
        """Zoom to 100 % in the middle of the overlap so the user can judge the alignment."""
        mov, tgt = self.project.layer(self.selected_id), self.project.layer(self.target_id)
        if mov is None:
            return
        c = None
        if tgt is not None:
            inter = G.intersect(mov.world_bounds(), tgt.world_bounds())
            if inter is not None:
                c = ((inter[0] + inter[2]) / 2, (inter[1] + inter[3]) / 2)
        if c is None:
            c = mov.crop_center_world()
        self.set_overlay("color")
        self.canvas.zoom_100()
        self.canvas.center_on_world(*c)

    # match points -------------------------------------------------------------------------
    def enter_match_mode(self) -> None:
        if self.step != "align":
            self.go_step("align")
        mov, tgt = self.project.layer(self.selected_id), self.project.layer(self.target_id)
        if mov is None or tgt is None:
            self.toast.show_message(tr("Load at least two sheets to match points."), "info")
            return
        self.match_mode = True
        mv = self.match_view
        mv.set_layers(tgt, mov)
        mv.set_initial_relation(G.invert(mov.matrix) @ tgt.matrix)
        draft = self._drafts.get((mov.id, tgt.id))
        model = "rigid"
        if draft is not None:
            mv.set_pairs(draft[0], draft[1])
            model = draft[2]
        elif mov.match is not None and mov.match.target_id == tgt.id:
            mv.set_pairs(list(mov.match.src), list(mov.match.dst))
            model = mov.match.model if mov.match.model in ("rigid", "similarity", "perspective", "flexible") else "rigid"
        else:
            mv.set_pairs([], [])
        self.page_match.model.blockSignals(True)
        self.page_match.set_model(model)
        self.page_match.model.blockSignals(False)
        mv.set_snap(self.page_match.snap.isChecked())
        self._match_entry = (mv.pairs(), model, mov.match is not None and mov.match.target_id == tgt.id)
        self.pages.setCurrentWidget(self.page_match)
        self._update_center()
        mv.zoom_to_overlap()
        self.update_fit()

    def _match_layers(self):
        """(moving, target) shown in the match view, if both still exist."""
        mv = self.match_view
        mov, tgt = getattr(mv, "_moving", None), getattr(mv, "_target", None)
        if mov is None or tgt is None or self.project.layer(mov.id) is not mov or self.project.layer(tgt.id) is not tgt:
            return None, None
        return mov, tgt

    def exit_match_mode(self, applied: bool) -> None:
        if not self.match_mode:
            return
        mov, tgt = self._match_layers()
        if not applied and mov is not None and tgt is not None:
            src, dst = self.match_view.pairs()
            if src:
                self._drafts[(mov.id, tgt.id)] = (src, dst, self.page_match.current_model())
        self.match_mode = False
        self.pages.setCurrentWidget(self.page_align)
        self._update_center()
        self.canvas.setFocus()
        self.refresh_inspector()

    def set_snap(self, on: bool) -> None:
        self.match_view.set_snap(on)

    def clear_points(self) -> None:
        self.match_view.clear()

    def _current_fit(self):
        mov, tgt = self._match_layers()
        if mov is None or tgt is None:
            return None, 0
        src, dst = self.match_view.pairs()
        n = len(src)
        model = self.page_match.current_model()
        if n < align.MIN_POINTS[model]:
            return None, n
        dst_world = G.apply(tgt.matrix, np.array(dst, dtype=np.float64))
        return align.fit_transform(np.array(src, dtype=np.float64), dst_world, model), n

    def update_fit(self) -> None:
        if not self.match_mode:
            return
        try:
            fit, n = self._current_fit()
        except Exception as e:
            traceback.print_exc()
            self.page_match.notice.set(tr("Couldn't fit: {e}", e=tr_core(str(e))), "danger")
            return
        if fit is None:
            self.page_match.show_need(n, self.page_match.current_model())
            self.match_view.set_residuals(None)
        else:
            self.page_match.show_fit(fit, n)
            self.match_view.set_residuals([float(r) for r in fit.residuals])
        self._update_match_hint()

    def _update_match_hint(self) -> None:
        pass

    def apply_match(self) -> None:
        mov, tgt = self._match_layers()
        fit, n = self._current_fit()
        if fit is None or mov is None or tgt is None:
            return
        src, dst = self.match_view.pairs()
        model = self.page_match.current_model()
        entry = getattr(self, "_match_entry", None)
        if entry is not None and entry[2] and entry[0] == (src, dst) and entry[1] == model:
            # nothing changed: keep the current alignment (it may be a dense automatic correction)
            self.exit_match_mode(True)
            return
        if isinstance(mov.flex, getattr(align, "GridWarp", ())):
            r = QMessageBox.question(
                self, tr("Replace the automatic correction?"),
                tr("This sheet has an automatic distortion correction based on thousands of matched "
                   "details. Applying these points replaces it with a fit to just these pairs."),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
            if r != QMessageBox.StandardButton.Yes:
                return
        base = self.project.base()
        if self.lock_base and base is not None and mov.id == base.id:
            self.toast.show_message(tr("The base sheet stays in place – select another sheet to move it."), "info")
            return
        msg = tr("<b>Aligned with {n} point pairs</b> – {msg}", n=n, msg=tr_core(fit.message))
        if fit.warp is not None:
            self.exit_match_mode(True)
            self._apply_flex_result(mov.id, tgt.id, fit.matrix, fit.warp, src, dst, "Match points", msg,
                                    model=model, dst_is_world=False)
            return

        def fn():
            mov.matrix = np.array(fit.matrix, dtype=np.float64)
            mov.flex = None
            mov.match = MatchSet(tgt.id, list(src), list(dst), model)
        had_flex = mov.flex is not None
        self.exit_match_mode(True)
        self.edit("Match points", fn, pixels=had_flex)
        self._drafts.pop((mov.id, tgt.id), None)
        self._after_alignment(msg, "success" if fit.max_residual <= 2.5 else "warning", mov.id, tgt.id)

    def _apply_flex_result(self, mov_id, tgt_id, matrix, warp, src, dst, label, msg,
                           model="flexible", dst_is_world=True) -> None:
        mov, tgt = self.project.layer(mov_id), self.project.layer(tgt_id)
        if mov is None or tgt is None:
            return
        if dst_is_world and dst:
            dst = [tuple(p) for p in G.apply(G.invert(tgt.matrix), np.array(dst, dtype=np.float64))]
        base = mov.base_image()
        key0 = mov.base_key()

        def done(result):
            img, pyr = result
            if self.project.layer(mov_id) is not mov or mov.base_key() != key0:
                self.toast.show_message(tr("The sheet changed meanwhile – please align again."), "warning")
                return
            before = self.project.snapshot()
            mov.matrix = np.array(matrix, dtype=np.float64)
            mov.flex = warp
            mov.match = MatchSet(tgt.id, list(src), list(dst), model)
            mov.install_image(img, pyr)
            self.push_done(label, before)
            self.canvas.rebuild()
            self.canvas.refresh_output()
            self._drafts.pop((mov.id, tgt.id), None)
            self._after_alignment(msg, "success", mov.id, tgt.id, check=False)
        self._run_busy(flex_job(base, warp), tr("Bending the sheet into place…"), done)
