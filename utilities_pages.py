#!/usr/bin/python3
"""Flicker-free PyQt6 telemetry pages and custom QPainter widgets for DEV UTILITIES."""
from __future__ import annotations

from datetime import datetime
import inspect
import math
import os
from pathlib import Path
import sys
import threading
import time
from typing import Callable, Iterable, Optional, Sequence

from PyQt6.QtCore import QFileSystemWatcher, QPoint, QPointF, QRectF, Qt, QThread, QUrl, pyqtSignal
from PyQt6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QDesktopServices,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from telemetry_models import (
    UNAVAILABLE,
    AlertRecord,
    DiagnosticCheckItem,
    ProcessInfo,
    SystemDiagnosticReport,
    SystemSnapshot,
    format_bytes,
    format_bytes_gb,
    format_clock,
    format_clock_mhz,
    format_duration_short,
    format_mb_as_gb,
    format_percent,
    format_power,
    format_rate,
    format_temp,
    format_timestamp,
    format_uptime,
)

try:
    import telemetry_core  # type: ignore
except Exception:  # pragma: no cover - loaded dynamically if needed
    telemetry_core = None  # type: ignore

try:
    import ai_engine  # type: ignore
except Exception:  # pragma: no cover - loaded dynamically if needed
    ai_engine = None  # type: ignore


DARK: dict[str, str] = dict(
    bg="#101620",
    panel="#192331",
    field="#111b29",
    raised="#253449",
    border="#314257",
    ink="#edf3fc",
    muted="#aabbd0",
    soft="#173e3e",
    accent="#73e5c6",
    blue="#9cbfff",
    iris="#c6abff",
    amber="#ffcb85",
    warn="#ffaca1",
    badbg="#48282c",
)

LIGHT: dict[str, str] = dict(
    bg="#f1f5fa",
    panel="#ffffff",
    field="#f6f8fb",
    raised="#e3ebfa",
    border="#c7d4e2",
    ink="#14263c",
    muted="#4c6079",
    soft="#d8f2ec",
    accent="#026f5c",
    blue="#305dbb",
    iris="#7650af",
    amber="#965a00",
    warn="#a43628",
    badbg="#ffe7e3",
)

ROLE = Qt.ItemDataRole.UserRole
ALIGN_L = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
ALIGN_R = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
ALIGN_C = Qt.AlignmentFlag.AlignCenter


def _get_telemetry_core():
    global telemetry_core
    if telemetry_core is None:
        import telemetry_core as _tc  # type: ignore

        telemetry_core = _tc
    return telemetry_core


def _get_ai_engine():
    global ai_engine
    if ai_engine is None:
        import ai_engine as _ae  # type: ignore

        ai_engine = _ae
    return ai_engine


def _numeric(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _history_series(history: object, name: str) -> list[Optional[float]]:
    if history is None:
        return []
    if hasattr(history, "series") and callable(getattr(history, "series")):
        try:
            return list(history.series(name))  # type: ignore[attr-defined]
        except Exception:
            return []
    if isinstance(history, dict):
        raw = history.get(name, ())
        return list(raw) if raw is not None else []
    buf = getattr(history, name, None)
    return list(buf) if buf is not None else []


# --- Required Flicker-Free Update Helpers ---


def set_text(widget: QLabel | QPushButton | QCheckBox, text: str) -> None:
    """Update a Qt widget's text strictly when the string has changed."""
    val = "" if text is None else str(text)
    if widget.text() != val:
        widget.setText(val)


def set_css(widget: QWidget, css: str) -> None:
    """Apply a Qt stylesheet strictly when the CSS text differs from the cached value."""
    if getattr(widget, "_css", None) != css:
        setattr(widget, "_css", css)
        widget.setStyleSheet(css)


def sync_table(
    table: QTableWidget,
    rows: Sequence[Sequence[object]],
    col_alignments: Optional[Sequence[Optional[Qt.AlignmentFlag]]] = None,
    row_colors: Optional[Sequence[object] | dict[int, object]] = None,
    key_col: int = 0,
) -> None:
    """Synchronize QTableWidget cells in-place with zero widget churn and zero flicker."""
    v_bar = table.verticalScrollBar()
    h_bar = table.horizontalScrollBar()
    v_pos = v_bar.value() if v_bar is not None else 0
    h_pos = h_bar.value() if h_bar is not None else 0

    selected_key: object = None
    sel_model = table.selectionModel()
    sel_rows = sel_model.selectedRows() if sel_model is not None else []
    if sel_rows:
        sr = sel_rows[0].row()
        if 0 <= sr < table.rowCount():
            key_item = table.item(sr, key_col)
            if key_item is not None:
                stored = key_item.data(ROLE)
                selected_key = stored if stored is not None else key_item.text()

    prev_blocked = table.blockSignals(True)
    table.setUpdatesEnabled(False)
    try:
        target_rows = len(rows)
        if table.rowCount() != target_rows:
            table.setRowCount(target_rows)

        col_count = table.columnCount()
        matched_row = -1

        for r, row_vals in enumerate(rows):
            rc: object = None
            if row_colors is not None:
                if isinstance(row_colors, dict):
                    rc = row_colors.get(r)
                elif r < len(row_colors):
                    rc = row_colors[r]

            fg_hex: Optional[str] = None
            bg_hex: Optional[str] = None
            if isinstance(rc, str):
                fg_hex = rc
            elif isinstance(rc, tuple) and len(rc) == 2:
                fg_hex, bg_hex = rc[0], rc[1]
            elif isinstance(rc, dict):
                fg_hex = rc.get("fg")
                bg_hex = rc.get("bg")

            limit = min(col_count, len(row_vals))
            for c in range(limit):
                raw_val = row_vals[c]
                if isinstance(raw_val, tuple) and len(raw_val) == 2:
                    cell_text = "" if raw_val[0] is None else str(raw_val[0])
                    user_key = raw_val[1]
                else:
                    cell_text = "" if raw_val is None else str(raw_val)
                    user_key = cell_text

                item = table.item(r, c)
                if item is None:
                    item = QTableWidgetItem(cell_text)
                    table.setItem(r, c, item)
                elif item.text() != cell_text:
                    item.setText(cell_text)

                if c == key_col:
                    if item.data(ROLE) != user_key:
                        item.setData(ROLE, user_key)
                    if selected_key is not None and user_key == selected_key:
                        matched_row = r

                align = (
                    col_alignments[c]
                    if col_alignments and c < len(col_alignments) and col_alignments[c] is not None
                    else ALIGN_L
                )
                if getattr(item, "_align", None) != align:
                    setattr(item, "_align", align)
                    item.setTextAlignment(align)

                cell_fg = rc.get("col_fg", {}).get(c, fg_hex) if isinstance(rc, dict) else fg_hex
                if getattr(item, "_fg", None) != cell_fg:
                    setattr(item, "_fg", cell_fg)
                    item.setForeground(QBrush(QColor(cell_fg)) if cell_fg else QBrush())
                if getattr(item, "_bg", None) != bg_hex:
                    setattr(item, "_bg", bg_hex)
                    item.setBackground(QBrush(QColor(bg_hex)) if bg_hex else QBrush())

        if selected_key is not None:
            if matched_row >= 0:
                cur_sel = sel_model.selectedRows() if sel_model is not None else []
                if not cur_sel or cur_sel[0].row() != matched_row:
                    table.selectRow(matched_row)
            else:
                table.clearSelection()

        if v_bar is not None:
            v_bar.setValue(min(v_pos, v_bar.maximum()))
        if h_bar is not None:
            h_bar.setValue(min(h_pos, h_bar.maximum()))
    finally:
        table.blockSignals(prev_blocked)
        table.setUpdatesEnabled(True)


# --- Custom Static-Geometry QPainter Widgets (Zero Animations, Zero Layout Churn) ---


class LevelBar(QWidget):
    """Fixed-height horizontal utilization bar painted with QPainter."""

    def __init__(
        self,
        color_key: str = "accent",
        *,
        height: int = 10,
        warn_at: float = 80.0,
        crit_at: float = 92.0,
        auto_threshold: bool = True,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.colors: dict[str, str] = DARK
        self.color_key = color_key
        self.warn_at = warn_at
        self.crit_at = crit_at
        self.auto_threshold = auto_threshold
        self._value: Optional[float] = None
        self.setFixedHeight(max(6, int(height)))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def apply_theme(self, colors: dict[str, str]) -> None:
        self.colors = colors
        self.update()

    def set_value(self, percent: Optional[float], color_key: Optional[str] = None) -> None:
        clean: Optional[float] = None
        if _numeric(percent):
            clean = round(max(0.0, min(100.0, float(percent))), 1)  # type: ignore[arg-type]
        key_changed = color_key is not None and color_key != self.color_key
        if color_key is not None:
            self.color_key = color_key
        if clean != self._value or key_changed:
            self._value = clean
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = float(self.width())
        h = float(self.height())
        radius = h / 2.0
        track_rect = QRectF(0.5, 0.5, max(1.0, w - 1.0), max(1.0, h - 1.0))

        p.setPen(QPen(QColor(self.colors["border"]), 1.0))
        p.setBrush(QBrush(QColor(self.colors["field"])))
        p.drawRoundedRect(track_rect, radius, radius)

        if self._value is not None and self._value > 0.0:
            shade_key = self.color_key
            if self.auto_threshold:
                if self._value >= self.crit_at:
                    shade_key = "warn"
                elif self._value >= self.warn_at:
                    shade_key = "amber"
            col = QColor(self.colors.get(shade_key, self.colors["accent"]))
            fill_w = max(h, (w - 2.0) * (self._value / 100.0))
            fill_w = min(w - 1.0, fill_w)
            fill_rect = QRectF(0.5, 0.5, fill_w, max(1.0, h - 1.0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(col))
            p.drawRoundedRect(fill_rect, radius, radius)
        p.end()


class MultiSpark(QWidget):
    """Fixed-height multi-series historical chart with zero layout recalculations."""

    def __init__(
        self,
        series_specs: Sequence[tuple[str, str]],
        *,
        fixed_max: Optional[float] = 100.0,
        min_scale: float = 1.0,
        height: int = 74,
        show_legend: bool = True,
        value_formatter: Optional[Callable[[float], str]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.colors: dict[str, str] = DARK
        self.series_specs = tuple(series_specs)
        self.fixed_max = fixed_max
        self.min_scale = max(0.001, float(min_scale))
        self.show_legend = show_legend
        self.value_formatter = value_formatter
        self._series: tuple[tuple[Optional[float], ...], ...] = tuple(() for _ in self.series_specs)
        self._legend_font = QFont("Noto Sans")
        self._legend_font.setPixelSize(11)
        self._legend_font.setWeight(QFont.Weight.DemiBold)
        self.setFixedHeight(max(26, int(height)))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def apply_theme(self, colors: dict[str, str]) -> None:
        self.colors = colors
        self.update()

    def set_series(self, *series_data: Iterable[Optional[float]]) -> None:
        normalized: list[tuple[Optional[float], ...]] = []
        for idx in range(len(self.series_specs)):
            if idx < len(series_data) and series_data[idx] is not None:
                pts = tuple(
                    round(float(v), 3) if _numeric(v) else None  # type: ignore[arg-type]
                    for v in series_data[idx]
                )
            else:
                pts = ()
            normalized.append(pts)
        new_tuple = tuple(normalized)
        if new_tuple != self._series:
            self._series = new_tuple
            self.update()

    def _format_val(self, val: Optional[float]) -> str:
        if val is None:
            return "—"
        if self.value_formatter is not None:
            return self.value_formatter(val)
        if self.fixed_max == 100.0:
            return f"{val:.1f}%"
        return f"{val:.2f}"

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = float(self.width())
        h = float(self.height())
        box = QRectF(0.5, 0.5, max(1.0, w - 1.0), max(1.0, h - 1.0))
        p.setPen(QPen(QColor(self.colors["border"]), 1.0))
        p.setBrush(QBrush(QColor(self.colors["field"])))
        p.drawRoundedRect(box, 8.0, 8.0)

        top_pad = 21.0 if self.show_legend else 5.0
        bot_pad = 5.0
        left_pad = 7.0
        right_pad = 7.0
        plot_w = max(1.0, w - left_pad - right_pad)
        plot_h = max(1.0, h - top_pad - bot_pad)

        grid_pen = QPen(QColor(self.colors["border"]), 1.0)
        grid_pen.setStyle(Qt.PenStyle.DotLine)
        p.setPen(grid_pen)
        for tick in (0.0, 0.5, 1.0):
            y = top_pad + plot_h * tick
            p.drawLine(QPointF(left_pad, y), QPointF(left_pad + plot_w, y))

        if self.fixed_max is not None and self.fixed_max > 0:
            scale_max = float(self.fixed_max)
        else:
            real_vals = [
                v
                for s in self._series
                for v in s
                if v is not None and v >= 0.0
            ]
            peak = max(real_vals) if real_vals else 0.0
            scale_max = max(self.min_scale, peak * 1.15)

        for idx, (label_txt, color_key) in enumerate(self.series_specs):
            samples = self._series[idx] if idx < len(self._series) else ()
            col = QColor(self.colors.get(color_key, self.colors["accent"]))
            n = len(samples)
            if n == 0:
                continue

            grad = QLinearGradient(0.0, top_pad, 0.0, top_pad + plot_h)
            c_top = QColor(col)
            c_top.setAlpha(68 if idx == 0 else 36)
            c_bot = QColor(col)
            c_bot.setAlpha(4)
            grad.setColorAt(0.0, c_top)
            grad.setColorAt(1.0, c_bot)

            run: list[QPointF] = []

            def flush_run() -> None:
                if not run:
                    return
                path = QPainterPath(run[0])
                for pt in run[1:]:
                    path.lineTo(pt)
                if len(run) >= 2:
                    fill = QPainterPath(path)
                    fill.lineTo(run[-1].x(), top_pad + plot_h)
                    fill.lineTo(run[0].x(), top_pad + plot_h)
                    fill.closeSubpath()
                    p.fillPath(fill, QBrush(grad))
                p.setPen(QPen(col, 2.0))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(path)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(col))
                p.drawEllipse(run[-1], 2.2, 2.2)
                run.clear()

            for i, val in enumerate(samples):
                if val is None:
                    flush_run()
                    continue
                norm = min(1.0, max(0.0, val / scale_max))
                px = left_pad + plot_w * (i / (n - 1) if n > 1 else 1.0)
                py = top_pad + plot_h * (1.0 - norm)
                run.append(QPointF(px, py))
            flush_run()

        if self.show_legend:
            p.setFont(self._legend_font)
            fm = p.fontMetrics()
            cursor_x = left_pad + 2.0
            for idx, (label_txt, color_key) in enumerate(self.series_specs):
                col = QColor(self.colors.get(color_key, self.colors["accent"]))
                samples = self._series[idx] if idx < len(self._series) else ()
                latest = next((v for v in reversed(samples) if v is not None), None)
                caption = f"{label_txt}: {self._format_val(latest)}"
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(col))
                p.drawEllipse(QPointF(cursor_x + 3.5, 10.5), 3.2, 3.2)
                p.setPen(QPen(QColor(self.colors["muted"]), 1.0))
                p.drawText(QPointF(cursor_x + 10.0, 14.5), caption)
                cursor_x += fm.horizontalAdvance(caption) + 24.0

        p.end()


class CoreGridWidget(QWidget):
    """Single-widget QPainter logical CPU core grid with zero child-widget churn."""

    CELL_H = 38
    GAP = 6

    def __init__(self, initial_cores: Optional[int] = None, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.colors: dict[str, str] = DARK
        count = initial_cores if (initial_cores and initial_cores > 0) else (os.cpu_count() or 8)
        self._cores: tuple[tuple[float, Optional[float]], ...] = ()
        self._font_label = QFont("Noto Sans")
        self._font_label.setPixelSize(11)
        self._font_label.setWeight(QFont.Weight.Bold)
        self._font_val = QFont("Noto Sans")
        self._font_val.setPixelSize(11)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._sync_height(count)

    def _cols_for(self, count: int) -> int:
        if count >= 8:
            return 4
        if count >= 4:
            return 4
        return max(1, count)

    def _sync_height(self, count: int) -> None:
        cols = self._cols_for(max(1, count))
        rows = max(1, math.ceil(max(1, count) / cols))
        target_h = rows * self.CELL_H + max(0, rows - 1) * self.GAP
        if self.height() != target_h:
            self.setFixedHeight(target_h)

    def apply_theme(self, colors: dict[str, str]) -> None:
        self.colors = colors
        self.update()

    def set_cores(
        self,
        per_core_percent: Sequence[float],
        per_core_freq_mhz: Sequence[float] = (),
    ) -> None:
        entries: list[tuple[float, Optional[float]]] = []
        for idx, pct in enumerate(per_core_percent):
            p_val = round(max(0.0, min(100.0, float(pct))), 1) if _numeric(pct) else 0.0
            mhz: Optional[float] = None
            if idx < len(per_core_freq_mhz) and _numeric(per_core_freq_mhz[idx]) and per_core_freq_mhz[idx] > 0:
                mhz = round(float(per_core_freq_mhz[idx]) / 1000.0, 2)
            entries.append((p_val, mhz))
        packed = tuple(entries)
        if packed != self._cores:
            prev_len = len(self._cores)
            self._cores = packed
            if len(packed) > 0 and len(packed) != prev_len:
                self._sync_height(len(packed))
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        total = len(self._cores)
        if total == 0:
            box = QRectF(0.5, 0.5, max(1.0, self.width() - 1.0), max(1.0, self.height() - 1.0))
            p.setPen(QPen(QColor(self.colors["border"]), 1.0))
            p.setBrush(QBrush(QColor(self.colors["field"])))
            p.drawRoundedRect(box, 8.0, 8.0)
            p.setFont(self._font_val)
            p.setPen(QPen(QColor(self.colors["muted"]), 1.0))
            p.drawText(box, ALIGN_C, "Waiting for per-core telemetry…")
            p.end()
            return

        cols = self._cols_for(total)
        avail_w = max(1.0, float(self.width()) - (cols - 1) * self.GAP)
        cell_w = avail_w / cols

        border_col = QColor(self.colors["border"])
        field_col = QColor(self.colors["field"])
        raised_col = QColor(self.colors["raised"])
        ink_col = QColor(self.colors["ink"])
        muted_col = QColor(self.colors["muted"])

        for idx, (pct, ghz) in enumerate(self._cores):
            r, c = divmod(idx, cols)
            x = c * (cell_w + self.GAP)
            y = r * (self.CELL_H + self.GAP)
            rect = QRectF(x + 0.5, y + 0.5, max(1.0, cell_w - 1.0), self.CELL_H - 1.0)

            p.setPen(QPen(border_col, 1.0))
            p.setBrush(QBrush(field_col))
            p.drawRoundedRect(rect, 7.0, 7.0)

            if pct >= 90.0:
                bar_col = QColor(self.colors["warn"])
            elif pct >= 75.0:
                bar_col = QColor(self.colors["amber"])
            else:
                bar_col = QColor(self.colors["accent"])

            # Core label + GHz + %
            p.setFont(self._font_label)
            p.setPen(QPen(muted_col, 1.0))
            p.drawText(QRectF(x + 8.0, y + 4.0, 40.0, 16.0), ALIGN_L, f"C{idx:02d}")

            p.setFont(self._font_val)
            if ghz is not None:
                p.setPen(QPen(muted_col, 1.0))
                p.drawText(QRectF(x + 42.0, y + 4.0, max(20.0, cell_w - 94.0), 16.0), ALIGN_C, f"{ghz:.2f} GHz")

            p.setPen(QPen(bar_col if pct >= 75.0 else ink_col, 1.0))
            p.drawText(QRectF(x + cell_w - 54.0, y + 4.0, 46.0, 16.0), ALIGN_R, f"{pct:.0f}%")

            # Bottom mini bar inside cell
            bar_x = x + 8.0
            bar_y = y + self.CELL_H - 10.0
            bar_w = max(4.0, cell_w - 16.0)
            bar_h = 5.0
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(raised_col))
            p.drawRoundedRect(QRectF(bar_x, bar_y, bar_w, bar_h), 2.5, 2.5)
            if pct > 0.0:
                fill_w = max(4.0, bar_w * (pct / 100.0))
                p.setBrush(QBrush(bar_col))
                p.drawRoundedRect(QRectF(bar_x, bar_y, min(bar_w, fill_w), bar_h), 2.5, 2.5)

        p.end()


# --- Shared UI Construction Helpers ---


def _supplemental_tab_css(c: dict[str, str]) -> str:
    return (
        f"QDoubleSpinBox {{padding:6px 10px;min-height:20px;background:{c['field']};"
        f"color:{c['ink']};border:1px solid {c['border']};border-radius:8px;}}"
        f"QDoubleSpinBox:focus {{border:1px solid {c['blue']};}}"
        f"QPlainTextEdit {{background:{c['field']};color:{c['ink']};"
        f"border:1px solid {c['border']};border-radius:8px;padding:8px;}}"
    )


def _badge_css(colors: dict[str, str], tone: str = "ok") -> str:
    if tone == "crit":
        fg, bg, bd = colors["warn"], colors["badbg"], colors["warn"]
    elif tone == "warn":
        fg, bg, bd = colors["amber"], colors["field"], colors["amber"]
    elif tone == "info":
        fg, bg, bd = colors["blue"], colors["field"], colors["border"]
    elif tone == "muted":
        fg, bg, bd = colors["muted"], colors["field"], colors["border"]
    else:
        fg, bg, bd = colors["accent"], colors["soft"], colors["accent"]
    return (
        f"color:{fg};background:{bg};border:1px solid {bd};"
        "padding:5px 10px;font-size:12px;border-radius:8px;font-weight:650;"
    )


def _make_card(margin: int = 14, spacing: int = 8) -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("panel")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(margin, margin, margin, margin)
    lay.setSpacing(spacing)
    return card, lay


def _make_label(text: str = "", kind: str = "", wrap: bool = False, selectable: bool = False) -> QLabel:
    lbl = QLabel()
    lbl.setTextFormat(Qt.TextFormat.PlainText)
    lbl.setText(text)
    if kind:
        lbl.setObjectName(kind)
    lbl.setWordWrap(wrap)
    if selectable:
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return lbl


def _make_btn(text: str, handler: Callable[[], None], kind: str = "", tip: str = "") -> QPushButton:
    btn = QPushButton(text)
    if kind:
        btn.setObjectName(kind)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    if tip:
        btn.setToolTip(tip)
        btn.setAccessibleName(tip)
    btn.clicked.connect(lambda _=False: handler())
    return btn


def _make_kv_grid(keys: Sequence[str], cols: int = 1) -> tuple[QGridLayout, dict[str, QLabel]]:
    grid = QGridLayout()
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(14)
    grid.setVerticalSpacing(6)
    out: dict[str, QLabel] = {}
    for idx, k in enumerate(keys):
        r, c = divmod(idx, max(1, cols))
        base_col = c * 2
        k_lbl = _make_label(k, "muted")
        v_lbl = _make_label("—", "data", wrap=False, selectable=True)
        grid.addWidget(k_lbl, r, base_col)
        grid.addWidget(v_lbl, r, base_col + 1)
        grid.setColumnStretch(base_col + 1, 1)
        out[k] = v_lbl
    return grid, out


def _make_table(
    headers: Sequence[str],
    *,
    col_widths: Optional[dict[int, int]] = None,
    stretch_cols: Sequence[int] = (0,),
    min_height: int = 150,
) -> QTableWidget:
    tbl = QTableWidget(0, len(headers))
    tbl.setHorizontalHeaderLabels(list(headers))
    tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    tbl.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    tbl.setShowGrid(False)
    tbl.setWordWrap(False)
    tbl.setMinimumHeight(min_height)
    v_hdr = tbl.verticalHeader()
    if v_hdr is not None:
        v_hdr.hide()
        v_hdr.setDefaultSectionSize(31)
    h_hdr = tbl.horizontalHeader()
    if h_hdr is not None:
        h_hdr.setDefaultAlignment(ALIGN_L)
        h_hdr.setMinimumSectionSize(54)
        for idx in range(len(headers)):
            if idx in stretch_cols:
                h_hdr.setSectionResizeMode(idx, QHeaderView.ResizeMode.Stretch)
            else:
                h_hdr.setSectionResizeMode(idx, QHeaderView.ResizeMode.Interactive)
                if col_widths and idx in col_widths:
                    tbl.setColumnWidth(idx, col_widths[idx])
                else:
                    tbl.setColumnWidth(idx, 96)
    return tbl


def _wrap_scroll(content: QWidget) -> QScrollArea:
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setWidget(content)
    return scroll


# ==============================================================================
# TAB 1: System & CPU
# ==============================================================================


class SystemCpuTab(QWidget):
    """Host profile, RAM/Swap breakdown, CPU package telemetry, and per-core QPainter grid."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.colors: dict[str, str] = DARK
        self._throttle_tone = "muted"

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        body = QWidget()
        root = QVBoxLayout(body)
        root.setContentsMargins(2, 2, 4, 2)
        root.setSpacing(11)

        # Top 2-column cards: Host & OS Profile | Memory & Swap Breakdown
        top_row = QHBoxLayout()
        top_row.setSpacing(11)

        host_card, host_lay = _make_card()
        host_lay.addWidget(_make_label("Host & OS Profile", "cardTitle"))
        host_grid, self.host_fields = _make_kv_grid(
            ("Hostname", "OS", "Kernel", "Arch", "Desktop", "Python", "Boot Time", "Uptime"),
            cols=1,
        )
        host_lay.addLayout(host_grid)
        host_lay.addStretch(1)
        top_row.addWidget(host_card, 1)

        mem_card, mem_lay = _make_card()
        mem_hdr = QHBoxLayout()
        mem_hdr.addWidget(_make_label("Memory & Swap Breakdown", "cardTitle"))
        mem_hdr.addStretch(1)
        self.ram_pct_lbl = _make_label("—", "data")
        mem_hdr.addWidget(self.ram_pct_lbl)
        mem_lay.addLayout(mem_hdr)
        self.ram_bar = LevelBar("iris", height=10)
        mem_lay.addWidget(self.ram_bar)
        mem_grid, self.mem_fields = _make_kv_grid(
            (
                "RAM Used / Total",
                "Available",
                "Page Cache",
                "Buffers",
                "Shared",
                "Swap Used / Total",
                "Swap In / Out",
            ),
            cols=1,
        )
        mem_lay.addLayout(mem_grid)
        mem_lay.addStretch(1)
        top_row.addWidget(mem_card, 1)
        root.addLayout(top_row)

        # Processor & Per-Core Load card
        cpu_card, cpu_lay = _make_card()
        cpu_hdr = QHBoxLayout()
        self.cpu_title_lbl = _make_label("Processor & Per-Core Load", "cardTitle", wrap=True)
        cpu_hdr.addWidget(self.cpu_title_lbl, 1)
        self.cpu_throttle_badge = _make_label("Throttling: —", "badge")
        cpu_hdr.addWidget(self.cpu_throttle_badge)
        self.cpu_pct_lbl = _make_label("—", "metric")
        cpu_hdr.addWidget(self.cpu_pct_lbl)
        cpu_lay.addLayout(cpu_hdr)

        self.cpu_bar = LevelBar("blue", height=10)
        cpu_lay.addWidget(self.cpu_bar)

        cpu_grid, self.cpu_fields = _make_kv_grid(
            (
                "Physical / Logical Cores",
                "Frequency (Current / Max)",
                "Load Avg (1m · 5m · 15m)",
                "CPU Package Power (RAPL)",
                "Package Temperature",
                "Throttle Counters",
            ),
            cols=2,
        )
        cpu_lay.addLayout(cpu_grid)

        self.cpu_spark = MultiSpark(
            (("Clock GHz", "blue"), ("Load 1m", "accent")),
            fixed_max=None,
            min_scale=2.0,
            height=78,
            value_formatter=lambda v: f"{v:.2f}",
        )
        cpu_lay.addWidget(self.cpu_spark)

        self.core_grid = CoreGridWidget()
        cpu_lay.addWidget(self.core_grid)
        root.addWidget(cpu_card)
        root.addStretch(1)

        outer.addWidget(_wrap_scroll(body))
        self.apply_theme(DARK)

    def apply_theme(self, colors: dict[str, str]) -> None:
        self.colors = colors
        set_css(self, _supplemental_tab_css(colors))
        set_css(self.cpu_pct_lbl, f"color:{colors['blue']};")
        set_css(self.cpu_throttle_badge, _badge_css(colors, self._throttle_tone))
        self.ram_bar.apply_theme(colors)
        self.cpu_bar.apply_theme(colors)
        self.cpu_spark.apply_theme(colors)
        self.core_grid.apply_theme(colors)

    def update_data(self, snapshot: Optional[SystemSnapshot], history: object = None, **_kwargs) -> None:
        if snapshot is None:
            return
        sysinfo = snapshot.system
        set_text(self.host_fields["Hostname"], sysinfo.hostname or UNAVAILABLE)
        set_text(self.host_fields["OS"], sysinfo.os_name or UNAVAILABLE)
        set_text(self.host_fields["Kernel"], sysinfo.kernel or UNAVAILABLE)
        set_text(self.host_fields["Arch"], sysinfo.architecture or UNAVAILABLE)
        set_text(self.host_fields["Desktop"], sysinfo.desktop_env or UNAVAILABLE)
        set_text(self.host_fields["Python"], sysinfo.python_version or UNAVAILABLE)
        set_text(self.host_fields["Boot Time"], format_timestamp(sysinfo.boot_time))
        set_text(self.host_fields["Uptime"], format_uptime(sysinfo.uptime_seconds))

        mem = snapshot.memory
        if mem is not None:
            set_text(self.ram_pct_lbl, format_percent(mem.percent, 1))
            self.ram_bar.set_value(mem.percent)
            set_text(
                self.mem_fields["RAM Used / Total"],
                f"{format_bytes_gb(mem.used_bytes)} / {format_bytes_gb(mem.total_bytes)} ({mem.percent:.1f}%)",
            )
            set_text(self.mem_fields["Available"], format_bytes_gb(mem.available_bytes))
            set_text(self.mem_fields["Page Cache"], format_bytes_gb(mem.cached_bytes))
            set_text(self.mem_fields["Buffers"], format_bytes_gb(mem.buffers_bytes))
            set_text(self.mem_fields["Shared"], format_bytes_gb(mem.shared_bytes))
        else:
            set_text(self.ram_pct_lbl, UNAVAILABLE)
            self.ram_bar.set_value(None)
            for k in ("RAM Used / Total", "Available", "Page Cache", "Buffers", "Shared"):
                set_text(self.mem_fields[k], UNAVAILABLE)

        sw = snapshot.swap
        if sw is not None and sw.available and sw.total_bytes > 0:
            pct_str = f" ({sw.percent:.1f}%)" if sw.percent is not None else ""
            set_text(
                self.mem_fields["Swap Used / Total"],
                f"{format_bytes_gb(sw.used_bytes)} / {format_bytes_gb(sw.total_bytes)}{pct_str}",
            )
            set_text(
                self.mem_fields["Swap In / Out"],
                f"{format_bytes(sw.sin_bytes)} / {format_bytes(sw.sout_bytes)}",
            )
        else:
            set_text(self.mem_fields["Swap Used / Total"], "0.0 GiB (Disabled)")
            set_text(self.mem_fields["Swap In / Out"], "—")

        cpu = snapshot.cpu
        model_title = cpu.model_name or sysinfo.cpu_model or "Processor"
        set_text(self.cpu_title_lbl, model_title)
        set_text(self.cpu_pct_lbl, format_percent(cpu.percent, 1))
        self.cpu_bar.set_value(cpu.percent)

        phys = str(cpu.physical_cores) if cpu.physical_cores is not None else "—"
        logi = str(cpu.logical_cores) if cpu.logical_cores is not None else "—"
        set_text(self.cpu_fields["Physical / Logical Cores"], f"{phys} physical  ·  {logi} logical")
        set_text(
            self.cpu_fields["Frequency (Current / Max)"],
            f"{format_clock(cpu.freq_current_mhz)} / {format_clock(cpu.freq_max_mhz)}",
        )
        if cpu.load_avg is not None:
            set_text(
                self.cpu_fields["Load Avg (1m · 5m · 15m)"],
                f"{cpu.load_avg[0]:.2f}  ·  {cpu.load_avg[1]:.2f}  ·  {cpu.load_avg[2]:.2f}",
            )
        else:
            set_text(self.cpu_fields["Load Avg (1m · 5m · 15m)"], UNAVAILABLE)

        pwr_str = (
            format_power(cpu.power_watts)
            if cpu.power_watts is not None
            else (cpu.power_status or UNAVAILABLE)
        )
        set_text(self.cpu_fields["CPU Package Power (RAPL)"], pwr_str)

        temp_src = f" ({cpu.temperature_source})" if cpu.temperature_source else ""
        set_text(
            self.cpu_fields["Package Temperature"],
            f"{format_temp(cpu.temperature_c)}{temp_src}" if cpu.temperature_c is not None else UNAVAILABLE,
        )

        cnt_parts = []
        if cpu.throttle_count_package is not None:
            cnt_parts.append(f"Pkg {cpu.throttle_count_package}")
        if cpu.throttle_count_core is not None:
            cnt_parts.append(f"Core {cpu.throttle_count_core}")
        if cpu.throttle_time_ms is not None:
            cnt_parts.append(f"{cpu.throttle_time_ms} ms")
        set_text(
            self.cpu_fields["Throttle Counters"],
            " · ".join(cnt_parts) if cnt_parts else (cpu.throttle_status or UNAVAILABLE),
        )

        if cpu.throttling_active is True:
            self._throttle_tone = "crit"
            set_text(self.cpu_throttle_badge, "Thermal Throttling: ACTIVE")
        elif cpu.throttling_active is False:
            self._throttle_tone = "ok"
            set_text(self.cpu_throttle_badge, "Thermal Throttling: Nominal")
        else:
            self._throttle_tone = "muted"
            set_text(self.cpu_throttle_badge, f"Throttling: {cpu.throttle_status or UNAVAILABLE}")
        set_css(self.cpu_throttle_badge, _badge_css(self.colors, self._throttle_tone))

        self.cpu_spark.set_series(
            _history_series(history, "cpu_freq_ghz"),
            _history_series(history, "load_1m"),
        )
        self.core_grid.set_cores(cpu.per_core, cpu.per_core_freq_mhz)


# ==============================================================================
# TAB 2: GPU & Cooling
# ==============================================================================


class GpuCoolingTab(QWidget):
    """Universal GPU telemetry (NVIDIA, AMD, Intel, internal & external eGPUs), sensors, fans, and battery."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.colors: dict[str, str] = DARK
        self._gpu_badge_tone = "muted"

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        body = QWidget()
        root = QVBoxLayout(body)
        root.setContentsMargins(2, 2, 4, 2)
        root.setSpacing(11)

        # Top card: Universal GPU Telemetry
        gpu_card, gpu_lay = _make_card()
        gpu_hdr = QHBoxLayout()
        self.gpu_name_lbl = _make_label("GPU Telemetry", "cardTitle", wrap=True)
        gpu_hdr.addWidget(self.gpu_name_lbl, 1)
        self.gpu_throttle_badge = _make_label("Throttling: —", "badge")
        gpu_hdr.addWidget(self.gpu_throttle_badge)
        gpu_lay.addLayout(gpu_hdr)

        # Load% & VRAM% LevelBars
        bars_grid = QGridLayout()
        bars_grid.setHorizontalSpacing(12)
        bars_grid.setVerticalSpacing(6)

        bars_grid.addWidget(_make_label("GPU Load", "muted"), 0, 0)
        self.gpu_load_bar = LevelBar("accent", height=10)
        bars_grid.addWidget(self.gpu_load_bar, 0, 1)
        self.gpu_load_lbl = _make_label("—", "data")
        bars_grid.addWidget(self.gpu_load_lbl, 0, 2)

        bars_grid.addWidget(_make_label("VRAM Usage", "muted"), 1, 0)
        self.gpu_vram_bar = LevelBar("iris", height=10)
        bars_grid.addWidget(self.gpu_vram_bar, 1, 1)
        self.gpu_vram_lbl = _make_label("—", "data")
        bars_grid.addWidget(self.gpu_vram_lbl, 1, 2)
        bars_grid.setColumnStretch(1, 1)
        gpu_lay.addLayout(bars_grid)

        gpu_meta_grid, self.gpu_fields = _make_kv_grid(
            (
                "Form Factor",
                "Temp",
                "Power Draw / Limit",
                "Core / SM Clock",
                "Mem / Video Clock",
                "Enc / Dec / CUDA Util",
                "Fan Speed",
                "Driver",
                "CUDA / Compute",
                "P-State",
                "PCI Bus",
                "Secondary GPUs",
            ),
            cols=2,
        )
        gpu_lay.addLayout(gpu_meta_grid)

        self.gpu_spark = MultiSpark(
            (("GPU %", "accent"), ("VRAM %", "iris")),
            fixed_max=100.0,
            height=76,
        )
        gpu_lay.addWidget(self.gpu_spark)

        gpu_lay.addWidget(_make_label("Active GPU Processes", "muted"))
        self.gpu_proc_table = _make_table(
            ("PID", "Process", "Type", "VRAM MiB"),
            col_widths={0: 84, 2: 96, 3: 110},
            stretch_cols=(1,),
            min_height=115,
        )
        gpu_lay.addWidget(self.gpu_proc_table)
        root.addWidget(gpu_card)

        # Bottom 2-column split: Hardware Temperature Sensors | Cooling Fans & Battery Health
        bot_row = QHBoxLayout()
        bot_row.setSpacing(11)

        temp_card, temp_lay = _make_card()
        temp_lay.addWidget(_make_label("Hardware Temperature Sensors", "cardTitle"))
        self.temp_table = _make_table(
            ("Category", "Sensor", "Temp", "High / Crit"),
            col_widths={0: 96, 2: 86, 3: 120},
            stretch_cols=(1,),
            min_height=210,
        )
        temp_lay.addWidget(self.temp_table, 1)
        bot_row.addWidget(temp_card, 1)

        cool_card, cool_lay = _make_card()
        cool_lay.addWidget(_make_label("Cooling Fans & Battery Health", "cardTitle"))
        self.fan_table = _make_table(
            ("Fan", "Source", "RPM"),
            col_widths={1: 110, 2: 90},
            stretch_cols=(0,),
            min_height=105,
        )
        cool_lay.addWidget(self.fan_table)

        batt_grid, self.batt_fields = _make_kv_grid(
            (
                "State",
                "Charge",
                "Health %",
                "Capacity Full/Design Wh",
                "Voltage / Draw",
                "Cycles",
                "Model",
            ),
            cols=1,
        )
        cool_lay.addLayout(batt_grid)
        cool_lay.addStretch(1)
        bot_row.addWidget(cool_card, 1)

        root.addLayout(bot_row)
        root.addStretch(1)

        outer.addWidget(_wrap_scroll(body))
        self.apply_theme(DARK)

    def apply_theme(self, colors: dict[str, str]) -> None:
        self.colors = colors
        set_css(self, _supplemental_tab_css(colors))
        set_css(self.gpu_throttle_badge, _badge_css(colors, self._gpu_badge_tone))
        self.gpu_load_bar.apply_theme(colors)
        self.gpu_vram_bar.apply_theme(colors)
        self.gpu_spark.apply_theme(colors)

    def update_data(self, snapshot: Optional[SystemSnapshot], history: object = None, **_kwargs) -> None:
        if snapshot is None:
            return
        gpu = snapshot.gpu
        if gpu.available:
            ff = getattr(gpu, "form_factor", "Discrete GPU") or "Discrete GPU"
            title_suffix = "  ·  External eGPU" if ff == "External eGPU" else (
                "  ·  Integrated GPU" if ff == "Integrated GPU" else ""
            )
            set_text(self.gpu_name_lbl, f"{gpu.name or 'GPU Accelerator'}{title_suffix}")
            self.gpu_load_bar.set_value(gpu.utilization_percent)
            set_text(self.gpu_load_lbl, format_percent(gpu.utilization_percent, 1))

            self.gpu_vram_bar.set_value(gpu.memory_percent)
            if gpu.memory_total_mb is not None and gpu.memory_total_mb > 0:
                set_text(
                    self.gpu_vram_lbl,
                    f"{format_mb_as_gb(gpu.memory_used_mb)} / {format_mb_as_gb(gpu.memory_total_mb)} ({format_percent(gpu.memory_percent, 1)})",
                )
            else:
                set_text(self.gpu_vram_lbl, "Shared System RAM")

            vendor_disp = (getattr(gpu, "vendor", "") or "").upper()
            set_text(
                self.gpu_fields["Form Factor"],
                f"{ff} ({vendor_disp})" if vendor_disp and vendor_disp != "UNKNOWN" else ff,
            )
            set_text(self.gpu_fields["Temp"], format_temp(gpu.temperature_c))
            set_text(
                self.gpu_fields["Power Draw / Limit"],
                format_power(gpu.power_draw_watts, gpu.power_limit_watts),
            )
            set_text(
                self.gpu_fields["Core / SM Clock"],
                f"{format_clock_mhz(gpu.clock_graphics_mhz)} / {format_clock_mhz(gpu.clock_sm_mhz)}",
            )
            set_text(
                self.gpu_fields["Mem / Video Clock"],
                f"{format_clock_mhz(gpu.clock_memory_mhz)} / {format_clock_mhz(gpu.clock_video_mhz)}",
            )
            set_text(
                self.gpu_fields["Enc / Dec / CUDA Util"],
                f"{format_percent(gpu.encoder_utilization_percent, 0)}  ·  "
                f"{format_percent(gpu.decoder_utilization_percent, 0)}  ·  "
                f"{format_percent(gpu.cuda_utilization_percent, 0)}",
            )
            set_text(self.gpu_fields["Fan Speed"], format_percent(gpu.fan_speed_percent, 0))
            set_text(self.gpu_fields["Driver"], gpu.driver_version or UNAVAILABLE)
            cuda_parts = [p for p in (
                f"CUDA {gpu.cuda_version}" if gpu.cuda_version else None,
                f"CC {gpu.compute_capability}" if gpu.compute_capability else None,
            ) if p]
            set_text(
                self.gpu_fields["CUDA / Compute"],
                " · ".join(cuda_parts) if cuda_parts else (
                    "ROCm / Vulkan" if vendor_disp == "AMD" else (
                        "Vulkan / SYCL / OpenCL" if vendor_disp == "INTEL" else UNAVAILABLE
                    )
                ),
            )
            set_text(self.gpu_fields["P-State"], gpu.pstate or UNAVAILABLE)
            set_text(self.gpu_fields["PCI Bus"], gpu.pci_bus_id or UNAVAILABLE)
            sec_gpus = getattr(gpu, "secondary_gpus", ()) or ()
            set_text(
                self.gpu_fields["Secondary GPUs"],
                " · ".join(sec_gpus) if sec_gpus else "None (Single GPU)",
            )

            if gpu.thermal_throttling is True:
                self._gpu_badge_tone = "crit"
                reason = f" ({gpu.throttle_reasons})" if gpu.throttle_reasons else ""
                set_text(self.gpu_throttle_badge, f"Thermal Throttling: ACTIVE{reason}")
            elif gpu.thermal_throttling is False:
                self._gpu_badge_tone = "ok"
                set_text(self.gpu_throttle_badge, "Thermal Throttling: Nominal")
            else:
                self._gpu_badge_tone = "muted"
                set_text(self.gpu_throttle_badge, "Throttling: Unavailable")
        else:
            reason_note = f" — {gpu.reason}" if gpu.reason else ""
            set_text(self.gpu_name_lbl, f"GPU Telemetry Unavailable{reason_note}")
            self.gpu_load_bar.set_value(None)
            self.gpu_vram_bar.set_value(None)
            set_text(self.gpu_load_lbl, UNAVAILABLE)
            set_text(self.gpu_vram_lbl, UNAVAILABLE)
            for k in self.gpu_fields:
                set_text(self.gpu_fields[k], UNAVAILABLE)
            self._gpu_badge_tone = "muted"
            set_text(self.gpu_throttle_badge, "GPU Unavailable")
        set_css(self.gpu_throttle_badge, _badge_css(self.colors, self._gpu_badge_tone))

        self.gpu_spark.set_series(
            _history_series(history, "gpu_util"),
            _history_series(history, "gpu_mem"),
        )

        gpu_rows = [
            (
                str(gp.pid),
                gp.name,
                gp.proc_type or "Compute/GFX",
                f"{gp.used_memory_mb:.0f} MiB" if gp.used_memory_mb is not None else "—",
            )
            for gp in gpu.processes
        ]
        sync_table(
            self.gpu_proc_table,
            gpu_rows,
            col_alignments=(ALIGN_R, ALIGN_L, ALIGN_C, ALIGN_R),
            key_col=0,
        )

        # Temperatures table
        temp_rows = []
        temp_colors: list[Optional[str]] = []
        for t in snapshot.temperatures:
            hi = format_temp(t.high_c) if t.high_c is not None else "—"
            cr = format_temp(t.critical_c) if t.critical_c is not None else "—"
            sensor_name = t.hardware_label or f"{t.group} · {t.label}"
            temp_rows.append(
                (
                    t.category or "Sensor",
                    (sensor_name, f"{t.group}:{t.label}"),
                    format_temp(t.current_c, 1),
                    f"{hi} / {cr}",
                )
            )
            crit_lim = t.critical_c if t.critical_c is not None else 92.0
            high_lim = t.high_c if t.high_c is not None else 80.0
            if t.current_c >= crit_lim:
                temp_colors.append(self.colors["warn"])
            elif t.current_c >= high_lim:
                temp_colors.append(self.colors["amber"])
            else:
                temp_colors.append(None)

        sync_table(
            self.temp_table,
            temp_rows,
            col_alignments=(ALIGN_L, ALIGN_L, ALIGN_R, ALIGN_R),
            row_colors=temp_colors,
            key_col=1,
        )

        # Fans table
        fan_rows = [
            (
                (f.hardware_label or f.label, f"{f.group}:{f.label}"),
                f.group,
                f"{f.rpm:,} RPM",
            )
            for f in snapshot.fans
        ]
        sync_table(
            self.fan_table,
            fan_rows,
            col_alignments=(ALIGN_L, ALIGN_L, ALIGN_R),
            key_col=0,
        )

        # Battery rows
        batt = snapshot.battery
        if batt.available:
            plug = " (AC Plugged)" if batt.power_plugged is True else (" (On Battery)" if batt.power_plugged is False else "")
            set_text(self.batt_fields["State"], f"{batt.status or 'Detected'}{plug}")
            rem = (
                f"  ·  {format_duration_short(batt.seconds_left)} left"
                if batt.seconds_left and batt.seconds_left > 0
                else ""
            )
            set_text(self.batt_fields["Charge"], f"{format_percent(batt.percent, 1)}{rem}")
            set_text(self.batt_fields["Health %"], format_percent(batt.health_percent, 1))
            if batt.capacity_full_wh is not None or batt.capacity_design_wh is not None:
                full_s = f"{batt.capacity_full_wh:.1f} Wh" if batt.capacity_full_wh is not None else "—"
                des_s = f"{batt.capacity_design_wh:.1f} Wh" if batt.capacity_design_wh is not None else "—"
                set_text(self.batt_fields["Capacity Full/Design Wh"], f"{full_s} / {des_s}")
            else:
                set_text(self.batt_fields["Capacity Full/Design Wh"], UNAVAILABLE)
            v_s = f"{batt.voltage_v:.2f} V" if batt.voltage_v is not None else "—"
            w_s = f"{batt.power_watts:.1f} W" if batt.power_watts is not None else "—"
            set_text(self.batt_fields["Voltage / Draw"], f"{v_s}  ·  {w_s}")
            set_text(self.batt_fields["Cycles"], str(batt.cycle_count) if batt.cycle_count is not None else UNAVAILABLE)
            mdl = " ".join(x for x in (batt.manufacturer, batt.model_name) if x)
            set_text(self.batt_fields["Model"], mdl or UNAVAILABLE)
        else:
            set_text(self.batt_fields["State"], "No battery detected (AC Workstation)")
            for k in ("Charge", "Health %", "Capacity Full/Design Wh", "Voltage / Draw", "Cycles", "Model"):
                set_text(self.batt_fields[k], "—")


# ==============================================================================
# TAB 3: Storage
# ==============================================================================


class StorageTab(QWidget):
    """Live disk I/O throughput, physical drives SMART/NVMe health, and mounted filesystems."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.colors: dict[str, str] = DARK

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        body = QWidget()
        root = QVBoxLayout(body)
        root.setContentsMargins(2, 2, 4, 2)
        root.setSpacing(11)

        # Live Disk Throughput card
        io_card, io_lay = _make_card()
        io_lay.addWidget(_make_label("Live Disk Throughput", "cardTitle"))
        io_grid, self.io_fields = _make_kv_grid(
            ("Read/s", "Write/s", "Total Read", "Total Written"),
            cols=4,
        )
        io_lay.addLayout(io_grid)
        self.io_spark = MultiSpark(
            (("Read/s", "accent"), ("Write/s", "blue")),
            fixed_max=None,
            min_scale=65536.0,
            height=78,
            value_formatter=lambda v: format_rate(v, 1),
        )
        io_lay.addWidget(self.io_spark)
        root.addWidget(io_card)

        # Physical Drives & SMART / NVMe Health
        drv_card, drv_lay = _make_card()
        drv_hdr = QHBoxLayout()
        drv_hdr.addWidget(_make_label("Physical Drives & SMART / NVMe Health", "cardTitle"))
        drv_hdr.addStretch(1)
        self.smart_note_lbl = _make_label("", "small")
        drv_hdr.addWidget(self.smart_note_lbl)
        drv_lay.addLayout(drv_hdr)

        self.drives_table = _make_table(
            (
                "Drive",
                "Model",
                "Type",
                "Capacity",
                "Temp",
                "SMART",
                "Wear",
                "Spare",
                "Power-On",
                "Errors",
                "Read/s",
                "Write/s",
            ),
            col_widths={
                0: 86,
                2: 92,
                3: 88,
                4: 72,
                5: 102,
                6: 68,
                7: 68,
                8: 88,
                9: 68,
                10: 94,
                11: 94,
            },
            stretch_cols=(1,),
            min_height=150,
        )
        drv_lay.addWidget(self.drives_table)
        root.addWidget(drv_card)

        # Mounted Filesystems
        fs_card, fs_lay = _make_card()
        fs_lay.addWidget(_make_label("Mounted Filesystems", "cardTitle"))
        self.fs_table = _make_table(
            ("Mountpoint", "Device", "FS", "Used", "Free", "Total", "Use %"),
            col_widths={2: 78, 3: 98, 4: 98, 5: 98, 6: 82},
            stretch_cols=(0, 1),
            min_height=175,
        )
        fs_lay.addWidget(self.fs_table)
        root.addWidget(fs_card)
        root.addStretch(1)

        outer.addWidget(_wrap_scroll(body))
        self.apply_theme(DARK)

    def apply_theme(self, colors: dict[str, str]) -> None:
        self.colors = colors
        set_css(self, _supplemental_tab_css(colors))
        self.io_spark.apply_theme(colors)

    def update_data(self, snapshot: Optional[SystemSnapshot], history: object = None, **_kwargs) -> None:
        if snapshot is None:
            return
        dio = snapshot.disk_io
        if dio is not None:
            set_text(self.io_fields["Read/s"], format_rate(dio.read_bytes_per_sec))
            set_text(self.io_fields["Write/s"], format_rate(dio.write_bytes_per_sec))
            set_text(self.io_fields["Total Read"], format_bytes_gb(dio.read_bytes_total))
            set_text(self.io_fields["Total Written"], format_bytes_gb(dio.write_bytes_total))
        else:
            for k in self.io_fields:
                set_text(self.io_fields[k], UNAVAILABLE)

        self.io_spark.set_series(
            _history_series(history, "disk_read"),
            _history_series(history, "disk_write"),
        )

        drv_rows = []
        drv_colors: list[Optional[str]] = []
        perm_needed = False
        for d in snapshot.drives:
            if d.permission_required:
                perm_needed = True
            dtype = " / ".join(x for x in (d.transport, d.media_type) if x and x != "Unknown") or d.media_type
            poh = f"{d.power_on_hours:,} h" if d.power_on_hours is not None else "—"
            errs = str(d.media_errors) if d.media_errors is not None else "—"
            drv_rows.append(
                (
                    d.name,
                    d.model or d.device,
                    dtype,
                    format_bytes_gb(d.size_bytes) if d.size_bytes else "—",
                    format_temp(d.temperature_c) if d.temperature_c is not None else "—",
                    d.smart_status or UNAVAILABLE,
                    format_percent(d.wear_percent, 0) if d.wear_percent is not None else "—",
                    format_percent(d.available_spare_percent, 0) if d.available_spare_percent is not None else "—",
                    poh,
                    errs,
                    format_rate(d.read_bytes_per_sec) if d.read_bytes_per_sec is not None else "—",
                    format_rate(d.write_bytes_per_sec) if d.write_bytes_per_sec is not None else "—",
                )
            )
            if d.smart_passed is False or (d.media_errors is not None and d.media_errors > 0):
                drv_colors.append(self.colors["warn"])
            elif (d.wear_percent is not None and d.wear_percent >= 85.0) or (
                d.temperature_c is not None and d.temperature_c >= 70.0
            ):
                drv_colors.append(self.colors["amber"])
            else:
                drv_colors.append(None)

        set_text(
            self.smart_note_lbl,
            "Full SMART attributes require root/disk privilege on restricted block devices" if perm_needed else "",
        )
        sync_table(
            self.drives_table,
            drv_rows,
            col_alignments=(
                ALIGN_L,
                ALIGN_L,
                ALIGN_C,
                ALIGN_R,
                ALIGN_R,
                ALIGN_C,
                ALIGN_R,
                ALIGN_R,
                ALIGN_R,
                ALIGN_R,
                ALIGN_R,
                ALIGN_R,
            ),
            row_colors=drv_colors,
            key_col=0,
        )

        fs_rows = []
        fs_colors: list[Optional[str]] = []
        for fs in snapshot.disks:
            fs_rows.append(
                (
                    fs.mountpoint,
                    fs.device,
                    fs.fstype,
                    format_bytes_gb(fs.used_bytes),
                    format_bytes_gb(fs.free_bytes),
                    format_bytes_gb(fs.total_bytes),
                    format_percent(fs.percent, 1),
                )
            )
            if fs.percent >= 95.0:
                fs_colors.append(self.colors["warn"])
            elif fs.percent >= 85.0:
                fs_colors.append(self.colors["amber"])
            else:
                fs_colors.append(None)

        sync_table(
            self.fs_table,
            fs_rows,
            col_alignments=(ALIGN_L, ALIGN_L, ALIGN_C, ALIGN_R, ALIGN_R, ALIGN_R, ALIGN_R),
            row_colors=fs_colors,
            key_col=0,
        )


# ==============================================================================
# TAB 4: Network
# ==============================================================================


class NetworkTab(QWidget):
    """Network throughput, gateway RTT latency, interfaces, per-process sockets, and TCP/UDP connections."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.colors: dict[str, str] = DARK
        self._lat_tone = "muted"
        self._cached_connections = ()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        body = QWidget()
        root = QVBoxLayout(body)
        root.setContentsMargins(2, 2, 4, 2)
        root.setSpacing(11)

        # Network Throughput & Gateway Latency card
        net_card, net_lay = _make_card()
        net_hdr = QHBoxLayout()
        net_hdr.addWidget(_make_label("Network Throughput & Gateway Latency", "cardTitle"))
        net_hdr.addStretch(1)
        self.latency_badge = _make_label("Gateway: —", "badge")
        net_hdr.addWidget(self.latency_badge)
        net_lay.addLayout(net_hdr)

        net_grid, self.net_fields = _make_kv_grid(
            ("Download/s", "Upload/s", "Total Recv", "Total Sent"),
            cols=4,
        )
        net_lay.addLayout(net_grid)

        self.net_spark = MultiSpark(
            (("Download/s", "accent"), ("Upload/s", "iris")),
            fixed_max=None,
            min_scale=32768.0,
            height=78,
            value_formatter=lambda v: format_rate(v, 1),
        )
        net_lay.addWidget(self.net_spark)
        root.addWidget(net_card)

        # Network Interfaces
        if_card, if_lay = _make_card()
        if_lay.addWidget(_make_label("Network Interfaces", "cardTitle"))
        self.iface_table = _make_table(
            ("Interface", "Link", "Speed", "IPv4", "IPv6"),
            col_widths={0: 130, 1: 84, 2: 110, 3: 165},
            stretch_cols=(4,),
            min_height=130,
        )
        if_lay.addWidget(self.iface_table)
        root.addWidget(if_card)

        # Bottom 2-column split: Per-Process Active Sockets | Active TCP/UDP Connections
        bot_row = QHBoxLayout()
        bot_row.setSpacing(11)

        sock_card, sock_lay = _make_card()
        sock_lay.addWidget(_make_label("Per-Process Active Sockets", "cardTitle"))
        self.sock_note_lbl = _make_label("", "small", wrap=True)
        sock_lay.addWidget(self.sock_note_lbl)
        self.proc_sock_table = _make_table(
            ("PID", "Process", "Total", "ESTAB", "LISTEN", "Sample Remote"),
            col_widths={0: 72, 1: 120, 2: 62, 3: 66, 4: 66},
            stretch_cols=(5,),
            min_height=210,
        )
        sock_lay.addWidget(self.proc_sock_table, 1)
        bot_row.addWidget(sock_card, 1)

        conn_card, conn_lay = _make_card()
        conn_hdr = QHBoxLayout()
        conn_hdr.addWidget(_make_label("Active TCP/UDP Connections", "cardTitle"))
        conn_hdr.addStretch(1)
        self.conn_filter = QLineEdit()
        self.conn_filter.setPlaceholderText("Filter proto, address, state, PID, process…")
        self.conn_filter.setClearButtonEnabled(True)
        self.conn_filter.textChanged.connect(lambda _t: self._refresh_connections_table())
        conn_hdr.addWidget(self.conn_filter, 1)
        conn_lay.addLayout(conn_hdr)

        self.conn_table = _make_table(
            ("Proto", "Local", "Remote", "State", "PID", "Process"),
            col_widths={0: 62, 3: 106, 4: 70, 5: 115},
            stretch_cols=(1, 2),
            min_height=210,
        )
        conn_lay.addWidget(self.conn_table, 1)
        bot_row.addWidget(conn_card, 1)

        root.addLayout(bot_row)
        root.addStretch(1)

        outer.addWidget(_wrap_scroll(body))
        self.apply_theme(DARK)

    def apply_theme(self, colors: dict[str, str]) -> None:
        self.colors = colors
        set_css(self, _supplemental_tab_css(colors))
        set_css(self.latency_badge, _badge_css(colors, self._lat_tone))
        self.net_spark.apply_theme(colors)

    def _refresh_connections_table(self) -> None:
        q = self.conn_filter.text().strip().lower()
        rows = []
        for idx, c in enumerate(self._cached_connections):
            pid_s = str(c.pid) if c.pid is not None else "—"
            if q:
                hay = f"{c.protocol} {c.local_addr} {c.remote_addr} {c.status} {pid_s} {c.process_name}".lower()
                if q not in hay:
                    continue
            unique_key = f"{c.protocol}:{c.local_addr}:{c.remote_addr}:{pid_s}:{idx}"
            rows.append(
                (
                    (c.protocol, unique_key),
                    c.local_addr,
                    c.remote_addr,
                    c.status,
                    pid_s,
                    c.process_name,
                )
            )
        sync_table(
            self.conn_table,
            rows,
            col_alignments=(ALIGN_C, ALIGN_L, ALIGN_L, ALIGN_C, ALIGN_R, ALIGN_L),
            key_col=0,
        )

    def update_data(self, snapshot: Optional[SystemSnapshot], history: object = None, **_kwargs) -> None:
        if snapshot is None:
            return
        net = snapshot.network
        if net is not None:
            set_text(self.net_fields["Download/s"], format_rate(net.download_bytes_per_sec))
            set_text(self.net_fields["Upload/s"], format_rate(net.upload_bytes_per_sec))
            set_text(self.net_fields["Total Recv"], format_bytes_gb(net.bytes_recv_total))
            set_text(self.net_fields["Total Sent"], format_bytes_gb(net.bytes_sent_total))

            lat = net.latency
            if lat is not None and lat.rtt_ms is not None:
                self._lat_tone = "warn" if lat.rtt_ms > 120.0 else "ok"
                set_text(self.latency_badge, f"Gateway {lat.target}  ·  {lat.rtt_ms:.1f} ms ({lat.status})")
            elif lat is not None:
                self._lat_tone = "muted"
                set_text(self.latency_badge, f"Gateway {lat.target}  ·  {lat.status}")
            else:
                self._lat_tone = "muted"
                set_text(self.latency_badge, "Gateway Latency: Probing…")
            set_css(self.latency_badge, _badge_css(self.colors, self._lat_tone))

            if_rows = []
            if_colors: list[Optional[str]] = []
            for iface in net.interfaces:
                spd = f"{iface.speed_mbps:,} Mbps" if iface.speed_mbps and iface.speed_mbps > 0 else "—"
                if_rows.append(
                    (
                        iface.name,
                        "UP" if iface.is_up else "DOWN",
                        spd,
                        iface.ipv4 or "—",
                        iface.ipv6 or "—",
                    )
                )
                if_colors.append(self.colors["accent"] if iface.is_up else self.colors["muted"])
            sync_table(
                self.iface_table,
                if_rows,
                col_alignments=(ALIGN_L, ALIGN_C, ALIGN_R, ALIGN_L, ALIGN_L),
                row_colors=if_colors,
                key_col=0,
            )

            set_text(self.sock_note_lbl, net.permission_note or "")
            sock_rows = [
                (
                    str(ps.pid),
                    ps.process_name,
                    str(ps.total_sockets),
                    str(ps.established_count),
                    str(ps.listen_count),
                    ps.sample_remote or "—",
                )
                for ps in net.process_activity
            ]
            sync_table(
                self.proc_sock_table,
                sock_rows,
                col_alignments=(ALIGN_R, ALIGN_L, ALIGN_R, ALIGN_R, ALIGN_R, ALIGN_L),
                key_col=0,
            )

            self._cached_connections = net.connections
            self._refresh_connections_table()
        else:
            for k in self.net_fields:
                set_text(self.net_fields[k], UNAVAILABLE)
            self._lat_tone = "muted"
            set_text(self.latency_badge, "Gateway: Unavailable")
            set_css(self.latency_badge, _badge_css(self.colors, self._lat_tone))

        self.net_spark.set_series(
            _history_series(history, "net_down"),
            _history_series(history, "net_up"),
        )


# ==============================================================================
# TAB 5: Processes
# ==============================================================================


class ProcessesTab(QWidget):
    """Flicker-free process manager with tree view, per-PID sparklines, and safe SIGTERM/SIGKILL."""

    COLUMN_SPECS: tuple[tuple[str, str], ...] = (
        ("PID", "pid"),
        ("Process", "name"),
        ("User", "username"),
        ("State", "status"),
        ("CPU %", "cpu_percent"),
        ("RAM %", "memory_percent"),
        ("RSS", "memory_rss_bytes"),
        ("Read/s", "io_read_bytes_per_sec"),
        ("Write/s", "io_write_bytes_per_sec"),
        ("Sockets", "net_connections"),
    )

    SORT_OPTIONS: tuple[tuple[str, str], ...] = (
        ("CPU %", "cpu_percent"),
        ("RAM %", "memory_percent"),
        ("RSS", "memory_rss_bytes"),
        ("Read/s", "io_read_bytes_per_sec"),
        ("Write/s", "io_write_bytes_per_sec"),
        ("Sockets", "net_connections"),
        ("PID", "pid"),
        ("Process", "name"),
        ("User", "username"),
        ("State", "status"),
    )

    def __init__(
        self,
        terminate_fn: Optional[Callable[[int, bool], object]] = None,
        process_history: Optional[object] = None,
        freeze_pid_fn: Optional[Callable[[int, bool], object]] = None,
        freeze_manager: Optional[object] = None,
        on_profiles_changed: Optional[Callable[[Optional[str]], None]] = None,
        on_open_profiles_tab: Optional[Callable[[Optional[str]], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.colors: dict[str, str] = DARK
        self.terminate_fn = terminate_fn
        self.freeze_pid_fn = freeze_pid_fn
        self.freeze_manager = freeze_manager
        self.on_profiles_changed = on_profiles_changed
        self.on_open_profiles_tab = on_open_profiles_tab
        self._process_history = process_history
        self._all_processes: list[ProcessInfo] = []
        self._by_pid: dict[int, ProcessInfo] = {}
        self._inspector_tone = "muted"
        self._sort_col: int = 4  # CPU %
        self._sort_desc: bool = True  # Highest -> Lowest by default

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(7)

        # Filter bar card (compact so entire screen fits cleanly above taskbar)
        bar_card, bar_lay = _make_card(margin=8, spacing=6)
        bar_row = QHBoxLayout()
        bar_row.setSpacing(8)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search PID, process name, user, command line…  (Click any column header to sort · Right-click row for actions)")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(lambda _t: self._refresh_table())
        bar_row.addWidget(self.search_edit, 1)

        bar_row.addWidget(_make_label("Filter", "small"))
        self.filter_combo = QComboBox()
        self.filter_combo.addItems(["All", "High Load", "Unresponsive", "With Network"])
        self.filter_combo.currentIndexChanged.connect(lambda _i: self._refresh_table())
        bar_row.addWidget(self.filter_combo)

        bar_row.addWidget(_make_label("Sort", "small"))
        self.sort_combo = QComboBox()
        for label_txt, key in self.SORT_OPTIONS:
            self.sort_combo.addItem(label_txt, key)
        self.sort_combo.currentIndexChanged.connect(self._on_sort_combo_changed)
        bar_row.addWidget(self.sort_combo)

        self.btn_sort_dir = _make_btn(
            "▼ High→Low",
            self._toggle_sort_direction,
            "outlined",
            "Toggle Highest-to-Lowest (▼) vs Lowest-to-Highest (▲) order",
        )
        bar_row.addWidget(self.btn_sort_dir)

        self.tree_check = QCheckBox("Tree View")
        self.tree_check.toggled.connect(lambda _c: self._refresh_table())
        bar_row.addWidget(self.tree_check)

        self.count_lbl = _make_label("0 processes", "small")
        bar_row.addWidget(self.count_lbl)
        bar_lay.addLayout(bar_row)
        root.addWidget(bar_card)

        # Main Processes QTableWidget with clickable sortable headers & right-click context menu
        table_card, table_lay = _make_card(margin=8, spacing=4)
        self.table = _make_table(
            tuple(lbl for lbl, _k in self.COLUMN_SPECS),
            col_widths={
                0: 76,
                2: 92,
                3: 84,
                4: 78,
                5: 78,
                6: 90,
                7: 90,
                8: 90,
                9: 74,
            },
            stretch_cols=(1,),
            min_height=136,
        )
        h_hdr = self.table.horizontalHeader()
        if h_hdr is not None:
            h_hdr.setSectionsClickable(True)
            h_hdr.setSortIndicatorShown(True)
            h_hdr.setSortIndicator(self._sort_col, Qt.SortOrder.DescendingOrder)
            h_hdr.sectionClicked.connect(self._on_header_clicked)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        self.table.itemSelectionChanged.connect(self._update_inspector)
        self._update_header_labels()
        table_lay.addWidget(self.table, 1)
        root.addWidget(table_card, 1)

        # Compact Selected Process Inspector panel (fits cleanly without clipping bottom buttons)
        insp_card, insp_lay = _make_card(margin=9, spacing=5)
        insp_hdr = QHBoxLayout()
        insp_hdr.setSpacing(10)
        self.insp_title_lbl = _make_label("Selected Process — Click or right-click any process row", "cardTitle", wrap=False)
        insp_hdr.addWidget(self.insp_title_lbl)
        self.insp_meta_lbl = _make_label("PID —  ·  User —  ·  PPID —  ·  State —", "muted", wrap=False)
        insp_hdr.addWidget(self.insp_meta_lbl, 1)
        self.insp_anomaly_badge = _make_label("No Selection", "badge")
        insp_hdr.addWidget(self.insp_anomaly_badge)
        insp_lay.addLayout(insp_hdr)

        self.insp_cmd_lbl = _make_label("Command: —", "small", wrap=False, selectable=True)
        insp_lay.addWidget(self.insp_cmd_lbl)

        sparks_row = QHBoxLayout()
        sparks_row.setSpacing(8)
        self.proc_cpu_spark = MultiSpark((("Process CPU %", "blue"),), fixed_max=100.0, height=38)
        self.proc_ram_spark = MultiSpark((("Process RAM %", "iris"),), fixed_max=100.0, height=38)
        sparks_row.addWidget(self.proc_cpu_spark, 1)
        sparks_row.addWidget(self.proc_ram_spark, 1)
        insp_lay.addLayout(sparks_row)

        act_row = QHBoxLayout()
        act_row.setSpacing(7)
        self.term_status_lbl = _make_label("Tip: Click any column header to sort · Right-click any process to terminate, freeze, or add to Studio / Gamer / Developer profile.", "small", wrap=False)
        act_row.addWidget(self.term_status_lbl, 1)

        self.btn_add_profile = _make_btn(
            "Add to Freeze Profile ▾",
            self._open_add_profile_menu_from_button,
            "outlined",
            "Add selected process/app to Studio, Gamer, Developer, or a custom Freeze Profile",
        )
        self.btn_freeze_now = _make_btn(
            "Freeze Process",
            self._toggle_selected_freeze,
            "",
            "Immediately pause (SIGSTOP) or resume (SIGCONT) the selected user process",
        )
        self.btn_sigterm = _make_btn(
            "Terminate (SIGTERM)",
            lambda: self._confirm_terminate(force=False),
            "outlined",
            "Request graceful termination (SIGTERM) for the selected process",
        )
        self.btn_sigkill = _make_btn(
            "Force Kill (SIGKILL)",
            lambda: self._confirm_terminate(force=True),
            "",
            "Immediately force-kill (SIGKILL) the selected process",
        )
        self.btn_add_profile.setEnabled(False)
        self.btn_freeze_now.setEnabled(False)
        self.btn_sigterm.setEnabled(False)
        self.btn_sigkill.setEnabled(False)
        act_row.addWidget(self.btn_add_profile)
        act_row.addWidget(self.btn_freeze_now)
        act_row.addWidget(self.btn_sigterm)
        act_row.addWidget(self.btn_sigkill)
        insp_lay.addLayout(act_row)

        root.addWidget(insp_card)
        self.apply_theme(DARK)

    def focus_search(self) -> None:
        self.search_edit.setFocus()
        self.search_edit.selectAll()

    def apply_theme(self, colors: dict[str, str]) -> None:
        self.colors = colors
        set_css(self, _supplemental_tab_css(colors))
        set_css(self.insp_anomaly_badge, _badge_css(colors, self._inspector_tone))
        set_css(
            self.btn_sigkill,
            f"QPushButton {{color:{colors['warn']};background:{colors['badbg']};"
            f"border:1px solid {colors['warn']};border-radius:8px;padding:7px 12px;font-weight:600;}}"
            f"QPushButton:hover {{background:{colors['raised']};}}"
            f"QPushButton:disabled {{color:{colors['muted']};background:transparent;border:1px solid {colors['border']};}}",
        )
        self.proc_cpu_spark.apply_theme(colors)
        self.proc_ram_spark.apply_theme(colors)

    def _selected_pid(self) -> Optional[int]:
        sel_model = self.table.selectionModel()
        sel_rows = sel_model.selectedRows() if sel_model is not None else []
        if not sel_rows:
            return None
        r = sel_rows[0].row()
        item = self.table.item(r, 0)
        if item is None:
            return None
        raw = item.data(ROLE)
        try:
            return int(raw if raw is not None else item.text())
        except (TypeError, ValueError):
            return None

    def _get_freeze_manager(self):
        if self.freeze_manager is None:
            tc = _get_telemetry_core()
            self.freeze_manager = tc.FreezeProfileManager()
        return self.freeze_manager

    def _update_header_labels(self) -> None:
        arrow = " ▼" if self._sort_desc else " ▲"
        labels = [
            f"{lbl}{arrow}" if idx == self._sort_col else lbl
            for idx, (lbl, _k) in enumerate(self.COLUMN_SPECS)
        ]
        self.table.setHorizontalHeaderLabels(labels)
        h_hdr = self.table.horizontalHeader()
        if h_hdr is not None:
            order = Qt.SortOrder.DescendingOrder if self._sort_desc else Qt.SortOrder.AscendingOrder
            h_hdr.setSortIndicator(self._sort_col, order)
        set_text(self.btn_sort_dir, "▼ High→Low" if self._sort_desc else "▲ Low→High")

    def _on_header_clicked(self, col_idx: int) -> None:
        if not (0 <= col_idx < len(self.COLUMN_SPECS)):
            return
        if col_idx == self._sort_col:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_col = col_idx
            self._sort_desc = True  # First click lists Highest -> Lowest; second click reverses!
        sort_key = self.COLUMN_SPECS[self._sort_col][1]
        self.sort_combo.blockSignals(True)
        c_idx = self.sort_combo.findData(sort_key)
        if c_idx >= 0:
            self.sort_combo.setCurrentIndex(c_idx)
        self.sort_combo.blockSignals(False)
        self._update_header_labels()
        self._refresh_table()

    def _on_sort_combo_changed(self, _idx: int) -> None:
        chosen_key = self.sort_combo.currentData()
        if not isinstance(chosen_key, str):
            return
        for idx, (_lbl, key) in enumerate(self.COLUMN_SPECS):
            if key == chosen_key:
                self._sort_col = idx
                self._sort_desc = True
                break
        self._update_header_labels()
        self._refresh_table()

    def _toggle_sort_direction(self) -> None:
        self._sort_desc = not self._sort_desc
        self._update_header_labels()
        self._refresh_table()

    def _sort_key_name(self) -> tuple[str, bool]:
        idx = max(0, min(len(self.COLUMN_SPECS) - 1, self._sort_col))
        return self.COLUMN_SPECS[idx][1], self._sort_desc

    def _refresh_table(self) -> None:
        tc = _get_telemetry_core()
        sort_by, descending = self._sort_key_name()
        filtered = tc.filter_and_sort_processes(
            self._all_processes,
            search_query=self.search_edit.text(),
            sort_by=sort_by,
            descending=descending,
            status_filter=self.filter_combo.currentText(),
        )
        set_text(self.count_lbl, f"{len(filtered):,} / {len(self._all_processes):,} processes")

        rows = []
        row_colors: list[Optional[str]] = []
        if self.tree_check.isChecked():
            tree_rows = tc.build_process_tree(filtered, sort_by=sort_by, descending=descending)
            iter_items = [(tr.process, tr.depth) for tr in tree_rows]
        else:
            iter_items = [(p, 0) for p in filtered]

        for proc, depth in iter_items:
            indent = ("  " * min(depth, 6) + "└─ ") if depth > 0 else ""
            rows.append(
                (
                    (str(proc.pid), proc.pid),
                    f"{indent}{proc.name}",
                    proc.username,
                    proc.status,
                    f"{proc.cpu_percent:.1f}%",
                    f"{proc.memory_percent:.1f}%",
                    format_bytes(proc.memory_rss_bytes),
                    format_rate(proc.io_read_bytes_per_sec) if proc.io_read_bytes_per_sec is not None else "—",
                    format_rate(proc.io_write_bytes_per_sec) if proc.io_write_bytes_per_sec is not None else "—",
                    str(proc.net_connections),
                )
            )
            if proc.unresponsive:
                row_colors.append(self.colors["warn"])
            elif proc.high_resource:
                row_colors.append(self.colors["amber"])
            else:
                row_colors.append(None)

        sync_table(
            self.table,
            rows,
            col_alignments=(
                ALIGN_R,
                ALIGN_L,
                ALIGN_L,
                ALIGN_C,
                ALIGN_R,
                ALIGN_R,
                ALIGN_R,
                ALIGN_R,
                ALIGN_R,
                ALIGN_R,
            ),
            row_colors=row_colors,
            key_col=0,
        )
        self._update_inspector()

    def _update_inspector(self) -> None:
        pid = self._selected_pid()
        proc = self._by_pid.get(pid) if pid is not None else None
        if proc is None:
            set_text(self.insp_title_lbl, "Selected Process — Click or right-click any process row")
            set_text(self.insp_meta_lbl, "PID —  ·  User —  ·  PPID —  ·  State —")
            set_text(self.insp_cmd_lbl, "Command: —")
            self._inspector_tone = "muted"
            set_text(self.insp_anomaly_badge, "No Selection")
            set_css(self.insp_anomaly_badge, _badge_css(self.colors, self._inspector_tone))
            self.proc_cpu_spark.set_series(())
            self.proc_ram_spark.set_series(())
            self.btn_add_profile.setEnabled(False)
            self.btn_freeze_now.setEnabled(False)
            self.btn_sigterm.setEnabled(False)
            self.btn_sigkill.setEnabled(False)
            return

        set_text(self.insp_title_lbl, f"{proc.name}  (PID {proc.pid})")
        threads_s = str(proc.num_threads) if proc.num_threads is not None else "—"
        set_text(
            self.insp_meta_lbl,
            f"User: {proc.username}  ·  PPID: {proc.ppid}  ·  Threads: {threads_s}  ·  "
            f"State: {proc.status}  ·  RSS: {format_bytes(proc.memory_rss_bytes)}  ·  Sockets: {proc.net_connections}",
        )
        cmd = proc.cmdline or proc.name
        short_cmd = cmd if len(cmd) <= 135 else (cmd[:132] + "…")
        set_text(self.insp_cmd_lbl, f"Command: {short_cmd}")
        self.insp_cmd_lbl.setToolTip(cmd)

        if proc.unresponsive:
            self._inspector_tone = "crit"
            set_text(self.insp_anomaly_badge, f"Unresponsive ({proc.unresponsive_reason or proc.status})")
        elif proc.high_resource:
            self._inspector_tone = "warn"
            set_text(self.insp_anomaly_badge, "High Resource Load")
        else:
            self._inspector_tone = "ok"
            set_text(self.insp_anomaly_badge, "Nominal")
        set_css(self.insp_anomaly_badge, _badge_css(self.colors, self._inspector_tone))

        cpu_hist: list[float] = []
        mem_hist: list[float] = []
        if self._process_history is not None and hasattr(self._process_history, "get_history"):
            try:
                cpu_hist, mem_hist = self._process_history.get_history(proc.pid)  # type: ignore[attr-defined]
            except Exception:
                cpu_hist, mem_hist = [], []
        if not cpu_hist:
            cpu_hist = [proc.cpu_percent]
        if not mem_hist:
            mem_hist = [proc.memory_percent]
        self.proc_cpu_spark.set_series(cpu_hist)
        self.proc_ram_spark.set_series(mem_hist)

        is_zombie = proc.status.lower() == "zombie"
        can_signal = proc.pid > 1 and proc.pid != os.getpid() and not is_zombie
        self.btn_sigterm.setEnabled(can_signal)
        self.btn_sigkill.setEnabled(can_signal)
        self.btn_add_profile.setEnabled(proc.pid > 1 and proc.pid != os.getpid())
        is_stopped = proc.status.lower() == "stopped"
        set_text(self.btn_freeze_now, "Resume Process" if is_stopped else "Freeze Process")
        self.btn_freeze_now.setEnabled(can_signal)

    def _menu_stylesheet(self) -> str:
        c = self.colors
        return (
            f"QMenu {{background:{c['panel']};color:{c['ink']};border:1px solid {c['border']};"
            f"border-radius:9px;padding:6px;font:13px 'Noto Sans';}}"
            f"QMenu::item {{padding:6px 14px;border-radius:6px;}}"
            f"QMenu::item:selected {{background:{c['raised']};color:{c['accent']};}}"
            f"QMenu::item:disabled {{color:{c['muted']};}}"
            f"QMenu::separator {{height:1px;background:{c['border']};margin:4px 6px;}}"
        )

    def _populate_profile_submenu(self, menu: QMenu, proc: ProcessInfo) -> None:
        mgr = self._get_freeze_manager()
        tc = _get_telemetry_core()
        prot, why = tc.is_target_freeze_protected("process", proc.name, cmdline=proc.cmdline, pid=proc.pid)
        if prot:
            act_prot = QAction(f"Protected: {why[:72]}", menu)
            act_prot.setEnabled(False)
            menu.addAction(act_prot)
            return

        existing_in = set(mgr.profiles_containing_process(proc.name))
        for prof in mgr.list_profiles():
            already = prof.name in existing_in
            prefix = "✓ " if already else "+ "
            act = QAction(f"{prefix}{prof.name}  ({len(prof.targets)} item{'s' if len(prof.targets) != 1 else ''})", menu)
            if already:
                act.triggered.connect(lambda _c=False, pn=prof.name, p=proc: self._remove_proc_from_profile(pn, p))
                act.setToolTip(f"Click to remove '{proc.name}' from {prof.name}")
            else:
                act.triggered.connect(lambda _c=False, pn=prof.name, p=proc: self._add_proc_to_profile(pn, p))
            menu.addAction(act)

        menu.addSeparator()
        act_new = QAction(f"+ Create New Freeze Profile with '{proc.name}'…", menu)
        act_new.triggered.connect(lambda _c=False, p=proc: self._create_profile_with_proc(p))
        menu.addAction(act_new)

        if callable(self.on_open_profiles_tab):
            act_open = QAction("Open Freeze Profiles Manager →", menu)
            act_open.triggered.connect(lambda _c=False: self.on_open_profiles_tab(None))
            menu.addAction(act_open)

    def _open_add_profile_menu_from_button(self) -> None:
        pid = self._selected_pid()
        proc = self._by_pid.get(pid) if pid is not None else None
        if proc is None:
            return
        menu = QMenu(self)
        menu.setStyleSheet(self._menu_stylesheet())
        self._populate_profile_submenu(menu, proc)
        menu.exec(self.btn_add_profile.mapToGlobal(QPoint(0, self.btn_add_profile.height() + 2)))

    def _show_context_menu(self, pos: QPoint) -> None:
        row = self.table.rowAt(pos.y())
        if row >= 0:
            self.table.selectRow(row)
        pid = self._selected_pid()
        proc = self._by_pid.get(pid) if pid is not None else None
        if proc is None:
            return

        menu = QMenu(self)
        menu.setStyleSheet(self._menu_stylesheet())

        hdr_act = QAction(f"{proc.name}  (PID {proc.pid} · {proc.username} · {proc.cpu_percent:.1f}% CPU)", menu)
        hdr_act.setEnabled(False)
        menu.addAction(hdr_act)
        menu.addSeparator()

        is_zombie = proc.status.lower() == "zombie"
        is_stopped = proc.status.lower() == "stopped"
        can_signal = proc.pid > 1 and proc.pid != os.getpid() and not is_zombie

        act_term = QAction("Terminate Process (SIGTERM)", menu)
        act_term.setEnabled(can_signal)
        act_term.triggered.connect(lambda _c=False: self._confirm_terminate(force=False))
        menu.addAction(act_term)

        act_kill = QAction("Force Kill Process (SIGKILL)", menu)
        act_kill.setEnabled(can_signal)
        act_kill.triggered.connect(lambda _c=False: self._confirm_terminate(force=True))
        menu.addAction(act_kill)

        act_frz = QAction(
            "Resume Frozen Process (SIGCONT)" if is_stopped else "Freeze Process Now (SIGSTOP)",
            menu,
        )
        act_frz.setEnabled(can_signal)
        act_frz.triggered.connect(lambda _c=False: self._toggle_selected_freeze())
        menu.addAction(act_frz)

        menu.addSeparator()
        prof_sub = menu.addMenu(f"Freeze Profiles (Studio / Gamer / Developer) — '{proc.name}'")
        if prof_sub is not None:
            prof_sub.setStyleSheet(self._menu_stylesheet())
            self._populate_profile_submenu(prof_sub, proc)

        existing = self._get_freeze_manager().profiles_containing_process(proc.name)
        if existing:
            rem_sub = menu.addMenu(f"Remove '{proc.name}' from Profile ({len(existing)})")
            if rem_sub is not None:
                rem_sub.setStyleSheet(self._menu_stylesheet())
                for pn in existing:
                    r_act = QAction(f"Remove from {pn}", rem_sub)
                    r_act.triggered.connect(lambda _c=False, name=pn, p=proc: self._remove_proc_from_profile(name, p))
                    rem_sub.addAction(r_act)

        menu.addSeparator()
        act_copy = QAction("Copy Command Line & PID", menu)
        act_copy.triggered.connect(lambda _c=False, p=proc: self._copy_proc_info(p))
        menu.addAction(act_copy)

        vp = self.table.viewport()
        global_pt = vp.mapToGlobal(pos) if vp is not None else self.table.mapToGlobal(pos)
        menu.exec(global_pt)

    def _copy_proc_info(self, proc: ProcessInfo) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(f"PID {proc.pid} ({proc.name}): {proc.cmdline or proc.name}")
            set_text(self.term_status_lbl, f"Copied PID {proc.pid} ({proc.name}) command line to clipboard.")

    def _add_proc_to_profile(self, profile_name: str, proc: ProcessInfo) -> None:
        ok, msg = self._get_freeze_manager().add_target(profile_name, "process", proc.name, proc.name)
        set_text(self.term_status_lbl, msg)
        if not ok:
            QMessageBox.information(self, "Freeze Profile Guard", msg)
        elif callable(self.on_profiles_changed):
            self.on_profiles_changed(profile_name)

    def _remove_proc_from_profile(self, profile_name: str, proc: ProcessInfo) -> None:
        _ok, msg = self._get_freeze_manager().remove_target(profile_name, "process", proc.name)
        set_text(self.term_status_lbl, msg)
        if callable(self.on_profiles_changed):
            self.on_profiles_changed(profile_name)

    def _create_profile_with_proc(self, proc: ProcessInfo) -> None:
        tc = _get_telemetry_core()
        prot, why = tc.is_target_freeze_protected("process", proc.name, cmdline=proc.cmdline, pid=proc.pid)
        if prot:
            QMessageBox.warning(self, "Protected Process", why)
            return
        name, ok = QInputDialog.getText(
            self,
            "Create New Freeze Profile",
            f"Profile name (will include '{proc.name}'):",
        )
        if not ok or not name.strip():
            return
        mgr = self._get_freeze_manager()
        created, msg = mgr.create_profile(name.strip())
        if not created:
            QMessageBox.warning(self, "Create Freeze Profile", msg)
            return
        _added, add_msg = mgr.add_target(name.strip(), "process", proc.name, proc.name)
        set_text(self.term_status_lbl, f"{msg} {add_msg}")
        if callable(self.on_profiles_changed):
            self.on_profiles_changed(name.strip())

    def _toggle_selected_freeze(self) -> None:
        pid = self._selected_pid()
        proc = self._by_pid.get(pid) if pid is not None else None
        if proc is None:
            return
        want_freeze = proc.status.lower() != "stopped"
        if callable(self.freeze_pid_fn):
            res = self.freeze_pid_fn(proc.pid, want_freeze)
        else:
            tc = _get_telemetry_core()
            res = tc.SystemMonitor().toggle_freeze_pid(proc.pid, freeze=want_freeze)
        msg = str(getattr(res, "message", "Updated process freeze state."))
        set_text(self.term_status_lbl, msg)
        if getattr(res, "success", True) is False:
            QMessageBox.warning(self, "Process Freeze Guard", msg)

    def _confirm_terminate(self, *, force: bool) -> None:
        pid = self._selected_pid()
        proc = self._by_pid.get(pid) if pid is not None else None
        if proc is None:
            return
        sig_label = "SIGKILL (Force Kill)" if force else "SIGTERM (Graceful Terminate)"
        detail = (
            "SIGKILL immediately terminates the process without saving unsaved work."
            if force
            else "SIGTERM asks the process to shut down cleanly."
        )
        ans = QMessageBox.question(
            self,
            "Confirm Process Signal",
            f"Send {sig_label} to '{proc.name}' (PID {proc.pid}, user {proc.username})?\n\n{detail}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        if not callable(self.terminate_fn):
            set_text(self.term_status_lbl, "Process termination handler is not connected.")
            return
        res = self.terminate_fn(proc.pid, force)
        if hasattr(res, "message"):
            msg = str(getattr(res, "message"))
            set_text(self.term_status_lbl, msg)
            if getattr(res, "success", True) is False:
                QMessageBox.warning(self, "Process Termination", msg)
        else:
            set_text(self.term_status_lbl, f"Dispatched {sig_label} to PID {proc.pid} ({proc.name}).")

    def notify_termination_result(self, result: object) -> None:
        if hasattr(result, "message"):
            set_text(self.term_status_lbl, str(getattr(result, "message")))

    def update_data(
        self,
        processes_or_snapshot: object = None,
        process_history: Optional[object] = None,
        *,
        processes: Optional[Sequence[ProcessInfo]] = None,
        **_kwargs,
    ) -> None:
        if process_history is not None:
            self._process_history = process_history
        proc_seq: Optional[Sequence[ProcessInfo]] = processes
        if proc_seq is None and isinstance(processes_or_snapshot, (list, tuple)):
            proc_seq = processes_or_snapshot  # type: ignore[assignment]
        if proc_seq is None:
            return
        self._all_processes = list(proc_seq)
        self._by_pid = {p.pid: p for p in self._all_processes}
        self._refresh_table()


# ==============================================================================
# TAB 6: Alerts & Diagnostics
# ==============================================================================


class AlertsDiagnosticsTab(QWidget):
    """Grounded system health diagnostics, deep failure/improvement analyzer, txt export, and alerts."""

    def __init__(
        self,
        alert_engine: Optional[object] = None,
        ai_manager: Optional[object] = None,
        freeze_manager: Optional[object] = None,
        ask_ai_callback: Optional[Callable[[str], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.colors: dict[str, str] = DARK
        self._alert_engine = alert_engine
        self._ai_manager = ai_manager
        self._freeze_manager = freeze_manager
        self._ask_ai_callback = ask_ai_callback
        self._latest_snapshot: Optional[SystemSnapshot] = None
        self._latest_processes: list[ProcessInfo] = []
        self._latest_power_profile: Optional[str] = None
        self._latest_report: Optional[SystemDiagnosticReport] = None
        self._latest_deep = None
        self._prefs_loaded_for: Optional[int] = None
        self._diag_tone = "muted"
        self._deep_tone = "muted"

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        body = QWidget()
        root = QVBoxLayout(body)
        root.setContentsMargins(2, 2, 4, 2)
        root.setSpacing(11)

        # Card 0: Deep Hardware, Fan, Thermal & Service Failure / Improvement Analyzer
        deep_card, deep_lay = _make_card()
        deep_hdr = QHBoxLayout()
        deep_hdr.setSpacing(8)
        deep_hdr.addWidget(_make_label("Full-System & Utility Failure-Risk / Improvement Analyzer", "cardTitle"))
        self.deep_badge = _make_label("ANALYZING…", "badge")
        deep_hdr.addWidget(self.deep_badge)
        deep_hdr.addStretch(1)

        self.deep_filter_combo = QComboBox()
        self.deep_filter_combo.addItems([
            "All Audited Areas",
            "Needs Attention Only (Failure Risk + Improve)",
            "Services & Processes",
            "Cooling & Fans",
            "Thermals",
            "Storage & SMART",
            "CPU & Power",
            "Memory & GPU",
            "DEV UTILITIES",
        ])
        self.deep_filter_combo.currentIndexChanged.connect(lambda _i: self._refresh_deep_table())
        deep_hdr.addWidget(self.deep_filter_combo)

        self.btn_run_deep = _make_btn(
            "Analyze System & Utility",
            self.run_diagnostics_now,
            "primary",
            "Scan all services, fans, temperatures, SMART drives, battery wear, and DEV UTILITIES capabilities for improvement or failure signs",
        )
        self.btn_ask_ai_diag = _make_btn(
            "Ask Local AI About Findings",
            self._send_findings_to_ai,
            "outlined",
            "Send any detected warnings or improvement opportunities to Local AI for step-by-step guidance",
        )
        deep_hdr.addWidget(self.btn_run_deep)
        deep_hdr.addWidget(self.btn_ask_ai_diag)
        deep_lay.addLayout(deep_hdr)

        self.deep_summary_lbl = _make_label(
            "Audits systemd system/user services, zombie/stuck processes, fan tachometers & bearing risk, CPU/GPU/NVMe thermal paste & headroom, SMART flash wear/media errors, and DEV UTILITIES health.",
            "muted",
            wrap=True,
        )
        deep_lay.addWidget(self.deep_summary_lbl)

        self.deep_table = _make_table(
            ("Severity", "Area", "Component", "Observed Condition / Telemetry", "Recommended Improvement / Fix"),
            col_widths={0: 96, 1: 145, 2: 185},
            stretch_cols=(3, 4),
            min_height=210,
        )
        deep_lay.addWidget(self.deep_table)
        root.addWidget(deep_card)

        # Card 1: System Health Diagnostics (8-Subsystem Summary)
        diag_card, diag_lay = _make_card()
        diag_hdr = QHBoxLayout()
        diag_hdr.addWidget(_make_label("8-Subsystem Health Snapshot", "cardTitle"))
        self.diag_badge = _make_label("PENDING", "badge")
        diag_hdr.addWidget(self.diag_badge)
        diag_hdr.addStretch(1)
        self.btn_run_diag = _make_btn("Refresh Snapshot", self.run_diagnostics_now, "outlined")
        self.btn_export_diag = _make_btn("Export Full Report…", self.export_diagnostics_report)
        diag_hdr.addWidget(self.btn_run_diag)
        diag_hdr.addWidget(self.btn_export_diag)
        diag_lay.addLayout(diag_hdr)

        self.diag_summary_lbl = _make_label("Waiting for live telemetry snapshot to run subsystem checks…", "muted", wrap=True)
        diag_lay.addWidget(self.diag_summary_lbl)

        self.diag_table = _make_table(
            ("Status", "Subsystem", "Headline", "Details"),
            col_widths={0: 84, 1: 155, 2: 270},
            stretch_cols=(3,),
            min_height=190,
        )
        diag_lay.addWidget(self.diag_table)
        root.addWidget(diag_card)

        # Card 2: Alert Thresholds & History
        al_card, al_lay = _make_card()
        al_hdr = QHBoxLayout()
        al_hdr.addWidget(_make_label("Alert Thresholds & History", "cardTitle"))
        al_hdr.addStretch(1)
        self.alert_status_lbl = _make_label("", "small")
        al_hdr.addWidget(self.alert_status_lbl)
        al_lay.addLayout(al_hdr)

        spin_grid = QGridLayout()
        spin_grid.setHorizontalSpacing(12)
        spin_grid.setVerticalSpacing(8)

        self.sp_cpu_warn = self._make_dspin(45.0, 105.0, 80.0, " °C")
        self.sp_cpu_crit = self._make_dspin(50.0, 115.0, 92.0, " °C")
        self.sp_gpu_warn = self._make_dspin(45.0, 100.0, 80.0, " °C")
        self.sp_gpu_crit = self._make_dspin(50.0, 110.0, 90.0, " °C")
        self.sp_ram_warn = self._make_dspin(50.0, 98.0, 85.0, " %")
        self.sp_ram_crit = self._make_dspin(55.0, 99.5, 95.0, " %")
        self.sp_disk_warn = self._make_dspin(50.0, 98.0, 85.0, " %")
        self.sp_disk_crit = self._make_dspin(55.0, 99.5, 95.0, " %")

        self.sp_fan_rpm = QSpinBox()
        self.sp_fan_rpm.setRange(1500, 15000)
        self.sp_fan_rpm.setSingleStep(250)
        self.sp_fan_rpm.setValue(6500)
        self.sp_fan_rpm.setSuffix(" RPM")

        self.sp_cooldown = QSpinBox()
        self.sp_cooldown.setRange(5, 3600)
        self.sp_cooldown.setSingleStep(15)
        self.sp_cooldown.setValue(60)
        self.sp_cooldown.setSuffix(" s")

        threshold_items = (
            ("CPU Warn °C", self.sp_cpu_warn),
            ("CPU Crit °C", self.sp_cpu_crit),
            ("GPU Warn °C", self.sp_gpu_warn),
            ("GPU Crit °C", self.sp_gpu_crit),
            ("RAM Warn %", self.sp_ram_warn),
            ("RAM Crit %", self.sp_ram_crit),
            ("Disk Warn %", self.sp_disk_warn),
            ("Disk Crit %", self.sp_disk_crit),
            ("Max Fan RPM", self.sp_fan_rpm),
            ("Cooldown s", self.sp_cooldown),
        )
        for idx, (lbl_txt, widget) in enumerate(threshold_items):
            r, c = divmod(idx, 5)
            spin_grid.addWidget(_make_label(lbl_txt, "small"), r * 2, c)
            spin_grid.addWidget(widget, r * 2 + 1, c)
        al_lay.addLayout(spin_grid)

        chk_row = QHBoxLayout()
        chk_row.setSpacing(16)
        self.chk_throttling = QCheckBox("Thermal Throttling Alerts")
        self.chk_fan = QCheckBox("Abnormal Fan Alerts")
        self.chk_desktop = QCheckBox("Desktop Notifications")
        self.chk_mute = QCheckBox("Mute All")
        for chk in (self.chk_throttling, self.chk_fan, self.chk_desktop, self.chk_mute):
            chk_row.addWidget(chk)
        chk_row.addStretch(1)
        al_lay.addLayout(chk_row)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.btn_save_thresh = _make_btn("Save Thresholds", self.save_thresholds, "primary")
        self.btn_ack_all = _make_btn("Acknowledge All", self.acknowledge_all_alerts, "outlined")
        self.btn_clear_hist = _make_btn("Clear History", self.clear_alert_history)
        btn_row.addWidget(self.btn_save_thresh)
        btn_row.addWidget(self.btn_ack_all)
        btn_row.addWidget(self.btn_clear_hist)
        btn_row.addStretch(1)
        al_lay.addLayout(btn_row)

        self.alerts_table = _make_table(
            ("Time", "Severity", "Category", "Alert", "Value", "Threshold", "State"),
            col_widths={0: 145, 1: 76, 2: 98, 4: 86, 5: 94, 6: 110},
            stretch_cols=(3,),
            min_height=185,
        )
        al_lay.addWidget(self.alerts_table)
        root.addWidget(al_card)
        root.addStretch(1)

        outer.addWidget(_wrap_scroll(body))
        self._ensure_engine_loaded()
        self.apply_theme(DARK)

    @staticmethod
    def _make_dspin(low: float, high: float, val: float, suffix: str) -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setDecimals(1)
        sp.setRange(low, high)
        sp.setSingleStep(1.0)
        sp.setValue(val)
        sp.setSuffix(suffix)
        return sp

    def _get_engine(self):
        if self._alert_engine is None:
            tc = _get_telemetry_core()
            self._alert_engine = tc.AlertEngine()
        return self._alert_engine

    def _ensure_engine_loaded(self) -> None:
        try:
            eng = self._get_engine()
        except Exception:
            return
        if self._prefs_loaded_for == id(eng):
            return
        self._prefs_loaded_for = id(eng)
        prefs = eng.preferences
        self.sp_cpu_warn.setValue(float(prefs.cpu_temp_warn_c))
        self.sp_cpu_crit.setValue(float(prefs.cpu_temp_crit_c))
        self.sp_gpu_warn.setValue(float(prefs.gpu_temp_warn_c))
        self.sp_gpu_crit.setValue(float(prefs.gpu_temp_crit_c))
        self.sp_ram_warn.setValue(float(prefs.ram_warn_percent))
        self.sp_ram_crit.setValue(float(prefs.ram_crit_percent))
        self.sp_disk_warn.setValue(float(prefs.disk_warn_percent))
        self.sp_disk_crit.setValue(float(prefs.disk_crit_percent))
        self.sp_fan_rpm.setValue(int(prefs.fan_max_rpm))
        self.sp_cooldown.setValue(int(prefs.cooldown_seconds))
        self.chk_throttling.setChecked(bool(prefs.alert_thermal_throttling))
        self.chk_fan.setChecked(bool(prefs.alert_fan_abnormal))
        self.chk_desktop.setChecked(bool(prefs.desktop_notifications))
        self.chk_mute.setChecked(bool(prefs.muted))

    def apply_theme(self, colors: dict[str, str]) -> None:
        self.colors = colors
        set_css(self, _supplemental_tab_css(colors))
        set_css(self.diag_badge, _badge_css(colors, self._diag_tone))
        set_css(self.deep_badge, _badge_css(colors, self._deep_tone))
        if self._latest_deep is not None:
            self._refresh_deep_table()

    def save_thresholds(self) -> None:
        tc = _get_telemetry_core()
        eng = self._get_engine()
        cur = eng.preferences.to_dict() if hasattr(eng.preferences, "to_dict") else {}
        cur.update(
            cpu_temp_warn_c=self.sp_cpu_warn.value(),
            cpu_temp_crit_c=max(self.sp_cpu_warn.value() + 2.0, self.sp_cpu_crit.value()),
            gpu_temp_warn_c=self.sp_gpu_warn.value(),
            gpu_temp_crit_c=max(self.sp_gpu_warn.value() + 2.0, self.sp_gpu_crit.value()),
            ram_warn_percent=self.sp_ram_warn.value(),
            ram_crit_percent=max(self.sp_ram_warn.value() + 2.0, self.sp_ram_crit.value()),
            disk_warn_percent=self.sp_disk_warn.value(),
            disk_crit_percent=max(self.sp_disk_warn.value() + 2.0, self.sp_disk_crit.value()),
            fan_max_rpm=self.sp_fan_rpm.value(),
            cooldown_seconds=self.sp_cooldown.value(),
            alert_thermal_throttling=self.chk_throttling.isChecked(),
            alert_fan_abnormal=self.chk_fan.isChecked(),
            desktop_notifications=self.chk_desktop.isChecked(),
            muted=self.chk_mute.isChecked(),
        )
        new_prefs = tc.AlertPreferences.from_dict(cur)
        applied = eng.update_preferences(new_prefs, persist=True)
        self._prefs_loaded_for = None
        self._ensure_engine_loaded()
        if self._latest_snapshot is not None:
            eng.evaluate(self._latest_snapshot)
        self._refresh_alerts_table()
        set_text(
            self.alert_status_lbl,
            f"Saved thresholds (CPU {applied.cpu_temp_warn_c:.0f}/{applied.cpu_temp_crit_c:.0f}°C, "
            f"RAM {applied.ram_warn_percent:.0f}/{applied.ram_crit_percent:.0f}%).",
        )

    def acknowledge_all_alerts(self) -> None:
        eng = self._get_engine()
        eng.acknowledge_all()
        self._refresh_alerts_table()
        set_text(self.alert_status_lbl, "All active alerts acknowledged.")

    def clear_alert_history(self) -> None:
        eng = self._get_engine()
        eng.clear_history()
        self._refresh_alerts_table()
        set_text(self.alert_status_lbl, "Alert history cleared.")

    def run_diagnostics_now(self) -> None:
        tc = _get_telemetry_core()
        eng = self._get_engine()
        active = eng.active_alerts() if eng is not None else ()

        ollama_desc: Optional[str] = None
        if self._ai_manager is not None:
            try:
                st = self._ai_manager.detect_status(force=False)  # type: ignore[attr-defined]
                ollama_desc = st.state
            except Exception:
                ollama_desc = None

        fn = tc.run_system_diagnostics
        sig = inspect.signature(fn)
        if "ollama_state" in sig.parameters:
            report = fn(self._latest_snapshot, active, ollama_state=ollama_desc)
        elif "ai_state" in sig.parameters:
            report = fn(self._latest_snapshot, active, ai_state=ollama_desc)
        else:
            report = fn(self._latest_snapshot, active)
        self._latest_report = report
        self._render_diagnostic_report(report)

        analyze_fn = getattr(tc, "analyze_system_health_and_improvements", None)
        if callable(analyze_fn):
            fp_sum = (
                self._freeze_manager.active_session_summary()
                if self._freeze_manager is not None and hasattr(self._freeze_manager, "active_session_summary")
                else None
            )
            deep = analyze_fn(
                self._latest_snapshot,
                processes=self._latest_processes,
                alerts=active,
                ollama_state=ollama_desc,
                power_profile=self._latest_power_profile,
                freeze_summary=fp_sum,
            )
            self._latest_deep = deep
            self._render_deep_analysis(deep)

    def _render_deep_analysis(self, deep) -> None:
        self._latest_deep = deep
        verdict = str(getattr(deep, "overall_verdict", "INFO")).upper()
        score = int(getattr(deep, "health_score", 100))
        if "FAILURE" in verdict:
            self._deep_tone = "crit"
        elif "IMPROVEMENT" in verdict:
            self._deep_tone = "warn"
        elif verdict == "OPTIMAL":
            self._deep_tone = "ok"
        else:
            self._deep_tone = "info"
        set_text(self.deep_badge, f"SCORE {score}/100 · {verdict}")
        set_css(self.deep_badge, _badge_css(self.colors, self._deep_tone))
        set_text(self.deep_summary_lbl, str(getattr(deep, "summary", "")))
        self._refresh_deep_table()

    def _refresh_deep_table(self) -> None:
        deep = self._latest_deep
        if deep is None:
            return
        flt = self.deep_filter_combo.currentText()
        rows = []
        colors_list: list[Optional[str]] = []
        for idx, f in enumerate(getattr(deep, "findings", ())):
            if flt == "Needs Attention Only (Failure Risk + Improve)" and f.severity == "HEALTHY":
                continue
            elif flt not in ("All Audited Areas", "Needs Attention Only (Failure Risk + Improve)") and f.category != flt:
                continue
            sev_lbl = "FAIL RISK" if f.severity == "FAIL_RISK" else f.severity
            rows.append(
                (
                    (sev_lbl, f"{f.category}:{f.component}:{idx}"),
                    f.category,
                    f.component,
                    f.observation,
                    f.recommendation,
                )
            )
            if f.severity == "FAIL_RISK":
                colors_list.append(self.colors["warn"])
            elif f.severity == "IMPROVE":
                colors_list.append(self.colors["amber"])
            else:
                colors_list.append(self.colors["accent"])

        sync_table(
            self.deep_table,
            rows,
            col_alignments=(ALIGN_C, ALIGN_L, ALIGN_L, ALIGN_L, ALIGN_L),
            row_colors=colors_list,
            key_col=0,
        )

    def _send_findings_to_ai(self) -> None:
        if self._latest_deep is None:
            self.run_diagnostics_now()
        if self._latest_deep is None or not callable(self._ask_ai_callback):
            return
        issues = [
            f"[{f.severity}] {f.category} ({f.component}): {f.observation} -> {f.recommendation}"
            for f in getattr(self._latest_deep, "findings", ())
            if f.severity != "HEALTHY"
        ]
        if issues:
            prompt = (
                "Analyze these diagnostic warnings and improvement findings on my Linux system and give me concrete step-by-step fixes:\n"
                + "\n".join(issues[:6])
            )
        else:
            prompt = (
                "My system scored 100/100 in DEV UTILITIES deep diagnostics. Review my live CPU, GPU, fan, thermal, and storage metrics and suggest any proactive tuning."
            )
        self._ask_ai_callback(prompt)

    def _render_diagnostic_report(self, report: SystemDiagnosticReport) -> None:
        ov = (report.overall_status or "INFO").upper()
        if ov in ("WARNING", "CRIT", "CRITICAL"):
            self._diag_tone = "crit"
        elif ov in ("ATTENTION", "WARN"):
            self._diag_tone = "warn"
        elif ov == "HEALTHY":
            self._diag_tone = "ok"
        else:
            self._diag_tone = "info"
        set_text(self.diag_badge, ov)
        set_css(self.diag_badge, _badge_css(self.colors, self._diag_tone))
        set_text(self.diag_summary_lbl, report.summary)

        rows = []
        colors_list: list[Optional[str]] = []
        for chk in report.checks:
            details_txt = getattr(chk, "details", getattr(chk, "detail", ""))
            rows.append(
                (
                    (chk.status, chk.subsystem),
                    chk.subsystem,
                    chk.headline,
                    details_txt,
                )
            )
            if chk.status == "CRIT":
                colors_list.append(self.colors["warn"])
            elif chk.status == "WARN":
                colors_list.append(self.colors["amber"])
            elif chk.status == "OK":
                colors_list.append(self.colors["accent"])
            else:
                colors_list.append(None)

        sync_table(
            self.diag_table,
            rows,
            col_alignments=(ALIGN_C, ALIGN_L, ALIGN_L, ALIGN_L),
            row_colors=colors_list,
            key_col=0,
        )

    def export_diagnostics_report(self) -> None:
        if self._latest_report is None:
            self.run_diagnostics_now()
        if self._latest_report is None:
            return
        tc = _get_telemetry_core()
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        default_name = str(Path.home() / f"dev-utilities-diagnostics-{ts}.txt")
        target, _ = QFileDialog.getSaveFileName(
            self,
            "Export System Health Diagnostic Report",
            default_name,
            "Text Files (*.txt);;All Files (*)",
        )
        if not target:
            return
        if not target.endswith(".txt"):
            target += ".txt"
        fmt_fn = getattr(tc, "format_diagnostic_report_text", None)
        if callable(fmt_fn):
            sig = inspect.signature(fmt_fn)
            if "deep_analysis" in sig.parameters:
                text = fmt_fn(self._latest_report, self._latest_snapshot, deep_analysis=self._latest_deep)
            elif len(sig.parameters) >= 2:
                text = fmt_fn(self._latest_report, self._latest_snapshot)
            else:
                text = fmt_fn(self._latest_report)
        else:
            lines = [
                f"DEV UTILITIES — System Diagnostic Report ({self._latest_report.overall_status})",
                self._latest_report.summary,
                "",
            ]
            for c in self._latest_report.checks:
                det = getattr(c, "details", getattr(c, "detail", ""))
                lines.append(f"[{c.status}] {c.subsystem}: {c.headline} — {det}")
            text = "\n".join(lines) + "\n"
        try:
            Path(target).write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
            set_text(self.alert_status_lbl, f"Exported diagnostic report to {target}")
        except OSError as exc:
            QMessageBox.warning(self, "Export Failed", f"Could not write report:\n{exc}")

    def _refresh_alerts_table(self) -> None:
        eng = self._get_engine()
        active = eng.active_alerts()
        active_keys = {(a.alert_key, round(a.timestamp, 2)) for a in active}
        hist = eng.history()

        combined: list[tuple[AlertRecord, bool]] = [(a, True) for a in active]
        for h in hist:
            if (h.alert_key, round(h.timestamp, 2)) not in active_keys:
                combined.append((h, False))

        rows = []
        row_colors: list[Optional[str]] = []
        for idx, (rec, is_active) in enumerate(combined[:150]):
            if is_active:
                state_s = "Active (Ack)" if rec.acknowledged else "ACTIVE"
            else:
                state_s = "History"
            uid = f"{rec.alert_key}:{rec.timestamp:.2f}:{idx}"
            rows.append(
                (
                    (format_timestamp(rec.timestamp), uid),
                    rec.severity,
                    rec.category,
                    f"{rec.title} — {rec.message}",
                    rec.metric_value,
                    rec.threshold_value,
                    state_s,
                )
            )
            if rec.severity == "CRIT":
                row_colors.append(self.colors["warn"] if is_active else None)
            elif rec.severity == "WARN":
                row_colors.append(self.colors["amber"] if is_active else None)
            else:
                row_colors.append(None)

        sync_table(
            self.alerts_table,
            rows,
            col_alignments=(ALIGN_L, ALIGN_C, ALIGN_L, ALIGN_L, ALIGN_R, ALIGN_R, ALIGN_C),
            row_colors=row_colors,
            key_col=0,
        )

    def update_data(
        self,
        snapshot: Optional[SystemSnapshot] = None,
        alert_engine: Optional[object] = None,
        *,
        processes: Optional[Sequence[ProcessInfo]] = None,
        power_profile: Optional[str] = None,
        **_kwargs,
    ) -> None:
        if alert_engine is not None and alert_engine is not self._alert_engine:
            self._alert_engine = alert_engine
            self._ensure_engine_loaded()
        if processes is not None:
            self._latest_processes = list(processes)
        if power_profile is not None:
            self._latest_power_profile = power_profile
        if snapshot is not None:
            first = self._latest_snapshot is None
            self._latest_snapshot = snapshot
            if first or self._latest_report is None:
                self.run_diagnostics_now()
        self._refresh_alerts_table()


# ==============================================================================
# TAB 7: Local AI (Non-Blocking QThread Ollama Assistant & Model Library)
# ==============================================================================


class _AiCallableWorker(QThread):
    """Generic non-blocking QThread executing blocking Ollama operations off the UI thread."""

    finished_payload = pyqtSignal(str, object)
    progress_payload = pyqtSignal(object)

    def __init__(
        self,
        kind: str,
        fn: Callable[[Callable[[object], None]], object],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.kind = kind
        self._fn = fn

    def run(self) -> None:
        try:
            res = self._fn(lambda prog: self.progress_payload.emit(prog))
        except Exception as exc:
            res = exc
        self.finished_payload.emit(self.kind, res)


class LocalAiTab(QWidget):
    """Grounded local Ollama telemetry assistant and model library manager."""

    QUICK_PROMPTS: tuple[tuple[str, str], ...] = (
        (
            "System Health Summary",
            "Summarize overall system health, CPU, RAM, NVIDIA GPU load, and any active alerts from live telemetry.",
        ),
        (
            "Thermals & Cooling",
            "Analyze current CPU, GPU, and NVMe temperatures, fan RPMs, and check whether thermal throttling is occurring.",
        ),
        (
            "Top Resource Consumers",
            "Identify the top active processes consuming CPU, memory RSS, and network sockets right now.",
        ),
        (
            "Storage & SMART",
            "Review mounted filesystem capacity, live disk throughput, and physical drive SMART/NVMe wear metrics.",
        ),
    )

    def __init__(self, ai_manager: Optional[object] = None, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.colors: dict[str, str] = DARK
        self._manager = ai_manager
        self._assistant: Optional[object] = None
        self._latest_snapshot: Optional[SystemSnapshot] = None
        self._latest_processes: tuple[ProcessInfo, ...] = ()
        self._latest_alerts: tuple[AlertRecord, ...] = ()
        self._latest_power_summary: Optional[str] = None

        self._chat_worker: Optional[_AiCallableWorker] = None
        self._engine_worker: Optional[_AiCallableWorker] = None
        self._download_worker: Optional[_AiCallableWorker] = None
        self._hub_worker: Optional[_AiCallableWorker] = None
        self._download_cancel = threading.Event()
        self._initial_probed = False
        self._hw_assessed_with_snap = False
        self._llm_badge_tone = "info"
        self._best_local_rec: Optional[str] = None
        self._caught_gguf_path: Optional[Path] = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        body = QWidget()
        page_lay = QVBoxLayout(body)
        page_lay.setContentsMargins(2, 2, 4, 2)
        page_lay.setSpacing(11)

        split = QHBoxLayout()
        split.setContentsMargins(0, 0, 0, 0)
        split.setSpacing(11)

        # LEFT CARD: Grounded Telemetry Assistant
        chat_card, chat_lay = _make_card()
        chat_hdr = QHBoxLayout()
        chat_hdr.addWidget(_make_label("Grounded Telemetry Assistant", "cardTitle"))
        chat_hdr.addStretch(1)
        self.llm_pill = _make_label("http://127.0.0.1:11434 · detecting…", "badge")
        chat_hdr.addWidget(self.llm_pill)
        chat_lay.addLayout(chat_hdr)

        chat_lay.addWidget(
            _make_label(
                "100% local loopback inference grounded strictly in live hardware measurements. Zero cloud uploads.",
                "small",
                wrap=True,
            )
        )

        qp_grid = QGridLayout()
        qp_grid.setHorizontalSpacing(8)
        qp_grid.setVerticalSpacing(6)
        self.quick_buttons: list[QPushButton] = []
        for idx, (title, prompt_text) in enumerate(self.QUICK_PROMPTS):
            r, c = divmod(idx, 2)
            btn = _make_btn(title, lambda p=prompt_text: self._ask_prompt(p), "outlined", prompt_text)
            qp_grid.addWidget(btn, r, c)
            self.quick_buttons.append(btn)
        chat_lay.addLayout(qp_grid)

        self.transcript = QPlainTextEdit()
        self.transcript.setReadOnly(True)
        self.transcript.setMinimumHeight(260)
        self.transcript.setPlainText(
            "DEV UTILITIES Local AI ready.\n"
            "Select a quick prompt above or ask any question about your live hardware, thermals, storage, network, or processes."
        )
        chat_lay.addWidget(self.transcript, 1)

        ask_row = QHBoxLayout()
        ask_row.setSpacing(8)
        self.question_edit = QLineEdit()
        self.question_edit.setPlaceholderText("Ask about live temperatures, processes, GPU VRAM, SMART drives…")
        self.question_edit.returnPressed.connect(self._on_ask_clicked)
        ask_row.addWidget(self.question_edit, 1)
        self.btn_ask = _make_btn("Ask Local AI", self._on_ask_clicked, "primary")
        self.btn_clear_chat = _make_btn("Clear Chat", self._clear_chat)
        ask_row.addWidget(self.btn_ask)
        ask_row.addWidget(self.btn_clear_chat)
        chat_lay.addLayout(ask_row)

        split.addWidget(chat_card, 5)

        # RIGHT CARD: Local Ollama / DEV-BRAIN SSH Engine & Model Library
        eng_card, eng_lay = _make_card()
        eng_hdr = QHBoxLayout()
        eng_hdr.addWidget(_make_label("Ollama Engine & Model Library", "cardTitle"))
        eng_hdr.addStretch(1)
        self.engine_op_lbl = _make_label("", "small")
        eng_hdr.addWidget(self.engine_op_lbl)
        eng_lay.addLayout(eng_hdr)

        self.host_row_widget = QWidget()
        host_row = QHBoxLayout(self.host_row_widget)
        host_row.setContentsMargins(0, 0, 0, 0)
        host_row.setSpacing(8)
        host_row.addWidget(_make_label("AI Host", "muted"))
        self.backend_combo = QComboBox()
        self.backend_combo.addItem("Auto (Local GPU · DEV-BRAIN SSH on NAS)", "auto")
        self.backend_combo.addItem("This Machine (127.0.0.1:11434)", "local")
        self.backend_combo.addItem("DEV-BRAIN via SSH (RTX 5080)", "dev-brain")
        self.backend_combo.currentIndexChanged.connect(self._on_backend_changed)
        host_row.addWidget(self.backend_combo, 1)
        try:
            has_fleet = bool(_get_ai_engine().has_fleet_brain_ssh())
        except Exception:
            has_fleet = False
        self.host_row_widget.setVisible(has_fleet)
        eng_lay.addWidget(self.host_row_widget)

        eng_grid, self.eng_fields = _make_kv_grid(
            ("State", "Version", "Endpoint", "Hardware Advisor"),
            cols=1,
        )
        self.eng_fields["Hardware Advisor"].setWordWrap(True)
        eng_lay.addLayout(eng_grid)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(6)
        self.btn_install_ollama = _make_btn("Install Ollama", self._on_install_ollama_clicked, "primary")
        self.btn_install_ollama.setVisible(False)
        self.btn_recheck = _make_btn("Recheck", lambda: self.refresh_engine_status(force=True), "outlined")
        self.btn_start = _make_btn("Start", lambda: self._run_engine_action("start"))
        self.btn_stop = _make_btn("Stop", self._confirm_stop_service)
        self.btn_restart = _make_btn("Restart", lambda: self._run_engine_action("restart"))
        self.btn_diag_repair = _make_btn("Diagnostics & Repair", self._on_diagnostics_repair)
        for b in (self.btn_install_ollama, self.btn_recheck, self.btn_start, self.btn_stop, self.btn_restart, self.btn_diag_repair):
            ctrl_row.addWidget(b)
        eng_lay.addLayout(ctrl_row)

        eng_lay.addWidget(_make_label("Installed Local Models", "muted"))
        self.models_table = _make_table(
            ("Model Tag", "Size", "Params", "Quant", "Status"),
            col_widths={1: 86, 2: 76, 3: 82, 4: 118},
            stretch_cols=(0,),
            min_height=155,
        )
        eng_lay.addWidget(self.models_table, 1)

        mdl_btn_row = QHBoxLayout()
        mdl_btn_row.setSpacing(8)
        self.btn_set_default = _make_btn("Use as Default", self._on_set_default_model, "outlined")
        self.btn_test_model = _make_btn("Test Model", self._on_test_selected_model)
        self.btn_remove_model = _make_btn("Remove Model", self._on_remove_selected_model)
        mdl_btn_row.addWidget(self.btn_set_default)
        mdl_btn_row.addWidget(self.btn_test_model)
        mdl_btn_row.addWidget(self.btn_remove_model)
        mdl_btn_row.addStretch(1)
        eng_lay.addLayout(mdl_btn_row)

        # Model Download bar
        eng_lay.addWidget(_make_label("Download Official Ollama Model", "muted"))
        self.catalog_combo = QComboBox()
        self._populate_catalog_combo()
        self.catalog_combo.currentIndexChanged.connect(self._sync_catalog_to_input)
        eng_lay.addWidget(self.catalog_combo)

        dl_row = QHBoxLayout()
        dl_row.setSpacing(8)
        self.dl_tag_edit = QLineEdit()
        self.dl_tag_edit.setPlaceholderText("Model tag (e.g. qwen2.5:1.5b)")
        dl_row.addWidget(self.dl_tag_edit, 1)
        self.btn_download = _make_btn("Download Model", self._on_download_clicked, "outlined")
        dl_row.addWidget(self.btn_download)
        eng_lay.addLayout(dl_row)
        self._sync_catalog_to_input()

        prog_row = QHBoxLayout()
        prog_row.setSpacing(8)
        self.dl_progress = QProgressBar()
        self.dl_progress.setRange(0, 100)
        self.dl_progress.setValue(0)
        self.dl_progress.setFixedHeight(10)
        prog_row.addWidget(self.dl_progress, 1)
        self.btn_cancel_dl = _make_btn("Cancel", self._cancel_download)
        self.btn_cancel_dl.setEnabled(False)
        prog_row.addWidget(self.btn_cancel_dl)
        eng_lay.addLayout(prog_row)

        self.dl_status_lbl = _make_label("Idle — select a recommended model above to download locally.", "small", wrap=True)
        eng_lay.addWidget(self.dl_status_lbl)

        split.addWidget(eng_card, 5)
        page_lay.addLayout(split)

        # BOTTOM CARD: Smart System-Scan LLM Matchmaker & Hugging Face GGUF Hub
        hub_card, hub_lay = _make_card()
        hub_hdr = QHBoxLayout()
        hub_hdr.addWidget(_make_label("Smart System-Scan LLM Finder & Hugging Face GGUF Hub", "cardTitle"))
        hub_hdr.addStretch(1)
        self.hub_status_lbl = _make_label("Describe your job below to scan hardware & match the best LLM", "small")
        hub_hdr.addWidget(self.hub_status_lbl)
        hub_lay.addLayout(hub_hdr)

        task_row = QHBoxLayout()
        task_row.setSpacing(8)
        self.task_preset_combo = QComboBox()
        try:
            presets = getattr(_get_ai_engine(), "TASK_PRESETS", ())
        except Exception:
            presets = ()
        for t_key, t_title, t_desc in presets:
            self.task_preset_combo.addItem(t_title, (t_key, t_desc))
        self.task_preset_combo.currentIndexChanged.connect(self._on_task_preset_selected)
        task_row.addWidget(self.task_preset_combo)

        self.task_desc_edit = QLineEdit()
        self.task_desc_edit.setPlaceholderText(
            "Describe what you need (e.g. 'Diagnose hardware & GPU thermals' or 'Write Linux Python scripts')…"
        )
        self.task_desc_edit.returnPressed.connect(self._on_scan_recommend_clicked)
        task_row.addWidget(self.task_desc_edit, 1)

        self.btn_scan_task = _make_btn(
            "Scan System & Recommend LLM",
            self._on_scan_recommend_clicked,
            "primary",
            "Scan CPU, RAM, GPU VRAM, and installed models to find the best LLM for your task",
        )
        task_row.addWidget(self.btn_scan_task)
        hub_lay.addLayout(task_row)
        self._on_task_preset_selected()

        rec_act_row = QHBoxLayout()
        rec_act_row.setSpacing(8)
        self.task_rec_banner = _make_label(
            "Click 'Scan System & Recommend LLM' — checks already-installed local models first before suggesting downloads.",
            "data",
            wrap=True,
        )
        rec_act_row.addWidget(self.task_rec_banner, 1)
        self.btn_use_local_rec = _make_btn(
            "✓ Use Local Match",
            self._on_use_local_rec_clicked,
            "outlined",
            "Switch immediately to the best already-installed local model for this task",
        )
        self.btn_use_local_rec.setEnabled(False)
        rec_act_row.addWidget(self.btn_use_local_rec)
        self.btn_apply_rec = _make_btn(
            "Download / Activate Selected",
            self._on_apply_selected_rec,
            "outlined",
            "Activate if already installed, or download and activate the selected recommended model",
        )
        rec_act_row.addWidget(self.btn_apply_rec)
        hub_lay.addLayout(rec_act_row)

        self.task_rec_table = _make_table(
            ("Recommended Model Tag", "Source", "Est. Size", "Your Hardware Fit", "Why Matched to Your Job"),
            col_widths={1: 130, 2: 84, 3: 185},
            stretch_cols=(0, 4),
            min_height=135,
        )
        self.task_rec_table.cellDoubleClicked.connect(lambda _r, _c: self._on_apply_selected_rec())
        hub_lay.addWidget(self.task_rec_table)

        # Hugging Face GGUF Direct Search + Browser .gguf Catcher
        hf_hdr = QHBoxLayout()
        hf_hdr.setSpacing(8)
        hf_hdr.addWidget(_make_label("Hugging Face GGUF Direct Search & Auto-Importer", "muted"))
        hf_hdr.addStretch(1)
        self.btn_catch_gguf = _make_btn(
            "",
            self._on_catch_downloaded_gguf,
            "outlined",
            "Detected a .gguf model in your Downloads folder — click to install it into local Ollama",
        )
        self.btn_catch_gguf.setVisible(False)
        hf_hdr.addWidget(self.btn_catch_gguf)
        hub_lay.addLayout(hf_hdr)

        hf_bar = QHBoxLayout()
        hf_bar.setSpacing(8)
        self.hf_query_edit = QLineEdit()
        self.hf_query_edit.setPlaceholderText(
            "Search Hugging Face GGUF models (e.g. qwen2.5-coder, gemma-3, llama-3.2, deepseek-r1, mistral)…"
        )
        self.hf_query_edit.returnPressed.connect(self._on_hf_search_clicked)
        hf_bar.addWidget(self.hf_query_edit, 1)
        self.btn_hf_search = _make_btn("Search Hugging Face", self._on_hf_search_clicked, "outlined")
        self.btn_hf_install = _make_btn("Install Selected HF Model", self._on_hf_install_clicked, "primary")
        self.btn_hf_browser = _make_btn(
            "Browse HuggingFace.co ↗",
            self._on_open_hf_browser,
            "",
            "Open Hugging Face GGUF catalog in your browser — downloaded .gguf files in ~/Downloads are auto-caught!",
        )
        self.btn_import_gguf = _make_btn(
            "Import .gguf File…",
            self._on_pick_gguf_file,
            "",
            "Import any local .gguf model file directly into Ollama",
        )
        for b in (self.btn_hf_search, self.btn_hf_install, self.btn_hf_browser, self.btn_import_gguf):
            hf_bar.addWidget(b)
        hub_lay.addLayout(hf_bar)

        self.hf_table = _make_table(
            ("Hugging Face GGUF Repository", "Est. Q4 Size", "System Fit", "Downloads", "Direct Ollama Pull Tag"),
            col_widths={1: 96, 2: 185, 3: 105},
            stretch_cols=(0, 4),
            min_height=135,
        )
        self.hf_table.cellDoubleClicked.connect(lambda _r, _c: self._on_hf_install_clicked())
        hub_lay.addWidget(self.hf_table)

        page_lay.addWidget(hub_card)
        outer.addWidget(_wrap_scroll(body))

        # Watch ~/Downloads automatically to catch any .gguf model downloaded via browser
        self._dl_watcher = QFileSystemWatcher(self)
        dl_dir = Path.home() / "Downloads"
        if dl_dir.is_dir():
            try:
                self._dl_watcher.addPath(str(dl_dir))
                self._dl_watcher.directoryChanged.connect(self._refresh_caught_gguf)
            except Exception:
                pass
        self._refresh_caught_gguf()

        self.apply_theme(DARK)

    def _get_manager(self):
        if self._manager is None:
            ae = _get_ai_engine()
            self._manager = ae.AiEngineManager()
        return self._manager

    def _get_assistant(self):
        if self._assistant is None:
            ae = _get_ai_engine()
            self._assistant = ae.LocalAiAssistant(self._get_manager())
        return self._assistant

    def _populate_catalog_combo(self) -> None:
        self.catalog_combo.clear()
        try:
            ae = _get_ai_engine()
            catalog = getattr(ae, "RECOMMENDED_MODEL_CATALOG", ())
        except Exception:
            catalog = ()
        for m in catalog:
            label = f"{m.name}  —  {m.display_name} · ~{m.download_size_gb:.1f} GB [{m.tier}]"
            self.catalog_combo.addItem(label, m.name)

    def _sync_catalog_to_input(self) -> None:
        tag = self.catalog_combo.currentData()
        if isinstance(tag, str) and tag:
            set_text(self.dl_tag_edit, tag)

    def _on_backend_changed(self, _idx: int) -> None:
        chosen = self.backend_combo.currentData()
        if not isinstance(chosen, str):
            return
        mgr = self._get_manager()
        if hasattr(mgr, "set_ai_backend"):
            res = mgr.set_ai_backend(chosen)
            set_text(self.engine_op_lbl, res.message)
        self.refresh_engine_status(force=True)

    def apply_theme(self, colors: dict[str, str]) -> None:
        self.colors = colors
        set_css(self, _supplemental_tab_css(colors))
        set_css(self.llm_pill, _badge_css(colors, self._llm_badge_tone))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._refresh_caught_gguf()
        if not self._initial_probed:
            self._initial_probed = True
            self.refresh_engine_status(force=False)
            self._on_scan_recommend_clicked()

    def _clear_chat(self) -> None:
        self.transcript.setPlainText("Transcript cleared. Ask a question about live system telemetry.")

    def _append_chat(self, speaker: str, body: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.transcript.appendPlainText(f"\n[{stamp}] {speaker}:\n{body.strip()}\n")
        sb = self.transcript.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())

    def _on_ask_clicked(self) -> None:
        q = self.question_edit.text().strip()
        if not q:
            return
        self.question_edit.clear()
        self._ask_prompt(q)

    def _ask_prompt(self, question: str) -> None:
        if self._chat_worker is not None and self._chat_worker.isRunning():
            return
        self._append_chat("You", question)
        self.btn_ask.setEnabled(False)
        for b in self.quick_buttons:
            b.setEnabled(False)
        set_text(self.btn_ask, "Thinking…")

        snap = self._latest_snapshot
        procs = self._latest_processes
        alerts = self._latest_alerts
        pwr = self._latest_power_summary

        def job(_emit) -> object:
            assistant = self._get_assistant()
            ask_fn = assistant.ask
            sig = inspect.signature(ask_fn)
            kwargs: dict[str, object] = {
                "snapshot": snap,
                "processes": procs,
                "alerts": alerts,
            }
            if "power_summary" in sig.parameters:
                kwargs["power_summary"] = pwr
            return ask_fn(question, **kwargs)

        self._chat_worker = _AiCallableWorker("chat", job, self)
        self._chat_worker.finished_payload.connect(self._on_chat_finished)
        self._chat_worker.start()

    def _on_chat_finished(self, _kind: str, res: object) -> None:
        self.btn_ask.setEnabled(True)
        for b in self.quick_buttons:
            b.setEnabled(True)
        set_text(self.btn_ask, "Ask Local AI")

        if isinstance(res, Exception):
            self._append_chat("DEV UTILITIES AI", f"Error: {res}")
            return
        ok = bool(getattr(res, "success", False))
        msg = str(getattr(res, "message", ""))
        details = getattr(res, "details", None)
        hint = getattr(res, "recovery_hint", None)
        if ok:
            mgr = self._get_manager()
            mdl = mgr.preferences.default_model or "local-llm"
            is_remote = (
                hasattr(mgr, "effective_backend")
                and mgr.effective_backend() == "dev-brain"
            )
            speaker = f"DEV-BRAIN AI ({mdl})" if is_remote else f"Local AI ({mdl})"
            self._append_chat(speaker, msg)
        else:
            parts = [msg]
            if details:
                parts.append(f"Details: {details}")
            if hint:
                parts.append(f"Hint: {hint}")
            self._append_chat("Local AI Notice", "\n".join(parts))

    def refresh_engine_status(self, *, force: bool = False) -> None:
        if self._engine_worker is not None and self._engine_worker.isRunning():
            return
        set_text(self.engine_op_lbl, "Checking local Ollama…")
        snap = self._latest_snapshot

        def job(_emit) -> object:
            mgr = self._get_manager()
            status = mgr.detect_status(force=force)
            hw_fn = mgr.assess_hardware
            sig = inspect.signature(hw_fn)
            if "status" in sig.parameters:
                hw = hw_fn(snapshot=snap, status=status)
            else:
                hw = hw_fn(snapshot=snap)
            return (status, hw, mgr.preferences.default_model, mgr.preferences.api_url)

        self._engine_worker = _AiCallableWorker("status", job, self)
        self._engine_worker.finished_payload.connect(self._on_engine_op_finished)
        self._engine_worker.start()

    def _set_engine_controls_enabled(self, enabled: bool) -> None:
        for b in (
            self.btn_recheck,
            self.btn_start,
            self.btn_stop,
            self.btn_restart,
            self.btn_diag_repair,
            self.btn_set_default,
            self.btn_test_model,
            self.btn_remove_model,
        ):
            b.setEnabled(enabled)

    def _confirm_stop_service(self) -> None:
        ans = QMessageBox.question(
            self,
            "Stop Local Ollama Service",
            "Stop the local Ollama engine service on this machine?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self._run_engine_action("stop")

    def _run_engine_action(self, action: str, arg: Optional[str] = None) -> None:
        if self._engine_worker is not None and self._engine_worker.isRunning():
            return
        self._set_engine_controls_enabled(False)
        set_text(self.engine_op_lbl, f"Running {action}…")
        snap = self._latest_snapshot

        def job(_emit) -> object:
            mgr = self._get_manager()
            if action == "start":
                op = mgr.start_service()
            elif action == "stop":
                op = mgr.stop_service(approved_if_in_use=True)
            elif action == "restart":
                op = mgr.restart_service(approved_if_in_use=True)
            elif action == "test_model":
                op = mgr.test_model(arg)
            elif action == "remove_model" and arg:
                op = mgr.remove_model(arg, user_approved=True)
            elif action == "diag_repair":
                diag = mgr.run_diagnostics()
                rep = mgr.repair_common_issues()
                op = (diag, rep)
            else:
                op = None
            status = mgr.detect_status(force=True)
            hw_fn = mgr.assess_hardware
            sig = inspect.signature(hw_fn)
            hw = hw_fn(snapshot=snap, status=status) if "status" in sig.parameters else hw_fn(snapshot=snap)
            return (op, status, hw, mgr.preferences.default_model, mgr.preferences.api_url)

        self._engine_worker = _AiCallableWorker(f"act:{action}", job, self)
        self._engine_worker.finished_payload.connect(self._on_engine_op_finished)
        self._engine_worker.start()

    def _on_engine_op_finished(self, kind: str, payload: object) -> None:
        self._set_engine_controls_enabled(True)
        if isinstance(payload, Exception):
            set_text(self.engine_op_lbl, f"Error: {payload}")
            return

        if kind == "status":
            status, hw, default_model, api_url = payload  # type: ignore[misc]
            set_text(self.engine_op_lbl, "Ready" if status.state == "ready" else status.state.upper())
        else:
            op, status, hw, default_model, api_url = payload  # type: ignore[misc]
            if kind == "act:diag_repair" and isinstance(op, tuple):
                diag, rep = op
                checks_txt = "\n".join(
                    f"• [{'PASS' if ok else 'WARN'}] {name}: {detail}"
                    for name, ok, detail in getattr(diag, "checks", ())
                )
                sug_txt = "\n".join(f"  - {s}" for s in getattr(diag, "suggestions", ()))
                msg = f"{getattr(diag, 'summary', '')}\n\n{checks_txt}\n\nRepair result: {getattr(rep, 'message', '')}"
                if sug_txt:
                    msg += f"\n\nSuggestions:\n{sug_txt}"
                set_text(self.engine_op_lbl, getattr(rep, "message", "Diagnostics complete"))
                QMessageBox.information(self, "Ollama Diagnostics & Repair", msg)
            elif op is not None:
                msg = str(getattr(op, "message", "Done"))
                set_text(self.engine_op_lbl, msg)
                if getattr(op, "success", True) is False:
                    hint = getattr(op, "recovery_hint", None)
                    full = f"{msg}\n\nHint: {hint}" if hint else msg
                    QMessageBox.warning(self, "Local Ollama Operation", full)

        self._render_engine_state(status, hw, default_model, api_url)

    def _render_engine_state(self, status, hw, default_model: Optional[str], api_url: str) -> None:
        is_remote = str(getattr(status, "api_url", "") or api_url).startswith("ssh://")
        eff_url = str(getattr(status, "api_url", "") or api_url)
        mgr = self._get_manager()
        pref_backend = getattr(mgr.preferences, "ai_backend", "auto")
        self.backend_combo.blockSignals(True)
        b_idx = self.backend_combo.findData(pref_backend)
        if b_idx >= 0:
            self.backend_combo.setCurrentIndex(b_idx)
        self.backend_combo.blockSignals(False)

        self.btn_install_ollama.setVisible(not bool(getattr(status, "installed", False)) and not is_remote)
        for local_only_btn in (self.btn_start, self.btn_stop, self.btn_restart, self.btn_remove_model, self.btn_download):
            local_only_btn.setEnabled(not is_remote)
            if is_remote:
                local_only_btn.setToolTip("Managed directly on DEV-BRAIN. Switch AI Host to 'This Machine' for local service actions.")
            else:
                local_only_btn.setToolTip("")

        st_upper = (status.state or "unknown").upper()
        svc_extra = f"  ({status.service_state})" if getattr(status, "service_state", None) else ""
        set_text(self.eng_fields["State"], f"{st_upper}{svc_extra}")
        set_text(self.eng_fields["Version"], status.version or ("Not installed" if not status.installed else "—"))
        set_text(self.eng_fields["Endpoint"], eff_url)

        if is_remote:
            hw_line = getattr(hw, "summary", "Remote AI on DEV-BRAIN via SSH")
        else:
            vram_s = f"{hw.gpu_vram_gb:.1f} GiB VRAM" if getattr(hw, "gpu_vram_gb", None) else "CPU mode"
            hw_line = (
                f"Tier: {hw.recommended_tier.upper()}  ·  {vram_s}  ·  "
                f"RAM {hw.ram_available_gb:.1f}/{hw.ram_total_gb:.1f} GiB  ·  Disk {hw.disk_free_gb:.1f} GiB free"
            )
        set_text(self.eng_fields["Hardware Advisor"], hw_line)

        active_mdl = default_model
        if not active_mdl and status.installed_models:
            active_mdl = status.installed_models[0].name
            try:
                mgr.set_default_model(active_mdl)
            except Exception:
                pass

        pill_host = "DEV-BRAIN (SSH)" if is_remote else eff_url
        if status.state == "ready" and active_mdl:
            self._llm_badge_tone = "ok"
            set_text(self.llm_pill, f"{pill_host}  ·  {active_mdl}")
        elif status.state == "ready":
            self._llm_badge_tone = "warn"
            set_text(self.llm_pill, f"{pill_host}  ·  No model installed")
        else:
            self._llm_badge_tone = "muted"
            set_text(self.llm_pill, f"{pill_host}  ·  {st_upper}")
        set_css(self.llm_pill, _badge_css(self.colors, self._llm_badge_tone))

        running_set = set(getattr(status, "running_models", ()) or ())
        rows = []
        row_colors: list[Optional[str]] = []
        for m in status.installed_models:
            flags = []
            if m.name == active_mdl:
                flags.append("Default")
            if m.name in running_set:
                flags.append("Loaded")
            st_txt = " · ".join(flags) if flags else "Installed"
            rows.append(
                (
                    m.name,
                    format_bytes_gb(m.size_bytes) if m.size_bytes else "—",
                    m.parameter_size or "—",
                    m.quantization or "—",
                    st_txt,
                )
            )
            row_colors.append(self.colors["accent"] if m.name == active_mdl else None)

        sync_table(
            self.models_table,
            rows,
            col_alignments=(ALIGN_L, ALIGN_R, ALIGN_C, ALIGN_C, ALIGN_C),
            row_colors=row_colors,
            key_col=0,
        )

    def _selected_installed_model(self) -> Optional[str]:
        sel_model = self.models_table.selectionModel()
        sel_rows = sel_model.selectedRows() if sel_model is not None else []
        if not sel_rows:
            return None
        item = self.models_table.item(sel_rows[0].row(), 0)
        return item.text().strip() if item is not None and item.text().strip() else None

    def _on_set_default_model(self) -> None:
        mdl = self._selected_installed_model()
        if not mdl:
            set_text(self.engine_op_lbl, "Select an installed model row first.")
            return
        res = self._get_manager().set_default_model(mdl)
        set_text(self.engine_op_lbl, res.message)
        self.refresh_engine_status(force=False)

    def _on_test_selected_model(self) -> None:
        mdl = self._selected_installed_model() or self._get_manager().preferences.default_model
        if not mdl:
            set_text(self.engine_op_lbl, "Select an installed model to test.")
            return
        self._run_engine_action("test_model", mdl)

    def _on_remove_selected_model(self) -> None:
        mdl = self._selected_installed_model()
        if not mdl:
            set_text(self.engine_op_lbl, "Select an installed model to remove.")
            return
        ans = QMessageBox.question(
            self,
            "Confirm Model Removal",
            f"Delete local Ollama model '{mdl}' from disk?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self._run_engine_action("remove_model", mdl)

    def _on_diagnostics_repair(self) -> None:
        self._run_engine_action("diag_repair")

    def _on_install_ollama_clicked(self) -> None:
        if self._download_worker is not None and self._download_worker.isRunning():
            return
        mgr = self._get_manager()
        compat = mgr.check_install_compatibility()
        if not compat.supported:
            reasons = "\n".join(f"• {r}" for r in compat.reasons)
            QMessageBox.warning(self, "Ollama Compatibility Check", f"Cannot install Ollama automatically:\n\n{reasons}")
            return
        steps_txt = "\n".join(compat.install_plan_steps)
        ans = QMessageBox.question(
            self,
            "Install Official Local Ollama Engine",
            f"Install official Ollama Linux build ({compat.architecture}, {compat.disk_free_gb:.1f} GiB free)?\n\n{steps_txt}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Yes,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        self._download_cancel.clear()
        self.btn_install_ollama.setEnabled(False)
        self.btn_cancel_dl.setEnabled(True)
        self.dl_progress.setValue(0)
        set_text(self.dl_status_lbl, "Downloading official Ollama release archive…")

        def job(emit_prog: Callable[[object], None]) -> object:
            return mgr.install_ollama(
                user_approved=True,
                system_wide=True,
                progress_cb=emit_prog,
                cancel_event=self._download_cancel,
                compat=compat,
            )

        self._download_worker = _AiCallableWorker("install_ollama", job, self)
        self._download_worker.progress_payload.connect(self._on_download_progress)
        self._download_worker.finished_payload.connect(self._on_ollama_install_finished)
        self._download_worker.start()

    def _on_ollama_install_finished(self, _kind: str, res: object) -> None:
        self.btn_install_ollama.setEnabled(True)
        self.btn_cancel_dl.setEnabled(False)
        msg = str(getattr(res, "message", "Ollama installation finished."))
        set_text(self.dl_status_lbl, msg)
        if getattr(res, "success", False):
            self.dl_progress.setValue(100)
        elif not getattr(res, "cancelled", False):
            hint = getattr(res, "recovery_hint", None)
            QMessageBox.warning(self, "Ollama Installation", f"{msg}\n\n{hint}" if hint else msg)
        self.refresh_engine_status(force=True)

    def _on_task_preset_selected(self, _idx: int = 0) -> None:
        data = self.task_preset_combo.currentData()
        if isinstance(data, tuple) and len(data) == 2:
            set_text(self.task_desc_edit, str(data[1]))

    def _on_scan_recommend_clicked(self) -> None:
        desc = self.task_desc_edit.text().strip()
        if not desc:
            data = self.task_preset_combo.currentData()
            desc = str(data[1]) if isinstance(data, tuple) and len(data) == 2 else "diagnostics"
        snap = self._latest_snapshot
        set_text(self.hub_status_lbl, "Scanning CPU, RAM, GPU VRAM & installed models…")
        try:
            mgr = self._get_manager()
            report = mgr.recommend_for_task(desc, snapshot=snap)
            self._render_task_recommendations(report)
        except Exception as exc:
            set_text(self.hub_status_lbl, f"Scan error: {exc}")

    def _render_task_recommendations(self, report) -> None:
        set_text(self.hub_status_lbl, f"Matched for: {report.task_label}")
        self._best_local_rec = report.best_local_model
        if report.best_local_model:
            set_text(
                self.task_rec_banner,
                f"✓ Local Model Ready Now: {report.best_local_model}  —  {report.best_local_reason or ''}  ({report.hardware_summary})",
            )
            self.btn_use_local_rec.setEnabled(True)
        else:
            set_text(
                self.task_rec_banner,
                f"No local model installed yet for {report.task_label}. Select a hardware-matched suggestion below to download  ({report.hardware_summary})",
            )
            self.btn_use_local_rec.setEnabled(False)

        rows = []
        row_colors: list[Optional[str]] = []
        for s in report.suggestions:
            rows.append(
                (
                    s.tag,
                    s.source,
                    "0 GB (Local)" if s.already_installed else f"~{s.size_gb:.1f} GB",
                    s.fit_label,
                    s.reason,
                )
            )
            row_colors.append(self.colors["accent"] if s.already_installed else None)
        sync_table(
            self.task_rec_table,
            rows,
            col_alignments=(ALIGN_L, ALIGN_C, ALIGN_R, ALIGN_L, ALIGN_L),
            row_colors=row_colors,
            key_col=0,
        )
        if rows and self.task_rec_table.currentRow() < 0:
            self.task_rec_table.selectRow(0)

    def _on_use_local_rec_clicked(self) -> None:
        if not self._best_local_rec:
            return
        res = self._get_manager().set_default_model(self._best_local_rec)
        set_text(self.hub_status_lbl, f"Activated local model '{self._best_local_rec}'.")
        set_text(self.engine_op_lbl, res.message)
        self.refresh_engine_status(force=False)

    def _on_apply_selected_rec(self) -> None:
        sel = self.task_rec_table.selectionModel()
        sel_rows = sel.selectedRows() if sel is not None else []
        row_idx = sel_rows[0].row() if sel_rows else (0 if self.task_rec_table.rowCount() > 0 else -1)
        if row_idx < 0:
            set_text(self.hub_status_lbl, "Run a system scan first to get recommendations.")
            return
        tag_item = self.task_rec_table.item(row_idx, 0)
        src_item = self.task_rec_table.item(row_idx, 1)
        tag = tag_item.text().strip() if tag_item else ""
        src = src_item.text().strip() if src_item else ""
        if not tag:
            return
        if src == "Installed Locally":
            res = self._get_manager().set_default_model(tag)
            set_text(self.hub_status_lbl, f"Activated local model '{tag}'.")
            set_text(self.engine_op_lbl, res.message)
            self.refresh_engine_status(force=False)
            return
        set_text(self.dl_tag_edit, tag)
        self._start_model_download(tag, auto_activate=True)

    def _on_hf_search_clicked(self) -> None:
        if self._hub_worker is not None and self._hub_worker.isRunning():
            return
        q = self.hf_query_edit.text().strip()
        snap = self._latest_snapshot
        self.btn_hf_search.setEnabled(False)
        set_text(self.hub_status_lbl, f"Searching Hugging Face GGUF hub for '{q or 'trending'}'…")

        def job(_emit) -> object:
            return self._get_manager().search_huggingface(q, snapshot=snap, limit=12)

        self._hub_worker = _AiCallableWorker("hf_search", job, self)
        self._hub_worker.finished_payload.connect(self._on_hf_search_finished)
        self._hub_worker.start()

    def _on_hf_search_finished(self, _kind: str, payload: object) -> None:
        self.btn_hf_search.setEnabled(True)
        if isinstance(payload, Exception):
            set_text(self.hub_status_lbl, f"Hugging Face search unavailable: {payload}")
            return
        entries = list(payload) if isinstance(payload, (list, tuple)) else []
        set_text(self.hub_status_lbl, f"Found {len(entries)} Hugging Face GGUF model(s).")
        rows = []
        row_colors: list[Optional[str]] = []
        for e in entries:
            sz = f"~{e.estimated_gb:.1f} GB" if e.estimated_gb is not None else "Varies"
            rows.append(
                (
                    e.repo_id,
                    sz,
                    e.fit_label,
                    f"{e.downloads:,}",
                    e.ollama_tag,
                )
            )
            if "Fits 100%" in e.fit_label:
                row_colors.append(self.colors["accent"])
            elif "Exceeds" in e.fit_label or "Requires more" in e.fit_label:
                row_colors.append(self.colors["amber"])
            else:
                row_colors.append(None)
        sync_table(
            self.hf_table,
            rows,
            col_alignments=(ALIGN_L, ALIGN_R, ALIGN_L, ALIGN_R, ALIGN_L),
            row_colors=row_colors,
            key_col=0,
        )
        if rows and self.hf_table.currentRow() < 0:
            self.hf_table.selectRow(0)

    def _on_hf_install_clicked(self) -> None:
        sel = self.hf_table.selectionModel()
        sel_rows = sel.selectedRows() if sel is not None else []
        row_idx = sel_rows[0].row() if sel_rows else (0 if self.hf_table.rowCount() > 0 else -1)
        if row_idx < 0:
            set_text(self.hub_status_lbl, "Search and select a Hugging Face GGUF model row first.")
            return
        tag_item = self.hf_table.item(row_idx, 4)
        tag = tag_item.text().strip() if tag_item else ""
        if not tag:
            return
        set_text(self.dl_tag_edit, tag)
        self._start_model_download(tag, auto_activate=True)

    def _on_open_hf_browser(self) -> None:
        from urllib.parse import quote_plus
        q = self.hf_query_edit.text().strip()
        url = (
            f"https://huggingface.co/models?library=gguf&sort=trending&search={quote_plus(q)}"
            if q
            else "https://huggingface.co/models?library=gguf&sort=trending"
        )
        QDesktopServices.openUrl(QUrl(url))
        set_text(
            self.hub_status_lbl,
            "Opened HuggingFace.co — any .gguf file saved to ~/Downloads will be auto-detected here for 1-click install!",
        )

    def _refresh_caught_gguf(self, *_args) -> None:
        try:
            ae = _get_ai_engine()
            found = ae.scan_downloads_for_gguf()
        except Exception:
            found = ()
        if found:
            latest = found[0]
            self._caught_gguf_path = latest
            sz_gb = latest.stat().st_size / (1024.0 ** 3)
            set_text(
                self.btn_catch_gguf,
                f"Install Downloaded GGUF: {latest.name[:34]} ({sz_gb:.1f} GiB)",
            )
            self.btn_catch_gguf.setVisible(True)
        else:
            self._caught_gguf_path = None
            self.btn_catch_gguf.setVisible(False)

    def _on_catch_downloaded_gguf(self) -> None:
        if self._caught_gguf_path is not None and self._caught_gguf_path.is_file():
            self._import_gguf_path(self._caught_gguf_path)

    def _on_pick_gguf_file(self) -> None:
        start_dir = str(Path.home() / "Downloads")
        chosen, _flt = QFileDialog.getOpenFileName(
            self,
            "Import Hugging Face .gguf Model into Local Ollama",
            start_dir,
            "GGUF Models (*.gguf);;All Files (*)",
        )
        if chosen:
            self._import_gguf_path(Path(chosen))

    def _import_gguf_path(self, gguf_path: Path) -> None:
        if self._download_worker is not None and self._download_worker.isRunning():
            return
        ans = QMessageBox.question(
            self,
            "Import GGUF Model into Local AI",
            f"Import '{gguf_path.name}' into your local Ollama model library and set it ready for use?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Yes,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        self.btn_download.setEnabled(False)
        self.dl_progress.setValue(15)
        set_text(self.dl_status_lbl, f"Importing '{gguf_path.name}' into local Ollama…")

        def job(emit_prog: Callable[[object], None]) -> object:
            return self._get_manager().import_gguf_file(gguf_path, progress_cb=emit_prog)

        self._download_worker = _AiCallableWorker("import_gguf", job, self)
        self._download_worker.progress_payload.connect(self._on_download_progress)
        self._download_worker.finished_payload.connect(self._on_download_finished)
        self._download_worker.start()

    def _on_download_clicked(self) -> None:
        tag = self.dl_tag_edit.text().strip()
        if not tag:
            set_text(self.dl_status_lbl, "Enter or select an Ollama or hf.co/... model tag first.")
            return
        self._start_model_download(tag, auto_activate=False)

    def _start_model_download(self, tag: str, *, auto_activate: bool = False) -> None:
        if self._download_worker is not None and self._download_worker.isRunning():
            return
        self._auto_activate_tag = tag if auto_activate else None
        src_kind = "Hugging Face GGUF" if tag.lower().startswith("hf.co/") else "official Ollama"

        size_hint = ""
        try:
            ae = _get_ai_engine()
            cat = next((m for m in getattr(ae, "RECOMMENDED_MODEL_CATALOG", ()) if m.name == tag), None)
            if cat is not None:
                size_hint = f"\nEstimated download: ~{cat.download_size_gb:.1f} GB (requires {cat.min_disk_gb:.1f} GiB free disk)."
        except Exception:
            pass

        ans = QMessageBox.question(
            self,
            "Confirm Model Download",
            f"Download {src_kind} model '{tag}' to local storage?{size_hint}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Yes,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return

        self._download_cancel.clear()
        self.btn_download.setEnabled(False)
        self.btn_cancel_dl.setEnabled(True)
        self.dl_progress.setValue(0)
        set_text(self.dl_status_lbl, f"Starting pull for '{tag}'…")

        def job(emit_prog: Callable[[object], None]) -> object:
            mgr = self._get_manager()
            return mgr.download_model(
                tag,
                user_approved=True,
                progress_cb=emit_prog,
                cancel_event=self._download_cancel,
            )

        self._download_worker = _AiCallableWorker("download", job, self)
        self._download_worker.progress_payload.connect(self._on_download_progress)
        self._download_worker.finished_payload.connect(self._on_download_finished)
        self._download_worker.start()

    def _cancel_download(self) -> None:
        self._download_cancel.set()
        set_text(self.dl_status_lbl, "Cancelling model download…")

    def _on_download_progress(self, prog: object) -> None:
        pct = getattr(prog, "percent", None)
        if _numeric(pct):
            self.dl_progress.setValue(max(0, min(100, int(round(float(pct))))))  # type: ignore[arg-type]
        status_s = str(getattr(prog, "status", "Downloading…"))
        comp = getattr(prog, "completed_bytes", 0) or 0
        tot = getattr(prog, "total_bytes", 0) or 0
        if tot > 0:
            set_text(
                self.dl_status_lbl,
                f"{prog.target}: {status_s}  ({format_bytes_gb(comp)} / {format_bytes_gb(tot)})",  # type: ignore[attr-defined]
            )
        else:
            set_text(self.dl_status_lbl, f"{getattr(prog, 'target', 'Model')}: {status_s}")

    def _on_download_finished(self, _kind: str, res: object) -> None:
        self.btn_download.setEnabled(True)
        self.btn_cancel_dl.setEnabled(False)
        if isinstance(res, Exception):
            set_text(self.dl_status_lbl, f"Download error: {res}")
            return
        msg = str(getattr(res, "message", "Download finished."))
        set_text(self.dl_status_lbl, msg)
        if getattr(res, "success", False):
            self.dl_progress.setValue(100)
            tag = getattr(self, "_auto_activate_tag", None) or self.dl_tag_edit.text().strip()
            mgr = self._get_manager()
            if tag and (getattr(self, "_auto_activate_tag", None) or not mgr.preferences.default_model):
                mgr.set_default_model(tag)
            self._auto_activate_tag = None
        elif not getattr(res, "cancelled", False):
            hint = getattr(res, "recovery_hint", None)
            QMessageBox.warning(self, "Model Download", f"{msg}\n\n{hint}" if hint else msg)
        self.refresh_engine_status(force=True)

    def update_data(
        self,
        snapshot: Optional[SystemSnapshot] = None,
        processes: Optional[Sequence[ProcessInfo]] = None,
        alerts: Optional[Sequence[AlertRecord]] = None,
        power_summary: Optional[str] = None,
        **_kwargs,
    ) -> None:
        if snapshot is not None:
            self._latest_snapshot = snapshot
            if not self._hw_assessed_with_snap and self._initial_probed:
                self._hw_assessed_with_snap = True
                self.refresh_engine_status(force=False)
        if processes is not None:
            self._latest_processes = tuple(processes)
        if alerts is not None:
            self._latest_alerts = tuple(alerts)
        if power_summary is not None:
            self._latest_power_summary = power_summary

    def shutdown_workers(self, timeout_ms: int = 2500) -> None:
        self._download_cancel.set()
        for attr in ("_engine_worker", "_chat_worker", "_download_worker", "_hub_worker"):
            w = getattr(self, attr, None)
            if w is None:
                continue
            try:
                w.finished_payload.disconnect()
            except Exception:
                pass
            try:
                w.progress_payload.disconnect()
            except Exception:
                pass
            if w.isRunning():
                if not w.wait(timeout_ms):
                    w.setParent(None)
            setattr(self, attr, None)



__all__ = [
    "DARK",
    "LIGHT",
    "AlertsDiagnosticsTab",
    "CoreGridWidget",
    "GpuCoolingTab",
    "LevelBar",
    "LocalAiTab",
    "MultiSpark",
    "NetworkTab",
    "ProcessesTab",
    "StorageTab",
    "SystemCpuTab",
    "set_css",
    "set_text",
    "sync_table",
]
