#!/usr/bin/python3
"""Frameless translucent desktop HUD overlay and standalone runner for DEV UTILITIES."""
from __future__ import annotations

import json
import os
if os.environ.get("DISPLAY") and not os.environ.get("QT_QPA_PLATFORM"):
    os.environ["QT_QPA_PLATFORM"] = "xcb;wayland"
from pathlib import Path
import signal
import sys
import time
from typing import Callable, Optional

from PyQt6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QIcon
from PyQt6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QScrollBar,
    QSizeGrip,
    QSlider,
    QVBoxLayout,
    QWidget,
)

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from telemetry_models import (
    ALL_OVERLAY_METRICS,
    DEFAULT_COMPACT_SIZE,
    DEFAULT_EXPANDED_SIZE,
    MAX_OVERLAY_HEIGHT,
    MAX_OVERLAY_WIDTH,
    METRIC_LABELS,
    MIN_COMPACT_HEIGHT,
    MIN_COMPACT_WIDTH,
    MIN_EXPANDED_HEIGHT,
    MIN_EXPANDED_WIDTH,
    REFRESH_MODES,
    UNAVAILABLE,
    OverlayPreferences,
    OverlayPreferencesStore,
    SystemSnapshot,
    clamp_float,
    clamp_geometry_to_screen,
    format_bytes_gb,
    format_clock,
    format_clock_mhz,
    format_mb_as_gb,
    format_percent,
    format_power,
    format_rate,
    format_temp,
    get_config_file,
    normalize_overlay_metrics,
    normalize_refresh_mode,
)
from utilities_pages import (
    DARK,
    LIGHT,
    LevelBar,
    MultiSpark,
    _history_series,
    set_css,
    set_text,
)

ICON_PATH = HERE / "dev-utilities.svg"

_METRIC_ACCENT_KEY: dict[str, str] = {
    "cpu": "blue",
    "ram": "iris",
    "gpu": "accent",
    "storage": "accent",
    "temps": "amber",
    "cpu_clocks": "blue",
    "cpu_power": "amber",
    "gpu_clocks": "accent",
    "gpu_vram": "iris",
    "gpu_power": "amber",
    "fans": "blue",
    "nvme_temps": "amber",
}

_SPARK_METRICS = frozenset({"cpu", "ram", "gpu"})


def _rgba(hex_color: str, alpha: float) -> str:
    """Convert a hex color into CSS rgba(r, g, b, a_0_255) for true composited translucency."""
    qc = QColor(hex_color)
    if not qc.isValid():
        qc = QColor("#192331")
    a_int = max(0, min(255, int(round(clamp_float(alpha, 0.0, 1.0, 0.94) * 255.0))))
    return f"rgba({qc.red()}, {qc.green()}, {qc.blue()}, {a_int})"


class _HudDragFilter(QObject):
    """Forwards left-button press/drag/release from non-interactive child surfaces to HudOverlay."""

    _INTERACTIVE_TYPES = (QAbstractButton, QSlider, QComboBox, QSizeGrip, QScrollBar)

    def __init__(self, hud: "HudOverlay") -> None:
        super().__init__(hud)
        self._hud = hud

    def _is_interactive(self, obj: Optional[QObject]) -> bool:
        cur = obj
        while cur is not None and cur is not self._hud:
            if isinstance(cur, self._INTERACTIVE_TYPES):
                return True
            cur = cur.parent()
        return False

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # type: ignore[override]
        et = event.type()
        if et == QEvent.Type.MouseButtonPress:
            if not self._is_interactive(obj) and getattr(event, "button", lambda: None)() == Qt.MouseButton.LeftButton:
                self._hud._begin_drag(event)
                return True
        elif et == QEvent.Type.MouseMove:
            if self._hud._dragging:
                self._hud._continue_drag(event)
                return True
        elif et == QEvent.Type.MouseButtonRelease:
            if self._hud._dragging and getattr(event, "button", lambda: None)() == Qt.MouseButton.LeftButton:
                self._hud._finish_drag()
                return True
        return False


class _HudCompactPill(QFrame):
    """Static pre-created pill for Compact HUD mode (zero widget churn)."""

    def __init__(self, key: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.key = key
        self.setObjectName("hudPill")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(9, 5, 9, 5)
        lay.setSpacing(6)
        short_names = {
            "cpu": "CPU",
            "ram": "RAM",
            "gpu": "GPU",
            "storage": "DISK",
            "temps": "TEMP",
            "cpu_clocks": "CPU CLK",
            "cpu_power": "CPU W",
            "gpu_clocks": "GPU CLK",
            "gpu_vram": "VRAM",
            "gpu_power": "GPU W",
            "fans": "FAN",
            "nvme_temps": "NVMe",
        }
        self.key_lbl = QLabel(short_names.get(key, METRIC_LABELS.get(key, key)))
        self.key_lbl.setObjectName("hudPillKey")
        self.val_lbl = QLabel("—")
        self.val_lbl.setObjectName("hudPillVal")
        lay.addWidget(self.key_lbl)
        lay.addWidget(self.val_lbl)
        lay.addStretch(1)


class _HudExpandedRow(QFrame):
    """Static pre-created row for Expanded HUD mode with LevelBar and optional MultiSpark."""

    def __init__(self, key: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.key = key
        self.color_key = _METRIC_ACCENT_KEY.get(key, "accent")
        self.setObjectName("hudRow")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 7, 10, 8)
        lay.setSpacing(5)

        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        self.title_lbl = QLabel(METRIC_LABELS.get(key, key))
        self.title_lbl.setObjectName("hudRowTitle")
        self.val_lbl = QLabel("—")
        self.val_lbl.setObjectName("hudRowVal")
        hdr.addWidget(self.title_lbl)
        hdr.addStretch(1)
        hdr.addWidget(self.val_lbl)
        lay.addLayout(hdr)

        self.bar = LevelBar(self.color_key, height=7)
        lay.addWidget(self.bar)

        self.spark: Optional[MultiSpark] = None
        if key in _SPARK_METRICS:
            self.spark = MultiSpark(
                ((METRIC_LABELS.get(key, key), self.color_key),),
                fixed_max=100.0,
                height=34,
                show_legend=False,
            )
            lay.addWidget(self.spark)

    def apply_theme(self, colors: dict[str, str]) -> None:
        self.bar.apply_theme(colors)
        if self.spark is not None:
            self.spark.apply_theme(colors)


class HudOverlay(QWidget):
    """Frameless translucent always-on-top telemetry HUD styled in DEV UTILITIES palette."""

    def __init__(
        self,
        prefs_store: Optional[OverlayPreferencesStore] = None,
        colors: Optional[dict[str, str]] = None,
        on_close_callback: Optional[Callable[[], None]] = None,
        on_state_changed: Optional[Callable[[], None]] = None,
        on_open_main_callback: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.store = prefs_store if prefs_store is not None else OverlayPreferencesStore()
        self.prefs: OverlayPreferences = self.store.load()
        self.colors: dict[str, str] = dict(colors) if colors is not None else dict(DARK)
        self.on_close_callback: Optional[Callable[[], None]] = on_close_callback
        self.on_state_changed: Optional[Callable[[], None]] = on_state_changed
        self.on_open_main_callback: Optional[Callable[[], None]] = on_open_main_callback

        self._drag_offset: Optional[QPoint] = None
        self._dragging: bool = False
        self._applying_geometry = False
        self._syncing_controls = False
        self._pre_max_rect: Optional[QRect] = None
        self._active_rate_label: str = ""
        self._drag_filter = _HudDragFilter(self)

        self.setWindowTitle("DEV UTILITIES · HUD")
        if ICON_PATH.is_file():
            self.setWindowIcon(QIcon(str(ICON_PATH)))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._apply_window_flags(show_after=False)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.panel = QFrame(self)
        self.panel.setObjectName("hudPanel")
        panel_lay = QVBoxLayout(self.panel)
        panel_lay.setContentsMargins(12, 10, 12, 8)
        panel_lay.setSpacing(8)
        outer.addWidget(self.panel)

        # --- Header Bar ---
        self.header_frame = QFrame()
        self.header_frame.setObjectName("hudHeader")
        self.header_frame.setCursor(Qt.CursorShape.OpenHandCursor)
        hdr = QHBoxLayout(self.header_frame)
        hdr.setContentsMargins(2, 0, 2, 2)
        hdr.setSpacing(6)

        self.dot_lbl = QLabel("●")
        self.dot_lbl.setObjectName("hudDot")
        hdr.addWidget(self.dot_lbl)

        self.brand_lbl = QLabel("DEV UTILITIES  ·  HUD")
        self.brand_lbl.setObjectName("hudBrand")
        hdr.addWidget(self.brand_lbl)
        hdr.addStretch(1)

        self.open_app_btn = QPushButton("↗ App")
        self.open_app_btn.setObjectName("hudBtn")
        self.open_app_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_app_btn.setToolTip("Open full DEV UTILITIES main window")
        self.open_app_btn.clicked.connect(self._handle_open_main_clicked)
        self.open_app_btn.setVisible(False)
        hdr.addWidget(self.open_app_btn)

        self.mode_btn = QPushButton("Expanded")
        self.mode_btn.setObjectName("hudBtn")
        self.mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mode_btn.setToolTip("Toggle Compact / Expanded HUD mode")
        self.mode_btn.clicked.connect(self._toggle_mode)
        hdr.addWidget(self.mode_btn)

        self.full_btn = QPushButton("⛶")
        self.full_btn.setObjectName("hudIconBtn")
        self.full_btn.setCheckable(True)
        self.full_btn.setChecked(bool(self.prefs.maximized))
        self.full_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.full_btn.setToolTip("Toggle Full-Screen / Floating HUD (auto-accelerates update interval)")
        self.full_btn.clicked.connect(self._toggle_fullscreen_hud)
        hdr.addWidget(self.full_btn)

        self.gear_btn = QPushButton("⚙")
        self.gear_btn.setObjectName("hudIconBtn")
        self.gear_btn.setCheckable(True)
        self.gear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.gear_btn.setToolTip("Configure HUD opacity, update rate, pinning, and visible metrics")
        self.gear_btn.toggled.connect(self._toggle_settings)
        hdr.addWidget(self.gear_btn)

        self.close_btn = QPushButton("✕")
        self.close_btn.setObjectName("hudCloseBtn")
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.setToolTip("Hide HUD overlay (position is saved)")
        self.close_btn.clicked.connect(self._handle_close_clicked)
        hdr.addWidget(self.close_btn)

        panel_lay.addWidget(self.header_frame)

        # --- Collapsible Settings Strip ---
        self.settings_frame = QFrame()
        self.settings_frame.setObjectName("hudSettings")
        set_lay = QVBoxLayout(self.settings_frame)
        set_lay.setContentsMargins(10, 8, 10, 8)
        set_lay.setSpacing(7)

        op_row = QHBoxLayout()
        op_row.setSpacing(8)
        op_lbl = QLabel("Opacity")
        op_lbl.setObjectName("hudMuted")
        op_row.addWidget(op_lbl)
        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(35, 100)
        self.opacity_slider.setValue(int(round(self.prefs.opacity * 100)))
        self.opacity_slider.valueChanged.connect(self._on_opacity_changed)
        op_row.addWidget(self.opacity_slider, 1)
        self.opacity_val_lbl = QLabel(f"{int(round(self.prefs.opacity * 100))}%")
        self.opacity_val_lbl.setObjectName("hudMuted")
        op_row.addWidget(self.opacity_val_lbl)

        self.top_check = QCheckBox("Always on top")
        self.top_check.setChecked(self.prefs.always_on_top)
        self.top_check.toggled.connect(self._on_always_on_top_toggled)
        op_row.addWidget(self.top_check)
        set_lay.addLayout(op_row)

        rate_row = QHBoxLayout()
        rate_row.setSpacing(8)
        rate_lbl = QLabel("Update interval")
        rate_lbl.setObjectName("hudMuted")
        rate_row.addWidget(rate_lbl)
        self.rate_combo = QComboBox()
        for key, label_txt in REFRESH_MODES:
            self.rate_combo.addItem(label_txt, key)
        r_idx = self.rate_combo.findData(normalize_refresh_mode(self.prefs.refresh_mode))
        if r_idx >= 0:
            self.rate_combo.setCurrentIndex(r_idx)
        self.rate_combo.currentIndexChanged.connect(self._on_rate_combo_changed)
        rate_row.addWidget(self.rate_combo, 1)
        set_lay.addLayout(rate_row)

        metrics_grid = QGridLayout()
        metrics_grid.setContentsMargins(0, 0, 0, 0)
        metrics_grid.setHorizontalSpacing(10)
        metrics_grid.setVerticalSpacing(4)
        self.metric_checks: dict[str, QCheckBox] = {}
        for idx, key in enumerate(ALL_OVERLAY_METRICS):
            r, c = divmod(idx, 3)
            chk = QCheckBox(METRIC_LABELS.get(key, key))
            chk.setChecked(key in self.prefs.metrics)
            chk.toggled.connect(lambda _checked, k=key: self._on_metric_toggled(k))
            metrics_grid.addWidget(chk, r, c)
            self.metric_checks[key] = chk
        set_lay.addLayout(metrics_grid)

        self.settings_frame.setVisible(False)
        panel_lay.addWidget(self.settings_frame)

        # --- Pre-created Static Compact Mode Container (2-row pill grid) ---
        self.compact_container = QWidget()
        self.compact_grid = QGridLayout(self.compact_container)
        self.compact_grid.setContentsMargins(0, 0, 0, 0)
        self.compact_grid.setHorizontalSpacing(6)
        self.compact_grid.setVerticalSpacing(6)
        self.compact_pills: dict[str, _HudCompactPill] = {}
        for idx, key in enumerate(ALL_OVERLAY_METRICS):
            pill = _HudCompactPill(key, self.compact_container)
            r, c = divmod(idx, 4)
            self.compact_grid.addWidget(pill, r, c)
            self.compact_pills[key] = pill
        panel_lay.addWidget(self.compact_container, 1)

        # --- Pre-created Static Expanded Mode Container (12 static metric rows) ---
        self.expanded_scroll = QScrollArea()
        self.expanded_scroll.setWidgetResizable(True)
        self.expanded_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.expanded_body = QWidget()
        self.expanded_lay = QVBoxLayout(self.expanded_body)
        self.expanded_lay.setContentsMargins(0, 0, 2, 0)
        self.expanded_lay.setSpacing(6)

        self.expanded_rows: dict[str, _HudExpandedRow] = {}
        for key in ALL_OVERLAY_METRICS:
            row_widget = _HudExpandedRow(key, self.expanded_body)
            self.expanded_lay.addWidget(row_widget)
            self.expanded_rows[key] = row_widget
        self.expanded_lay.addStretch(1)
        self.expanded_scroll.setWidget(self.expanded_body)
        panel_lay.addWidget(self.expanded_scroll, 1)

        # --- Footer Grip Row ---
        foot = QHBoxLayout()
        foot.setContentsMargins(2, 0, 0, 0)
        self.host_lbl = QLabel("Live Telemetry")
        self.host_lbl.setObjectName("hudFoot")
        foot.addWidget(self.host_lbl)
        foot.addStretch(1)
        self.size_grip = QSizeGrip(self.panel)
        self.size_grip.setFixedSize(14, 14)
        foot.addWidget(self.size_grip, 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)
        panel_lay.addLayout(foot)

        self._install_drag_surfaces()
        self.apply_theme(self.colors)
        self._sync_metric_visibility()
        self._restore_saved_geometry()

    def _install_drag_surfaces(self) -> None:
        """Allow dragging from the HUD header, panel background, scroll viewport, and metric cards."""
        targets: list[QWidget] = [
            self.panel,
            self.header_frame,
            self.dot_lbl,
            self.brand_lbl,
            self.host_lbl,
            self.compact_container,
            self.expanded_body,
        ]
        vp = self.expanded_scroll.viewport()
        if vp is not None:
            targets.append(vp)
        for pill in self.compact_pills.values():
            targets.extend([pill, pill.key_lbl, pill.val_lbl])
        for row_w in self.expanded_rows.values():
            targets.extend([row_w, row_w.title_lbl, row_w.val_lbl, row_w.bar])
            if row_w.spark is not None:
                targets.append(row_w.spark)
        for w in targets:
            w.installEventFilter(self._drag_filter)

    # --- Window Flags & Geometry Persistence ---

    def _apply_window_flags(self, *, show_after: bool) -> None:
        was_visible = self.isVisible()
        flags = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
        if self.prefs.always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        if show_after or was_visible:
            self._restore_saved_geometry()
            self.show()
            self._reapply_saved_pos_deferred()

    def _virtual_desktop_rect(self) -> tuple[int, int, int, int]:
        screens = QApplication.screens()
        if screens:
            rect = screens[0].availableGeometry()
            for s in screens[1:]:
                rect = rect.united(s.availableGeometry())
            return (rect.x(), rect.y(), rect.width(), rect.height())
        scr = self.screen() or QApplication.primaryScreen()
        if scr is not None:
            geo = scr.availableGeometry()
            return (geo.x(), geo.y(), geo.width(), geo.height())
        return (0, 0, 1920, 1080)

    def _restore_saved_geometry(self) -> None:
        self._applying_geometry = True
        try:
            ox, oy, sw, sh = self._virtual_desktop_rect()
            if self.prefs.maximized:
                scr = self.screen() or QApplication.primaryScreen()
                sgeo = scr.availableGeometry() if scr is not None else QRect(ox, oy, sw, sh)
                self.setMinimumSize(MIN_COMPACT_WIDTH, MIN_COMPACT_HEIGHT)
                self.setMaximumSize(16384, 16384)
                self.setGeometry(sgeo)
                return

            target_w, target_h = self.prefs.active_size()
            if self.prefs.mode == "compact":
                self.setMinimumSize(MIN_COMPACT_WIDTH, MIN_COMPACT_HEIGHT)
            else:
                self.setMinimumSize(MIN_EXPANDED_WIDTH, MIN_EXPANDED_HEIGHT)
            self.setMaximumSize(MAX_OVERLAY_WIDTH, MAX_OVERLAY_HEIGHT)

            if self.settings_frame.isVisible() and self.prefs.mode == "compact":
                target_h = max(target_h, 310)

            x, y, w, h = clamp_geometry_to_screen(
                self.prefs.x,
                self.prefs.y,
                target_w,
                target_h,
                sw,
                sh,
                min_x=ox,
                min_y=oy,
            )
            self.setGeometry(x, y, w, h)
        finally:
            self._applying_geometry = False

    def _reapply_saved_pos_deferred(self) -> None:
        if self.prefs.maximized or self.prefs.x is None or self.prefs.y is None:
            return
        if QApplication.platformName().startswith("wayland"):
            return
        tx, ty = int(self.prefs.x), int(self.prefs.y)

        def _place() -> None:
            if not self.isVisible() or self._dragging or self.prefs.maximized:
                return
            self._applying_geometry = True
            try:
                self.move(tx, ty)
            finally:
                self._applying_geometry = False

        QTimer.singleShot(0, _place)

    def show_and_restore(self) -> None:
        """Reload latest persisted position/opacity from disk and open HUD in the exact saved spot."""
        disk_prefs = self.store.load()
        if disk_prefs.x is not None and disk_prefs.y is not None:
            self.prefs.x = disk_prefs.x
            self.prefs.y = disk_prefs.y
        self.prefs.opacity = disk_prefs.opacity
        self.prefs.maximized = disk_prefs.maximized
        self.full_btn.blockSignals(True)
        self.full_btn.setChecked(bool(self.prefs.maximized))
        self.full_btn.blockSignals(False)
        self.opacity_slider.blockSignals(True)
        self.opacity_slider.setValue(int(round(self.prefs.opacity * 100)))
        self.opacity_slider.blockSignals(False)
        set_text(self.opacity_val_lbl, f"{int(round(self.prefs.opacity * 100))}%")
        self.apply_theme(self.colors)
        self._restore_saved_geometry()
        self.show()
        self._reapply_saved_pos_deferred()
        if QApplication.platformName() != "offscreen":
            self.raise_()
        self._notify_state_changed()

    def set_main_app_button_visible(self, visible: bool) -> None:
        self.open_app_btn.setVisible(bool(visible) and callable(self.on_open_main_callback))

    def set_refresh_mode(self, mode: str) -> None:
        norm = normalize_refresh_mode(mode)
        if self.prefs.refresh_mode != norm:
            self.prefs.refresh_mode = norm
            self._persist_prefs()
        self.rate_combo.blockSignals(True)
        idx = self.rate_combo.findData(norm)
        if idx >= 0:
            self.rate_combo.setCurrentIndex(idx)
        self.rate_combo.blockSignals(False)

    def set_active_rate_badge(self, label_txt: str) -> None:
        self._active_rate_label = label_txt

    def is_expanded_fullscreen(self) -> bool:
        return bool(self.prefs.maximized or self.isMaximized() or self.isFullScreen())

    def _notify_state_changed(self) -> None:
        if callable(self.on_state_changed):
            self.on_state_changed()

    def _persist_prefs(self) -> None:
        self.store.save(self.prefs)

    # --- Mode, Settings, Opacity & Metric Visibility ---

    def _sync_metric_visibility(self) -> None:
        active = set(self.prefs.metrics)
        is_compact = self.prefs.mode == "compact"

        set_text(self.mode_btn, "Compact" if is_compact else "Expanded")
        self.compact_container.setVisible(is_compact)
        self.expanded_scroll.setVisible(not is_compact)

        # Repack pre-created compact pills into balanced 2-row grid without destroying widgets
        active_ordered = [k for k in ALL_OVERLAY_METRICS if k in active]
        cols = max(1, min(4, (len(active_ordered) + 1) // 2 if len(active_ordered) > 4 else len(active_ordered)))
        for idx, key in enumerate(active_ordered):
            pill = self.compact_pills[key]
            r, c = divmod(idx, cols)
            self.compact_grid.addWidget(pill, r, c)
            pill.setVisible(True)
        for key in ALL_OVERLAY_METRICS:
            if key not in active:
                self.compact_pills[key].setVisible(False)

        for key, row_w in self.expanded_rows.items():
            row_w.setVisible(key in active)

    def _toggle_mode(self) -> None:
        if self.prefs.maximized:
            self.prefs.maximized = False
            self.full_btn.blockSignals(True)
            self.full_btn.setChecked(False)
            self.full_btn.blockSignals(False)
        self.prefs.mode = "compact" if self.prefs.mode != "compact" else "expanded"
        self._sync_metric_visibility()
        self._restore_saved_geometry()
        self._persist_prefs()
        self._notify_state_changed()

    def _toggle_fullscreen_hud(self) -> None:
        want_max = self.full_btn.isChecked()
        if want_max:
            if not self.prefs.maximized and not QApplication.platformName().startswith("wayland"):
                self.prefs.x = self.x()
                self.prefs.y = self.y()
            self.prefs.maximized = True
            if self.prefs.mode == "compact":
                self.prefs.mode = "expanded"
                self._sync_metric_visibility()
        else:
            self.prefs.maximized = False
        self._restore_saved_geometry()
        self._reapply_saved_pos_deferred()
        self._persist_prefs()
        self._notify_state_changed()

    def _handle_open_main_clicked(self) -> None:
        if callable(self.on_open_main_callback):
            self.on_open_main_callback()

    def _on_rate_combo_changed(self, _idx: int) -> None:
        chosen = normalize_refresh_mode(self.rate_combo.currentData())
        self.prefs.refresh_mode = chosen
        self._persist_prefs()
        self._notify_state_changed()

    def _toggle_settings(self, checked: bool) -> None:
        self.settings_frame.setVisible(checked)
        self._restore_saved_geometry()

    def _on_opacity_changed(self, value: int) -> None:
        op = clamp_float(value / 100.0, 0.35, 1.0, 0.94)
        self.prefs.opacity = op
        set_text(self.opacity_val_lbl, f"{int(round(op * 100))}%")
        self.apply_theme(self.colors)
        self._persist_prefs()

    def _on_always_on_top_toggled(self, checked: bool) -> None:
        self.prefs.always_on_top = bool(checked)
        self._apply_window_flags(show_after=self.isVisible())
        self._persist_prefs()

    def _on_metric_toggled(self, toggled_key: str) -> None:
        if self._syncing_controls:
            return
        chosen = [k for k, chk in self.metric_checks.items() if chk.isChecked()]
        if not chosen:
            # Keep at least one metric active
            self._syncing_controls = True
            self.metric_checks[toggled_key].setChecked(True)
            self._syncing_controls = False
            return
        self.prefs.metrics = normalize_overlay_metrics(chosen)
        self._sync_metric_visibility()
        self._persist_prefs()

    # --- Theme Styling (100% DEV UTILITIES Palette — Zero Gold!) ---

    def apply_theme(self, colors: dict[str, str]) -> None:
        self.colors = dict(colors)
        c = self.colors
        op = clamp_float(self.prefs.opacity, 0.35, 1.0, 0.94)
        panel_rgba = _rgba(c["panel"], op)
        card_rgba = _rgba(c["field"], min(1.0, op * 0.92))
        btn_rgba = _rgba(c["field"], min(1.0, max(0.55, op)))
        border_rgba = _rgba(c["border"], min(1.0, max(0.5, op)))
        css = f"""
        QFrame#hudPanel {{
            background: {panel_rgba};
            border: 1px solid {border_rgba};
            border-radius: 14px;
            font-family: "Noto Sans";
        }}
        QFrame#hudHeader, QWidget {{
            background: transparent;
            color: {c['ink']};
            font: 13px "Noto Sans";
        }}
        QLabel#hudDot {{
            color: {c['accent']};
            font-size: 13px;
        }}
        QLabel#hudBrand {{
            color: {c['ink']};
            font-size: 13px;
            font-weight: 800;
            letter-spacing: 0.7px;
        }}
        QLabel#hudMuted, QLabel#hudFoot {{
            color: {c['muted']};
            font-size: 11px;
        }}
        QFrame#hudSettings {{
            background: {card_rgba};
            border: 1px solid {border_rgba};
            border-radius: 10px;
        }}
        QFrame#hudPill {{
            background: {card_rgba};
            border: 1px solid {border_rgba};
            border-radius: 9px;
        }}
        QLabel#hudPillKey {{
            color: {c['muted']};
            font-size: 11px;
            font-weight: 700;
        }}
        QLabel#hudPillVal {{
            color: {c['ink']};
            font-size: 12px;
            font-weight: 650;
        }}
        QFrame#hudRow {{
            background: {card_rgba};
            border: 1px solid {border_rgba};
            border-radius: 10px;
        }}
        QLabel#hudRowTitle {{
            color: {c['muted']};
            font-size: 12px;
            font-weight: 650;
        }}
        QLabel#hudRowVal {{
            color: {c['ink']};
            font-size: 12px;
            font-weight: 650;
        }}
        QComboBox {{
            background: {btn_rgba};
            color: {c['ink']};
            border: 1px solid {border_rgba};
            border-radius: 7px;
            padding: 3px 8px;
            font-size: 11px;
        }}
        QComboBox QAbstractItemView {{
            background: {c['panel']};
            color: {c['ink']};
            selection-background-color: {c['raised']};
        }}
        QPushButton#hudBtn, QPushButton#hudIconBtn, QPushButton#hudCloseBtn {{
            background: {btn_rgba};
            color: {c['ink']};
            border: 1px solid {border_rgba};
            border-radius: 7px;
            padding: 3px 9px;
            font-size: 12px;
            font-weight: 600;
        }}
        QPushButton#hudBtn:hover, QPushButton#hudIconBtn:hover {{
            background: {c['raised']};
            border-color: {c['accent']};
        }}
        QPushButton#hudIconBtn:checked {{
            background: {c['soft']};
            color: {c['accent']};
            border-color: {c['accent']};
        }}
        QPushButton#hudCloseBtn:hover {{
            background: {c['badbg']};
            color: {c['warn']};
            border-color: {c['warn']};
        }}
        QCheckBox {{
            color: {c['ink']};
            font-size: 11px;
            spacing: 5px;
        }}
        QCheckBox::indicator {{
            width: 13px;
            height: 13px;
            border-radius: 3px;
            border: 1px solid {c['muted']};
            background: {c['panel']};
        }}
        QCheckBox::indicator:checked {{
            background: {c['accent']};
            border-color: {c['accent']};
        }}
        QSlider::groove:horizontal {{
            height: 5px;
            background: {c['border']};
            border-radius: 2px;
        }}
        QSlider::sub-page:horizontal {{
            background: {c['accent']};
            border-radius: 2px;
        }}
        QSlider::handle:horizontal {{
            background: {c['ink']};
            border: 1px solid {c['accent']};
            width: 12px;
            margin: -4px 0;
            border-radius: 6px;
        }}
        QScrollArea {{
            background: transparent;
            border: none;
        }}
        QScrollBar:vertical {{
            background: transparent;
            width: 7px;
        }}
        QScrollBar::handle:vertical {{
            background: {c['border']};
            border-radius: 3px;
            min-height: 22px;
        }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
            height: 0;
        }}
        """
        set_css(self.panel, css)
        for row_w in self.expanded_rows.values():
            row_w.apply_theme(c)

    # --- In-Place Flicker-Free Telemetry Refresh ---

    def _compute_metric_display(
        self,
        key: str,
        snap: SystemSnapshot,
    ) -> tuple[str, str, Optional[float]]:
        """Return (compact_text, expanded_text, bar_percent_0_to_100) from real snapshot values."""
        cpu = snap.cpu
        mem = snap.memory
        gpu = snap.gpu

        if key == "cpu":
            pct = cpu.percent
            c_txt = format_percent(pct, 0)
            t_extra = f" · {format_temp(cpu.temperature_c)}" if cpu.temperature_c is not None else ""
            return (c_txt, f"{format_percent(pct, 1)}{t_extra}", pct)

        if key == "ram":
            if mem is None:
                return ("—", UNAVAILABLE, None)
            return (
                format_percent(mem.percent, 0),
                f"{format_bytes_gb(mem.used_bytes)} / {format_bytes_gb(mem.total_bytes)} ({mem.percent:.0f}%)",
                mem.percent,
            )

        if key == "gpu":
            if not gpu.available:
                return ("—", UNAVAILABLE, None)
            pct = gpu.utilization_percent
            t_extra = f" · {format_temp(gpu.temperature_c)}" if gpu.temperature_c is not None else ""
            return (format_percent(pct, 0), f"{format_percent(pct, 0)}{t_extra}", pct)

        if key == "storage":
            root = snap.root_disk
            if root is None:
                return ("—", UNAVAILABLE, None)
            io_extra = ""
            if snap.disk_io is not None:
                r_bps = snap.disk_io.read_bytes_per_sec or 0.0
                w_bps = snap.disk_io.write_bytes_per_sec or 0.0
                if r_bps + w_bps >= 1024.0:
                    io_extra = f" · {format_rate(r_bps + w_bps, 0)}"
            return (
                f"{root.percent:.0f}%",
                f"{root.mountpoint} {root.percent:.0f}% ({format_bytes_gb(root.free_bytes)} free){io_extra}",
                root.percent,
            )

        if key == "temps":
            c_t = cpu.temperature_c
            g_t = gpu.temperature_c if gpu.available else None
            parts = []
            if c_t is not None:
                parts.append(f"CPU {c_t:.0f}°C")
            if g_t is not None:
                parts.append(f"GPU {g_t:.0f}°C")
            if not parts and snap.temperatures:
                top_t = max(snap.temperatures, key=lambda t: t.current_c)
                parts.append(f"{top_t.current_c:.0f}°C")
            peak = max([x for x in (c_t, g_t) if x is not None], default=None)
            bar_pct = min(100.0, max(0.0, (peak / 100.0) * 100.0)) if peak is not None else None
            return (
                f"{peak:.0f}°C" if peak is not None else "—",
                "  ·  ".join(parts) if parts else UNAVAILABLE,
                bar_pct,
            )

        if key == "cpu_clocks":
            cur = cpu.freq_current_mhz
            mx = cpu.freq_max_mhz
            ratio = (cur * 100.0 / mx) if (cur and mx and mx > 0) else (min(100.0, cur / 55.0) if cur else None)
            return (
                format_clock(cur),
                f"{format_clock(cur)} / {format_clock(mx)}",
                ratio,
            )

        if key == "cpu_power":
            w = cpu.power_watts
            if w is None:
                return ("—", cpu.power_status or UNAVAILABLE, None)
            return (f"{w:.0f} W", format_power(w), min(100.0, (w / 160.0) * 100.0))

        if key == "gpu_clocks":
            if not gpu.available or gpu.clock_graphics_mhz is None:
                return ("—", UNAVAILABLE, None)
            g_clk = gpu.clock_graphics_mhz
            return (
                format_clock_mhz(g_clk),
                f"Core {format_clock_mhz(g_clk)} · Mem {format_clock_mhz(gpu.clock_memory_mhz)}",
                min(100.0, (g_clk / 3000.0) * 100.0),
            )

        if key == "gpu_vram":
            if not gpu.available:
                return ("—", UNAVAILABLE, None)
            return (
                format_percent(gpu.memory_percent, 0),
                f"{format_mb_as_gb(gpu.memory_used_mb)} / {format_mb_as_gb(gpu.memory_total_mb)} ({format_percent(gpu.memory_percent, 0)})",
                gpu.memory_percent,
            )

        if key == "gpu_power":
            if not gpu.available or gpu.power_draw_watts is None:
                return ("—", UNAVAILABLE, None)
            lim = gpu.power_limit_watts
            ratio = (gpu.power_draw_watts * 100.0 / lim) if (lim and lim > 0) else min(100.0, gpu.power_draw_watts / 4.0)
            return (
                f"{gpu.power_draw_watts:.0f} W",
                format_power(gpu.power_draw_watts, lim),
                ratio,
            )

        if key == "fans":
            if snap.fans:
                peak_rpm = max(f.rpm for f in snap.fans)
                return (
                    f"{peak_rpm:,} RPM",
                    f"{peak_rpm:,} RPM ({len(snap.fans)} sensor{'s' if len(snap.fans) != 1 else ''})",
                    min(100.0, (peak_rpm / 5000.0) * 100.0),
                )
            if gpu.available and gpu.fan_speed_percent is not None:
                return (
                    format_percent(gpu.fan_speed_percent, 0),
                    f"GPU Fan {format_percent(gpu.fan_speed_percent, 0)}",
                    gpu.fan_speed_percent,
                )
            return ("—", UNAVAILABLE, None)

        if key == "nvme_temps":
            nv = snap.nvme_temperatures
            if not nv:
                return ("—", UNAVAILABLE, None)
            peak_nv = max(t.current_c for t in nv)
            summary = " · ".join(f"{t.current_c:.0f}°C" for t in nv[:3])
            return (f"{peak_nv:.0f}°C", summary, min(100.0, (peak_nv / 85.0) * 100.0))

        return ("—", UNAVAILABLE, None)

    def update_telemetry(self, snapshot: Optional[SystemSnapshot], history: object = None) -> None:
        """Update visible pre-created HUD metric widgets in-place with zero flicker."""
        if snapshot is None:
            return
        rate_sfx = f"  ·  {self._active_rate_label}" if self._active_rate_label else ""
        set_text(
            self.host_lbl,
            f"{snapshot.system.hostname}  ·  {time.strftime('%H:%M:%S', time.localtime(snapshot.timestamp or time.time()))}{rate_sfx}",
        )

        active = set(self.prefs.metrics)
        is_compact = self.prefs.mode == "compact"

        for key in active:
            c_txt, e_txt, bar_pct = self._compute_metric_display(key, snapshot)
            if is_compact:
                pill = self.compact_pills.get(key)
                if pill is not None:
                    set_text(pill.val_lbl, c_txt)
            else:
                row_w = self.expanded_rows.get(key)
                if row_w is not None:
                    set_text(row_w.val_lbl, e_txt)
                    row_w.bar.set_value(bar_pct)
                    if row_w.spark is not None:
                        if key == "cpu":
                            row_w.spark.set_series(_history_series(history, "cpu"))
                        elif key == "ram":
                            row_w.spark.set_series(_history_series(history, "memory"))
                        elif key == "gpu":
                            row_w.spark.set_series(_history_series(history, "gpu_util"))

    update_data = update_telemetry

    # --- Dragging, Position Persistence, Resizing, and Close Handling ---

    def _record_current_position(self, *, save_disk: bool = False) -> None:
        if self._applying_geometry or self.prefs.maximized or self.isMaximized() or self.isFullScreen():
            return
        if QApplication.platformName().startswith("wayland"):
            return
        self.prefs.x = int(self.x())
        self.prefs.y = int(self.y())
        if save_disk:
            self._persist_prefs()

    def _begin_drag(self, event) -> None:
        if self.prefs.maximized:
            return
        self.header_frame.setCursor(Qt.CursorShape.ClosedHandCursor)
        if QApplication.platformName().startswith("wayland"):
            wh = self.windowHandle()
            if wh is not None and hasattr(wh, "startSystemMove"):
                wh.startSystemMove()
            self.header_frame.setCursor(Qt.CursorShape.OpenHandCursor)
            return
        gpos = event.globalPosition().toPoint()
        self._drag_offset = gpos - self.pos()
        self._dragging = True

    def _continue_drag(self, event) -> None:
        if not self._dragging or self._drag_offset is None:
            return
        if not (event.buttons() & Qt.MouseButton.LeftButton):
            self._finish_drag()
            return
        target = event.globalPosition().toPoint() - self._drag_offset
        self.move(target)

    def _finish_drag(self) -> None:
        self._dragging = False
        self._drag_offset = None
        self.header_frame.setCursor(Qt.CursorShape.OpenHandCursor)
        self._record_current_position(save_disk=True)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._begin_drag(event)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            self._continue_drag(event)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._finish_drag()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        if self.isVisible() and not self._applying_geometry:
            self._record_current_position(save_disk=False)

    def hideEvent(self, event) -> None:
        self._record_current_position(save_disk=True)
        super().hideEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._applying_geometry or self.prefs.maximized:
            return
        if not (self.prefs.mode == "compact" and self.settings_frame.isVisible()):
            self.prefs.set_active_size(self.width(), self.height())
            self._persist_prefs()

    def _handle_close_clicked(self) -> None:
        self._record_current_position(save_disk=True)
        self.close()

    def closeEvent(self, event) -> None:
        self._record_current_position(save_disk=True)
        super().closeEvent(event)
        if callable(self.on_close_callback):
            self.on_close_callback()
        self._notify_state_changed()


# --- Standalone Overlay Runner (`dev-utilities --overlay`) ---


class _StandaloneTelemetryThread(QThread):
    """Background 1.0s hardware polling thread for standalone HUD execution."""

    sample_ready = pyqtSignal(object, object)

    def __init__(self, interval_sec: float = 1.0, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._interval = max(0.5, float(interval_sec))
        self.low_resource = False
        self._running = True
        self._wake = False

    def set_interval(self, sec: float, low_resource: bool = False) -> None:
        old = self._interval
        self._interval = max(0.5, float(sec))
        self.low_resource = bool(low_resource)
        if self._interval < old:
            self._wake = True

    def stop(self) -> None:
        self._running = False
        self._wake = True

    def run(self) -> None:
        import telemetry_core  # type: ignore

        monitor = telemetry_core.SystemMonitor()
        history = telemetry_core.TelemetryHistory(max_points=60)
        monitor.prime()
        self.msleep(180)
        while self._running:
            t0 = time.monotonic()
            try:
                snap = monitor.collect_snapshot(lightweight=self.low_resource)
                history.record(snap)
                self.sample_ready.emit(snap, history)
            except Exception:
                pass
            elapsed = time.monotonic() - t0
            wait_ms = max(100, int(round((self._interval - elapsed) * 1000)))
            step = 100
            waited = 0
            while self._running and not self._wake and waited < wait_ms:
                chunk = min(step, wait_ms - waited)
                self.msleep(chunk)
                waited += chunk
            self._wake = False


def _load_saved_theme_colors() -> dict[str, str]:
    prefs_path = get_config_file("profiles.json")
    try:
        if prefs_path.is_file():
            raw = json.loads(prefs_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and raw.get("theme") == "light":
                return dict(LIGHT)
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return dict(DARK)


def run_standalone_overlay() -> int:
    """Launch a standalone QApplication running HudOverlay with adaptive low-resource polling."""
    os.umask(0o077)
    if os.environ.get("DISPLAY") and not os.environ.get("QT_QPA_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = "xcb;wayland"
    app = QApplication.instance()
    owns_app = app is None
    if app is None:
        app = QApplication(sys.argv)
    app.setApplicationName("DEV UTILITIES HUD")
    if ICON_PATH.is_file():
        app.setWindowIcon(QIcon(str(ICON_PATH)))

    colors = _load_saved_theme_colors()
    worker = _StandaloneTelemetryThread(interval_sec=3.5)

    def _on_hud_closed() -> None:
        worker.stop()
        worker.wait(1500)
        if owns_app:
            app.quit()

    hud_ref: list[HudOverlay] = []

    def _sync_standalone_rate() -> None:
        if not hud_ref:
            return
        h = hud_ref[0]
        rm = normalize_refresh_mode(h.prefs.refresh_mode)
        if rm == "auto":
            if h.is_expanded_fullscreen():
                worker.set_interval(1.0, low_resource=False)
                h.set_active_rate_badge("1.0s Live")
            else:
                worker.set_interval(3.5, low_resource=True)
                h.set_active_rate_badge("3.5s Eco")
        else:
            sec = float(rm)
            worker.set_interval(sec, low_resource=(sec >= 3.5 and not h.is_expanded_fullscreen()))
            h.set_active_rate_badge(f"{sec:.1f}s")

    hud = HudOverlay(colors=colors, on_close_callback=_on_hud_closed, on_state_changed=_sync_standalone_rate)
    hud_ref.append(hud)
    _sync_standalone_rate()
    worker.sample_ready.connect(hud.update_telemetry)
    app.aboutToQuit.connect(lambda: (worker.stop(), worker.wait(1500)))
    signal.signal(signal.SIGINT, lambda *_: hud.close())

    hud.show_and_restore()
    worker.start()
    if owns_app:
        return int(app.exec())
    return 0


__all__ = ["HudOverlay", "run_standalone_overlay"]


if __name__ == "__main__":
    raise SystemExit(run_standalone_overlay())
