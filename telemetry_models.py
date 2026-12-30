#!/usr/bin/python3
"""Immutable telemetry, alert, diagnostics, overlay, and formatting models for DEV UTILITIES."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
import json
import os
from pathlib import Path
import tempfile
from typing import Iterable, Optional


UNAVAILABLE = "Unavailable"


def get_config_dir() -> Path:
    override = os.environ.get("DEV_UTILITIES_CONFIG_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg:
        return Path(xdg).expanduser() / "dev-utilities"
    return Path.home() / ".config" / "dev-utilities"


def get_config_file(filename: str) -> Path:
    return get_config_dir() / filename


def get_runtime_dir() -> Path:
    return Path(f"/run/user/{os.getuid()}/dev-utilities-v1")


def atomic_write_json(path: Path, data: object, mode: int = 0o600) -> bool:
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.parent.is_symlink() or (path.exists() and path.is_symlink()):
            return False
        payload = json.dumps(data, ensure_ascii=False, indent=2)
        fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
        try:
            os.fchmod(fd, mode)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, path)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise
        return True
    except OSError:
        return False


# --- Formatters ---

def format_bytes(num_bytes: Optional[float], precision: int = 1) -> str:
    if num_bytes is None or num_bytes < 0:
        return UNAVAILABLE
    units = ("B", "KiB", "MiB", "GiB", "TiB", "PiB")
    value = float(num_bytes)
    for unit in units:
        if value < 1024.0 or unit == units[-1]:
            if unit == "B":
                return f"{int(round(value))} B"
            return f"{value:.{precision}f} {unit}"
        value /= 1024.0
    return f"{value:.{precision}f} PiB"


def format_bytes_gb(num_bytes: Optional[float], precision: int = 1) -> str:
    if num_bytes is None or num_bytes < 0:
        return UNAVAILABLE
    return f"{float(num_bytes) / 1073741824.0:.{precision}f} GiB"


def format_mb_as_gb(num_mb: Optional[float], precision: int = 1) -> str:
    if num_mb is None or num_mb < 0:
        return UNAVAILABLE
    return f"{num_mb / 1024.0:.{precision}f} GiB"


def format_rate(bytes_per_sec: Optional[float], precision: int = 1) -> str:
    if bytes_per_sec is None or bytes_per_sec < 0:
        return UNAVAILABLE
    return f"{format_bytes(bytes_per_sec, precision=precision)}/s"


def format_percent(value: Optional[float], precision: int = 1) -> str:
    if value is None:
        return UNAVAILABLE
    return f"{value:.{precision}f}%"


def format_temp(temp_c: Optional[float], precision: int = 0) -> str:
    if temp_c is None:
        return UNAVAILABLE
    return f"{temp_c:.{precision}f} °C"


def format_clock(mhz: Optional[float]) -> str:
    if mhz is None or mhz < 0:
        return UNAVAILABLE
    if mhz >= 1000.0:
        return f"{mhz / 1000.0:.2f} GHz"
    return f"{mhz:.0f} MHz"


def format_clock_mhz(mhz: Optional[float]) -> str:
    if mhz is None or mhz < 0:
        return UNAVAILABLE
    return f"{mhz:.0f} MHz"


def format_power(watts: Optional[float], limit_watts: Optional[float] = None) -> str:
    if watts is None:
        return UNAVAILABLE
    if limit_watts is not None and limit_watts > 0:
        return f"{watts:.1f} / {limit_watts:.0f} W"
    return f"{watts:.1f} W"


def format_uptime(seconds: Optional[float]) -> str:
    if seconds is None:
        return UNAVAILABLE
    total = max(0, int(seconds))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days > 0:
        word = "day" if days == 1 else "days"
        return f"{days} {word}, {hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def format_timestamp(epoch_seconds: Optional[float]) -> str:
    if epoch_seconds is None:
        return UNAVAILABLE
    try:
        return datetime.fromtimestamp(epoch_seconds).strftime("%Y-%m-%d %H:%M:%S")
    except (OSError, OverflowError, ValueError):
        return UNAVAILABLE


def format_duration_short(seconds: Optional[int]) -> str:
    if seconds is None or seconds < 0:
        return UNAVAILABLE
    hours, rem = divmod(seconds, 3600)
    minutes = rem // 60
    if hours > 0:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m"


# --- Telemetry Dataclasses ---

@dataclass(frozen=True)
class TemperatureReading:
    group: str
    label: str
    current_c: float
    high_c: Optional[float] = None
    critical_c: Optional[float] = None
    category: str = "Other"
    hardware_label: Optional[str] = None


@dataclass(frozen=True)
class FanReading:
    group: str
    label: str
    rpm: int
    hardware_label: Optional[str] = None


@dataclass(frozen=True)
class CpuMetrics:
    percent: Optional[float]
    per_core: tuple[float, ...] = ()
    per_core_freq_mhz: tuple[float, ...] = ()
    freq_current_mhz: Optional[float] = None
    freq_min_mhz: Optional[float] = None
    freq_max_mhz: Optional[float] = None
    physical_cores: Optional[int] = None
    logical_cores: Optional[int] = None
    load_avg: Optional[tuple[float, float, float]] = None
    temperature_c: Optional[float] = None
    temperature_source: Optional[str] = None
    model_name: Optional[str] = None
    power_watts: Optional[float] = None
    power_status: Optional[str] = None
    throttling_active: Optional[bool] = None
    throttle_count_package: Optional[int] = None
    throttle_count_core: Optional[int] = None
    throttle_time_ms: Optional[int] = None
    throttle_status: Optional[str] = None


@dataclass(frozen=True)
class MemoryMetrics:
    total_bytes: int
    used_bytes: int
    available_bytes: int
    free_bytes: int
    percent: float
    cached_bytes: Optional[int] = None
    buffers_bytes: Optional[int] = None
    shared_bytes: Optional[int] = None


@dataclass(frozen=True)
class SwapMetrics:
    total_bytes: int
    used_bytes: int
    free_bytes: int
    percent: Optional[float]
    sin_bytes: Optional[int] = None
    sout_bytes: Optional[int] = None
    available: bool = True


@dataclass(frozen=True)
class DiskMetrics:
    device: str
    mountpoint: str
    fstype: str
    total_bytes: int
    used_bytes: int
    free_bytes: int
    percent: float


@dataclass(frozen=True)
class DiskIoMetrics:
    read_bytes_per_sec: Optional[float] = None
    write_bytes_per_sec: Optional[float] = None
    read_bytes_total: Optional[int] = None
    write_bytes_total: Optional[int] = None


@dataclass(frozen=True)
class StorageDriveHealth:
    name: str
    device: str
    model: Optional[str] = None
    serial: Optional[str] = None
    firmware: Optional[str] = None
    transport: str = "Unknown"
    media_type: str = "Unknown"
    size_bytes: Optional[int] = None
    temperature_c: Optional[float] = None
    smart_supported: bool = False
    smart_passed: Optional[bool] = None
    smart_status: str = "Unavailable"
    permission_required: bool = False
    wear_percent: Optional[float] = None
    available_spare_percent: Optional[float] = None
    power_on_hours: Optional[int] = None
    media_errors: Optional[int] = None
    read_bytes_per_sec: Optional[float] = None
    write_bytes_per_sec: Optional[float] = None
    mountpoints: tuple[str, ...] = ()


@dataclass(frozen=True)
class GpuProcess:
    pid: int
    name: str
    used_memory_mb: Optional[float] = None
    proc_type: Optional[str] = None
    sm_util_percent: Optional[float] = None
    enc_util_percent: Optional[float] = None
    dec_util_percent: Optional[float] = None


@dataclass(frozen=True)
class GpuMetrics:
    available: bool
    reason: Optional[str] = None
    name: Optional[str] = None
    driver_version: Optional[str] = None
    cuda_version: Optional[str] = None
    compute_capability: Optional[str] = None
    pstate: Optional[str] = None
    pci_bus_id: Optional[str] = None
    utilization_percent: Optional[float] = None
    memory_utilization_percent: Optional[float] = None
    encoder_utilization_percent: Optional[float] = None
    decoder_utilization_percent: Optional[float] = None
    cuda_utilization_percent: Optional[float] = None
    memory_used_mb: Optional[float] = None
    memory_total_mb: Optional[float] = None
    memory_percent: Optional[float] = None
    temperature_c: Optional[float] = None
    power_draw_watts: Optional[float] = None
    power_limit_watts: Optional[float] = None
    clock_graphics_mhz: Optional[float] = None
    clock_sm_mhz: Optional[float] = None
    clock_memory_mhz: Optional[float] = None
    clock_video_mhz: Optional[float] = None
    fan_speed_percent: Optional[float] = None
    thermal_throttling: Optional[bool] = None
    throttle_reasons: Optional[str] = None
    processes: tuple[GpuProcess, ...] = ()
    vendor: str = "unknown"
    form_factor: str = "Discrete GPU"
    secondary_gpus: tuple[str, ...] = ()


@dataclass(frozen=True)
class NetworkInterfaceInfo:
    name: str
    is_up: bool
    speed_mbps: Optional[int] = None
    ipv4: Optional[str] = None
    ipv6: Optional[str] = None


@dataclass(frozen=True)
class NetworkConnectionInfo:
    protocol: str
    local_addr: str
    remote_addr: str
    status: str
    pid: Optional[int] = None
    process_name: str = "—"


@dataclass(frozen=True)
class ProcessNetworkSummary:
    pid: int
    process_name: str
    total_sockets: int
    established_count: int = 0
    listen_count: int = 0
    sample_remote: Optional[str] = None


@dataclass(frozen=True)
class LatencyReading:
    target: str
    rtt_ms: Optional[float] = None
    status: str = "Unavailable"
    measured_at: float = 0.0


@dataclass(frozen=True)
class NetworkMetrics:
    download_bytes_per_sec: Optional[float] = None
    upload_bytes_per_sec: Optional[float] = None
    bytes_recv_total: Optional[int] = None
    bytes_sent_total: Optional[int] = None
    interfaces: tuple[NetworkInterfaceInfo, ...] = ()
    connections: tuple[NetworkConnectionInfo, ...] = ()
    process_activity: tuple[ProcessNetworkSummary, ...] = ()
    permission_note: Optional[str] = None
    latency: Optional[LatencyReading] = None


@dataclass(frozen=True)
class BatteryMetrics:
    available: bool
    percent: Optional[float] = None
    seconds_left: Optional[int] = None
    power_plugged: Optional[bool] = None
    status: Optional[str] = None
    manufacturer: Optional[str] = None
    model_name: Optional[str] = None
    health_percent: Optional[float] = None
    cycle_count: Optional[int] = None
    voltage_v: Optional[float] = None
    power_watts: Optional[float] = None
    capacity_full_wh: Optional[float] = None
    capacity_design_wh: Optional[float] = None


@dataclass(frozen=True)
class SystemInfo:
    hostname: str
    os_name: str
    kernel: str
    architecture: str
    python_version: str
    boot_time: float
    uptime_seconds: float
    cpu_model: Optional[str] = None
    desktop_env: Optional[str] = None


@dataclass(frozen=True)
class ProcessInfo:
    pid: int
    name: str
    username: str
    status: str
    cpu_percent: float
    memory_percent: float
    memory_rss_bytes: int
    num_threads: Optional[int] = None
    ppid: int = 0
    cmdline: str = ""
    io_read_bytes_per_sec: Optional[float] = None
    io_write_bytes_per_sec: Optional[float] = None
    net_connections: int = 0
    high_resource: bool = False
    unresponsive: bool = False
    unresponsive_reason: Optional[str] = None


@dataclass(frozen=True)
class ProcessTreeRow:
    process: ProcessInfo
    depth: int
    child_count: int


@dataclass(frozen=True)
class TerminationResult:
    success: bool
    pid: int
    signal_name: str
    message: str


@dataclass(frozen=True)
class SystemSnapshot:
    timestamp: float
    cpu: CpuMetrics
    memory: Optional[MemoryMetrics]
    swap: Optional[SwapMetrics]
    disks: tuple[DiskMetrics, ...]
    disk_io: Optional[DiskIoMetrics]
    gpu: GpuMetrics
    network: Optional[NetworkMetrics]
    temperatures: tuple[TemperatureReading, ...]
    fans: tuple[FanReading, ...]
    battery: BatteryMetrics
    system: SystemInfo
    errors: tuple[str, ...] = field(default_factory=tuple)
    drives: tuple[StorageDriveHealth, ...] = ()

    @property
    def root_disk(self) -> Optional[DiskMetrics]:
        for disk in self.disks:
            if disk.mountpoint == "/":
                return disk
        return self.disks[0] if self.disks else None

    @property
    def nvme_temperatures(self) -> tuple[TemperatureReading, ...]:
        hwmon_nvme = tuple(
            t for t in self.temperatures if (t.group or "").lower().startswith("nvme")
        )
        if hwmon_nvme:
            return hwmon_nvme
        drive_temps = []
        for drv in self.drives:
            if drv.temperature_c is not None and (
                drv.transport.upper() == "NVME" or drv.name.lower().startswith("nvme")
            ):
                drive_temps.append(
                    TemperatureReading(
                        group="nvme",
                        label=drv.model or drv.name,
                        current_c=drv.temperature_c,
                        category="Storage",
                        hardware_label=f"NVMe ({drv.name})",
                    )
                )
        return tuple(drive_temps)

    def to_dict(self) -> dict:
        return asdict(self)


# --- Alerts & Diagnostics Dataclasses ---

@dataclass(frozen=True)
class AlertRecord:
    alert_key: str
    timestamp: float
    severity: str
    category: str
    title: str
    message: str
    metric_value: str
    threshold_value: str
    acknowledged: bool = False


@dataclass(frozen=True)
class DiagnosticCheckItem:
    subsystem: str
    status: str
    headline: str
    details: str


@dataclass(frozen=True)
class SystemDiagnosticReport:
    generated_at: float
    hostname: str
    overall_status: str
    summary: str
    checks: tuple[DiagnosticCheckItem, ...]


@dataclass(frozen=True)
class FreezeTarget:
    kind: str  # "process" or "service"
    identifier: str
    label: str = ""

    def normalized_id(self) -> str:
        return self.identifier.strip()

    def display_label(self) -> str:
        return (self.label or self.identifier).strip()

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "identifier": self.identifier,
            "label": self.display_label(),
        }

    @classmethod
    def from_dict(cls, raw: object) -> Optional["FreezeTarget"]:
        if not isinstance(raw, dict):
            return None
        kind = str(raw.get("kind") or "process").strip().lower()
        if kind not in ("process", "service"):
            kind = "process"
        ident = str(raw.get("identifier") or "").strip()
        if not ident:
            return None
        lbl = str(raw.get("label") or ident).strip()
        return cls(kind=kind, identifier=ident, label=lbl)


@dataclass(frozen=True)
class FreezeProfile:
    name: str
    description: str
    power_mode: str = "performance"  # "performance", "balanced", "power-saver", or "keep"
    targets: tuple[FreezeTarget, ...] = ()
    builtin: bool = False

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "power_mode": self.power_mode,
            "targets": [t.to_dict() for t in self.targets],
            "builtin": self.builtin,
        }

    @classmethod
    def from_dict(cls, raw: object) -> Optional["FreezeProfile"]:
        if not isinstance(raw, dict):
            return None
        name = " ".join(str(raw.get("name") or "").split())[:55]
        if not name:
            return None
        desc = str(raw.get("description") or "").strip()[:240]
        pm = str(raw.get("power_mode") or "performance").strip().lower()
        if pm not in ("performance", "balanced", "power-saver", "keep"):
            pm = "performance"
        raw_targets = raw.get("targets")
        parsed_targets: list[FreezeTarget] = []
        seen: set[tuple[str, str]] = set()
        if isinstance(raw_targets, (list, tuple)):
            for item in raw_targets:
                ft = FreezeTarget.from_dict(item)
                if ft is not None:
                    key = (ft.kind, ft.identifier.lower())
                    if key not in seen:
                        seen.add(key)
                        parsed_targets.append(ft)
        return cls(
            name=name,
            description=desc,
            power_mode=pm,
            targets=tuple(parsed_targets),
            builtin=bool(raw.get("builtin", False)),
        )


@dataclass(frozen=True)
class HealthFinding:
    severity: str  # "FAIL_RISK", "IMPROVE", "HEALTHY"
    category: str
    component: str
    observation: str
    recommendation: str


@dataclass(frozen=True)
class DeepHealthAnalysis:
    generated_at: float
    hostname: str
    health_score: int
    overall_verdict: str
    summary: str
    fail_risk_count: int
    improve_count: int
    healthy_count: int
    findings: tuple[HealthFinding, ...]


# --- Overlay Preferences ---

CORE_OVERLAY_METRICS: tuple[str, ...] = ("cpu", "ram", "gpu", "storage", "temps")
ADVANCED_OVERLAY_METRICS: tuple[str, ...] = (
    "cpu_clocks",
    "cpu_power",
    "gpu_clocks",
    "gpu_vram",
    "gpu_power",
    "fans",
    "nvme_temps",
)
DEFAULT_OVERLAY_METRICS: tuple[str, ...] = CORE_OVERLAY_METRICS
ALL_OVERLAY_METRICS: tuple[str, ...] = CORE_OVERLAY_METRICS + ADVANCED_OVERLAY_METRICS
METRIC_LABELS: dict[str, str] = {
    "cpu": "CPU",
    "ram": "RAM",
    "gpu": "GPU",
    "storage": "Storage",
    "temps": "Temperatures",
    "cpu_clocks": "CPU Clocks",
    "cpu_power": "CPU Power",
    "gpu_clocks": "GPU Clocks",
    "gpu_vram": "GPU VRAM",
    "gpu_power": "GPU Power",
    "fans": "Fan Speeds",
    "nvme_temps": "NVMe Temps",
}
VALID_OVERLAY_MODES: tuple[str, ...] = ("compact", "expanded")
REFRESH_MODES: tuple[tuple[str, str], ...] = (
    ("auto", "Auto (Smart)"),
    ("1.0", "Fast (1.0s)"),
    ("2.0", "Balanced (2.0s)"),
    ("4.0", "Low Resource (4.0s)"),
    ("8.0", "Eco Idle (8.0s)"),
)
VALID_REFRESH_MODES: tuple[str, ...] = tuple(k for k, _ in REFRESH_MODES)
MIN_OPACITY = 0.35
MAX_OPACITY = 1.0
MIN_COMPACT_WIDTH = 260
MIN_COMPACT_HEIGHT = 104
MIN_EXPANDED_WIDTH = 310
MIN_EXPANDED_HEIGHT = 240
MAX_OVERLAY_WIDTH = 900
MAX_OVERLAY_HEIGHT = 820
DEFAULT_COMPACT_SIZE = (410, 148)
DEFAULT_EXPANDED_SIZE = (400, 520)


def clamp_int(value: object, low: int, high: int, fallback: int) -> int:
    try:
        n = int(round(float(value)))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return fallback
    return max(low, min(high, n))


def clamp_float(value: object, low: float, high: float, fallback: float) -> float:
    try:
        n = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return fallback
    if n != n:
        return fallback
    return max(low, min(high, n))


def normalize_overlay_metrics(metrics: Optional[Iterable[str]]) -> tuple[str, ...]:
    if metrics is None:
        return DEFAULT_OVERLAY_METRICS
    wanted = {str(m).strip().lower() for m in metrics}
    result = tuple(m for m in ALL_OVERLAY_METRICS if m in wanted)
    return result if result else ("cpu",)


def normalize_overlay_mode(mode: object) -> str:
    val = str(mode or "").strip().lower()
    return val if val in VALID_OVERLAY_MODES else "expanded"


def normalize_refresh_mode(mode: object) -> str:
    val = str(mode or "").strip().lower()
    return val if val in VALID_REFRESH_MODES else "auto"


def clamp_geometry_to_screen(
    x: Optional[int],
    y: Optional[int],
    width: int,
    height: int,
    screen_w: int,
    screen_h: int,
    margin: int = 24,
    min_x: int = 0,
    min_y: int = 0,
) -> tuple[int, int, int, int]:
    sw = max(400, int(screen_w))
    sh = max(300, int(screen_h))
    ox = int(min_x)
    oy = int(min_y)
    w = max(MIN_COMPACT_WIDTH, min(int(width), min(MAX_OVERLAY_WIDTH, sw - margin)))
    h = max(MIN_COMPACT_HEIGHT, min(int(height), min(MAX_OVERLAY_HEIGHT, sh - margin)))
    max_x = ox + max(0, sw - w)
    max_y = oy + max(0, sh - h)
    pos_x = max(ox, ox + sw - w - margin) if x is None else max(ox, min(int(x), max_x))
    pos_y = max(oy, oy + margin + 20) if y is None else max(oy, min(int(y), max_y))
    return (pos_x, pos_y, w, h)


@dataclass
class OverlayPreferences:
    x: Optional[int] = None
    y: Optional[int] = None
    width: int = DEFAULT_EXPANDED_SIZE[0]
    height: int = DEFAULT_EXPANDED_SIZE[1]
    compact_width: int = DEFAULT_COMPACT_SIZE[0]
    compact_height: int = DEFAULT_COMPACT_SIZE[1]
    opacity: float = 0.94
    mode: str = "expanded"
    metrics: tuple[str, ...] = DEFAULT_OVERLAY_METRICS
    always_on_top: bool = True
    refresh_mode: str = "auto"
    maximized: bool = False

    def active_size(self) -> tuple[int, int]:
        if self.mode == "compact":
            return (self.compact_width, self.compact_height)
        return (self.width, self.height)

    def set_active_size(self, width: int, height: int) -> None:
        if self.mode == "compact":
            self.compact_width = clamp_int(width, MIN_COMPACT_WIDTH, MAX_OVERLAY_WIDTH, DEFAULT_COMPACT_SIZE[0])
            self.compact_height = clamp_int(height, MIN_COMPACT_HEIGHT, MAX_OVERLAY_HEIGHT, DEFAULT_COMPACT_SIZE[1])
        else:
            self.width = clamp_int(width, MIN_EXPANDED_WIDTH, MAX_OVERLAY_WIDTH, DEFAULT_EXPANDED_SIZE[0])
            self.height = clamp_int(height, MIN_EXPANDED_HEIGHT, MAX_OVERLAY_HEIGHT, DEFAULT_EXPANDED_SIZE[1])

    def to_dict(self) -> dict:
        data = asdict(self)
        data["metrics"] = list(self.metrics)
        data["opacity"] = round(float(self.opacity), 3)
        return data

    @classmethod
    def from_dict(cls, raw: object) -> "OverlayPreferences":
        if not isinstance(raw, dict):
            return cls()
        try:
            x = int(raw["x"]) if raw.get("x") is not None else None
        except (TypeError, ValueError):
            x = None
        try:
            y = int(raw["y"]) if raw.get("y") is not None else None
        except (TypeError, ValueError):
            y = None
        raw_metrics = raw.get("metrics")
        metrics_iter = raw_metrics if isinstance(raw_metrics, (list, tuple)) else None
        return cls(
            x=x,
            y=y,
            width=clamp_int(raw.get("width"), MIN_EXPANDED_WIDTH, MAX_OVERLAY_WIDTH, DEFAULT_EXPANDED_SIZE[0]),
            height=clamp_int(raw.get("height"), MIN_EXPANDED_HEIGHT, MAX_OVERLAY_HEIGHT, DEFAULT_EXPANDED_SIZE[1]),
            compact_width=clamp_int(raw.get("compact_width"), MIN_COMPACT_WIDTH, MAX_OVERLAY_WIDTH, DEFAULT_COMPACT_SIZE[0]),
            compact_height=clamp_int(raw.get("compact_height"), MIN_COMPACT_HEIGHT, MAX_OVERLAY_HEIGHT, DEFAULT_COMPACT_SIZE[1]),
            opacity=clamp_float(raw.get("opacity"), MIN_OPACITY, MAX_OPACITY, 0.94),
            mode=normalize_overlay_mode(raw.get("mode")),
            metrics=normalize_overlay_metrics(metrics_iter),
            always_on_top=bool(raw.get("always_on_top", True)),
            refresh_mode=normalize_refresh_mode(raw.get("refresh_mode")),
            maximized=bool(raw.get("maximized", False)),
        )


class OverlayPreferencesStore:
    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path is not None else get_config_file("overlay_preferences.json")

    def load(self) -> OverlayPreferences:
        if not self.path.is_file():
            return OverlayPreferences()
        try:
            return OverlayPreferences.from_dict(json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError, ValueError):
            return OverlayPreferences()

    def save(self, prefs: OverlayPreferences) -> bool:
        return atomic_write_json(self.path, prefs.to_dict())
