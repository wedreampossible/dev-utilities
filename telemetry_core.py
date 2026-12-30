#!/usr/bin/python3
"""Hardware telemetry, process intelligence, alert engine, diagnostics, and live IPC cache for DEV UTILITIES."""
from __future__ import annotations

import atexit
from collections import defaultdict, deque
from dataclasses import asdict, dataclass, replace
import glob
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import socket
import stat
import struct
import subprocess
import threading
import time
from typing import Callable, Iterable, Optional, Sequence
import xml.etree.ElementTree as ET

import psutil

from telemetry_models import (
    UNAVAILABLE,
    AlertRecord,
    BatteryMetrics,
    CpuMetrics,
    DeepHealthAnalysis,
    DiagnosticCheckItem,
    DiskIoMetrics,
    DiskMetrics,
    FanReading,
    FreezeProfile,
    FreezeTarget,
    GpuMetrics,
    GpuProcess,
    HealthFinding,
    LatencyReading,
    MemoryMetrics,
    NetworkConnectionInfo,
    NetworkInterfaceInfo,
    NetworkMetrics,
    ProcessInfo,
    ProcessNetworkSummary,
    ProcessTreeRow,
    StorageDriveHealth,
    SwapMetrics,
    SystemDiagnosticReport,
    SystemInfo,
    SystemSnapshot,
    TemperatureReading,
    TerminationResult,
    atomic_write_json,
    clamp_float,
    clamp_int,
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
    get_config_file,
    get_runtime_dir,
)


# ============================================================================
# Hardware Sensor Catalog, RAPL Power, Thermal Throttling, Battery, GPU & SMART
# ============================================================================

_HWMON_CATALOG: tuple[tuple[str, str, str], ...] = (
    ("coretemp", "CPU", "Intel CPU Digital Thermal Sensor"),
    ("k10temp", "CPU", "AMD CPU Thermal Sensor"),
    ("zenpower", "CPU", "AMD Zen CPU Sensor"),
    ("cpu_thermal", "CPU", "CPU Thermal Zone"),
    ("x86_pkg_temp", "CPU", "x86 Package Thermal"),
    ("nvme", "Storage", "NVMe Solid-State Drive"),
    ("drivetemp", "Storage", "SATA/SCSI Drive Sensor"),
    ("acpitz", "Motherboard", "ACPI Motherboard Thermal Zone"),
    ("pch_", "Motherboard", "Intel PCH Chipset"),
    ("nct", "Motherboard", "Nuvoton Super I/O Motherboard"),
    ("it87", "Motherboard", "ITE Super I/O Motherboard"),
    ("asus", "Motherboard", "ASUS Motherboard EC"),
    ("gigabyte", "Motherboard", "Gigabyte Motherboard EC"),
    ("msi", "Motherboard", "MSI Platform EC"),
    ("thinkpad", "Motherboard", "ThinkPad Embedded Controller"),
    ("dell_smm", "Motherboard", "Dell SMM Platform"),
    ("spd5118", "Motherboard", "DDR5 Memory DIMM"),
    ("jc42", "Motherboard", "DDR Memory Thermal"),
    ("iwlwifi", "Network", "Intel Wi-Fi Adapter"),
    ("r8169", "Network", "Realtek Gigabit Ethernet"),
    ("mt79", "Network", "MediaTek Wi-Fi Adapter"),
    ("amdgpu", "GPU", "AMD GPU Sensor"),
    ("nouveau", "GPU", "NVIDIA Nouveau Sensor"),
    ("bat", "Power", "Battery Pack Sensor"),
    ("ucsi", "Power", "USB-C Power Controller"),
)


def classify_sensor_group(group: str) -> tuple[str, str]:
    """Return (subsystem_category, hardware_label) for a Linux hwmon/psutil sensor group."""
    raw = (group or "").strip()
    low = raw.lower()
    for prefix, category, friendly in _HWMON_CATALOG:
        if low == prefix or low.startswith(prefix):
            return (category, f"{friendly} ({raw})")
    if "gpu" in low or "nvidia" in low:
        return ("GPU", raw)
    if "wifi" in low or "eth" in low or "wlan" in low or "nic" in low:
        return ("Network", raw)
    if "nvme" in low or "sata" in low or "ssd" in low:
        return ("Storage", raw)
    if "cpu" in low or "core" in low:
        return ("CPU", raw)
    if "acpi" in low or "board" in low or "motherboard" in low or "pch" in low or "ec" in low:
        return ("Motherboard", raw)
    return ("Other", raw or "Hardware Sensor")


def _read_text_file(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return None


def _read_int_file(path: str) -> Optional[int]:
    txt = _read_text_file(path)
    if txt is None:
        return None
    try:
        return int(txt)
    except ValueError:
        return None


class CpuPowerReader:
    """Reads CPU package power via Linux powercap / Intel RAPL without fabricating values."""

    def __init__(self, powercap_root: str = "/sys/class/powercap") -> None:
        self._powercap_root = powercap_root
        self._prev_uj: Optional[int] = None
        self._prev_mono: Optional[float] = None
        self._max_range_uj: Optional[int] = None

    def _find_package_rapl_dir(self) -> Optional[str]:
        if not os.path.isdir(self._powercap_root):
            return None
        candidates = sorted(glob.glob(os.path.join(self._powercap_root, "intel-rapl*")))
        preferred: Optional[str] = None
        for d in candidates:
            energy_file = os.path.join(d, "energy_uj")
            if not os.path.exists(energy_file):
                continue
            name = (_read_text_file(os.path.join(d, "name")) or "").lower()
            if name.startswith("package"):
                if "mmio" not in os.path.basename(d):
                    return d
                preferred = preferred or d
            elif preferred is None:
                preferred = d
        return preferred

    def read_watts(self, now_mono: float) -> tuple[Optional[float], str]:
        """Return (power_watts, status_text)."""
        rapl_dir = self._find_package_rapl_dir()
        if rapl_dir is None:
            return (None, "Unsupported on this hardware")

        energy_path = os.path.join(rapl_dir, "energy_uj")
        max_path = os.path.join(rapl_dir, "max_energy_range_uj")
        try:
            with open(energy_path, "r", encoding="utf-8") as fh:
                energy_uj = int(fh.read().strip())
        except PermissionError:
            return (None, "Requires elevated permissions (RAPL)")
        except (OSError, ValueError):
            return (None, "RAPL sensor unreadable")

        if self._max_range_uj is None:
            self._max_range_uj = _read_int_file(max_path)

        watts: Optional[float] = None
        if self._prev_uj is not None and self._prev_mono is not None:
            dt = now_mono - self._prev_mono
            if dt > 0.05:
                delta_uj = energy_uj - self._prev_uj
                if delta_uj < 0 and self._max_range_uj:
                    delta_uj += self._max_range_uj
                if delta_uj >= 0:
                    watts = (delta_uj / 1_000_000.0) / dt

        self._prev_uj = energy_uj
        self._prev_mono = now_mono

        if watts is None:
            return (None, "Measuring…")
        return (round(watts, 2), "Intel RAPL Package")


class CpuThrottleReader:
    """Detects active and historical CPU thermal throttling from Linux sysfs counters."""

    def __init__(self, cpu_sysfs_root: str = "/sys/devices/system/cpu") -> None:
        self._root = cpu_sysfs_root
        self._prev_pkg_count: Optional[int] = None
        self._prev_core_count: Optional[int] = None

    def read(self) -> tuple[Optional[bool], Optional[int], Optional[int], Optional[int], str]:
        """Return (active, pkg_count, core_count, total_time_ms, status_label)."""
        if not os.path.isdir(self._root):
            return (None, None, None, None, "Unsupported")

        cpu_dirs = sorted(glob.glob(os.path.join(self._root, "cpu[0-9]*")))
        if not cpu_dirs:
            return (None, None, None, None, "Unsupported")

        pkg_counts: list[int] = []
        core_counts: list[int] = []
        pkg_times: list[int] = []
        core_times: list[int] = []

        for cdir in cpu_dirs:
            tdir = os.path.join(cdir, "thermal_throttle")
            if not os.path.isdir(tdir):
                continue
            pc = _read_int_file(os.path.join(tdir, "package_throttle_count"))
            cc = _read_int_file(os.path.join(tdir, "core_throttle_count"))
            pt = _read_int_file(os.path.join(tdir, "package_throttle_total_time_ms"))
            ct = _read_int_file(os.path.join(tdir, "core_throttle_total_time_ms"))
            if pc is not None:
                pkg_counts.append(pc)
            if cc is not None:
                core_counts.append(cc)
            if pt is not None:
                pkg_times.append(pt)
            if ct is not None:
                core_times.append(ct)

        if not pkg_counts and not core_counts:
            return (None, None, None, None, "Not exposed by kernel")

        pkg_total = max(pkg_counts) if pkg_counts else 0
        core_total = sum(core_counts) if core_counts else 0
        time_ms = max(pkg_times, default=0) + (sum(core_times) if not pkg_times else 0)

        active = False
        if self._prev_pkg_count is not None and pkg_total > self._prev_pkg_count:
            active = True
        if self._prev_core_count is not None and core_total > self._prev_core_count:
            active = True

        self._prev_pkg_count = pkg_total
        self._prev_core_count = core_total

        if active:
            status = "THROTTLING ACTIVE"
        elif pkg_total > 0 or core_total > 0:
            status = f"Nominal ({pkg_total} pkg / {core_total} core since boot)"
        else:
            status = "Nominal (0 events since boot)"

        return (active, pkg_total, core_total, time_ms, status)


@dataclass(frozen=True)
class BatterySysfsInfo:
    """Enriched battery health and capacity details read from /sys/class/power_supply/BAT*."""

    status: Optional[str] = None
    manufacturer: Optional[str] = None
    model_name: Optional[str] = None
    health_percent: Optional[float] = None
    cycle_count: Optional[int] = None
    voltage_v: Optional[float] = None
    power_watts: Optional[float] = None
    capacity_full_wh: Optional[float] = None
    capacity_design_wh: Optional[float] = None


def read_battery_sysfs_details(
    power_supply_root: str = "/sys/class/power_supply",
) -> BatterySysfsInfo:
    """Read extended battery health, cycle count, and Wh capacity from Linux sysfs."""
    if not os.path.isdir(power_supply_root):
        return BatterySysfsInfo()

    bat_dirs = sorted(glob.glob(os.path.join(power_supply_root, "BAT*")))
    if not bat_dirs:
        return BatterySysfsInfo()

    bdir = bat_dirs[0]
    status = _read_text_file(os.path.join(bdir, "status"))
    manufacturer = _read_text_file(os.path.join(bdir, "manufacturer"))
    model_name = _read_text_file(os.path.join(bdir, "model_name"))
    cycle_raw = _read_int_file(os.path.join(bdir, "cycle_count"))
    cycle_count = cycle_raw if cycle_raw is not None and cycle_raw >= 0 else None

    voltage_uv = _read_int_file(os.path.join(bdir, "voltage_now"))
    voltage_v = round(voltage_uv / 1_000_000.0, 2) if voltage_uv and voltage_uv > 0 else None

    power_uw = _read_int_file(os.path.join(bdir, "power_now"))
    current_ua = _read_int_file(os.path.join(bdir, "current_now"))
    power_watts: Optional[float] = None
    if power_uw is not None and power_uw >= 0:
        power_watts = round(power_uw / 1_000_000.0, 2)
    elif current_ua is not None and voltage_uv is not None and voltage_uv > 0:
        power_watts = round((abs(current_ua) * voltage_uv) / 1_000_000_000_000.0, 2)

    health_pct: Optional[float] = None
    full_wh: Optional[float] = None
    design_wh: Optional[float] = None

    energy_full = _read_int_file(os.path.join(bdir, "energy_full"))
    energy_design = _read_int_file(os.path.join(bdir, "energy_full_design"))
    if energy_full and energy_design and energy_design > 0:
        full_wh = round(energy_full / 1_000_000.0, 2)
        design_wh = round(energy_design / 1_000_000.0, 2)
        health_pct = round(min(100.0, max(0.0, (energy_full / energy_design) * 100.0)), 1)
    else:
        charge_full = _read_int_file(os.path.join(bdir, "charge_full"))
        charge_design = _read_int_file(os.path.join(bdir, "charge_full_design"))
        if charge_full and charge_design and charge_design > 0:
            health_pct = round(min(100.0, max(0.0, (charge_full / charge_design) * 100.0)), 1)
            v_nom = _read_int_file(os.path.join(bdir, "voltage_min_design")) or voltage_uv
            if v_nom and v_nom > 0:
                full_wh = round((charge_full * v_nom) / 1_000_000_000_000.0, 2)
                design_wh = round((charge_design * v_nom) / 1_000_000_000_000.0, 2)

    return BatterySysfsInfo(
        status=status,
        manufacturer=manufacturer,
        model_name=model_name,
        health_percent=health_pct,
        cycle_count=cycle_count,
        voltage_v=voltage_v,
        power_watts=power_watts,
        capacity_full_wh=full_wh,
        capacity_design_wh=design_wh,
    )


_NUM_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?)")


def _parse_unit_float(raw: Optional[str]) -> Optional[float]:
    if not raw:
        return None
    token = raw.strip()
    if not token or token.lower() in {"n/a", "[n/a]", "unknown", "not supported"}:
        return None
    m = _NUM_RE.search(token)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


@dataclass(frozen=True)
class NvidiaXmlDetails:
    """Supplemental NVIDIA GPU metrics extracted from `nvidia-smi -q -x`."""

    encoder_util: Optional[float] = None
    decoder_util: Optional[float] = None
    sm_clock_mhz: Optional[float] = None
    video_clock_mhz: Optional[float] = None
    thermal_throttling: Optional[bool] = None
    throttle_reasons: Optional[str] = None
    process_types: tuple[tuple[int, str], ...] = ()


def parse_nvidia_smi_xml(
    xml_text: str,
    pci_bus_id: Optional[str] = None,
    gpu_index: int = 0,
) -> NvidiaXmlDetails:
    """Safely parse supplemental GPU encoder/decoder/clocks/throttle data from XML."""
    if not xml_text or "<?xml" not in xml_text[:120]:
        return NvidiaXmlDetails()
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return NvidiaXmlDetails()

    gpus = root.findall("gpu")
    if not gpus:
        return NvidiaXmlDetails()

    gpu = None
    if pci_bus_id:
        want_norm = _normalize_pci_bdf(pci_bus_id)
        for cand in gpus:
            gid = cand.attrib.get("id", "")
            if want_norm and _normalize_pci_bdf(gid) == want_norm:
                gpu = cand
                break
    if gpu is None:
        idx = gpu_index if 0 <= gpu_index < len(gpus) else 0
        gpu = gpus[idx]

    util = gpu.find("utilization")
    enc_util = _parse_unit_float(util.findtext("encoder_util")) if util is not None else None
    dec_util = _parse_unit_float(util.findtext("decoder_util")) if util is not None else None

    clocks = gpu.find("clocks")
    sm_clk = _parse_unit_float(clocks.findtext("sm_clock")) if clocks is not None else None
    vid_clk = _parse_unit_float(clocks.findtext("video_clock")) if clocks is not None else None

    thermal_throttling: Optional[bool] = None
    active_reasons: list[str] = []
    throttle_el = gpu.find("clocks_throttle_reasons")
    if throttle_el is None:
        throttle_el = gpu.find("clocks_event_reasons")
    if throttle_el is not None:
        thermal_throttling = False
        for child in throttle_el:
            val = (child.text or "").strip().lower()
            if val == "active":
                tag_clean = child.tag.replace("clocks_throttle_reason_", "").replace(
                    "clocks_event_reason_", ""
                )
                if tag_clean not in ("gpu_idle", "applications_clocks_setting"):
                    active_reasons.append(tag_clean)
                if "thermal" in tag_clean:
                    thermal_throttling = True

    proc_types: list[tuple[int, str]] = []
    procs_el = gpu.find("processes")
    if procs_el is not None:
        for pinfo in procs_el.findall("process_info"):
            pid_txt = (pinfo.findtext("pid") or "").strip()
            ptype_txt = (pinfo.findtext("type") or "").strip()
            try:
                pid_val = int(pid_txt)
            except ValueError:
                continue
            if ptype_txt:
                mapped = {
                    "C": "Compute",
                    "G": "Graphics",
                    "C+G": "Compute+Graphics",
                }.get(ptype_txt, ptype_txt)
                proc_types.append((pid_val, mapped))

    return NvidiaXmlDetails(
        encoder_util=enc_util,
        decoder_util=dec_util,
        sm_clock_mhz=sm_clk,
        video_clock_mhz=vid_clk,
        thermal_throttling=thermal_throttling,
        throttle_reasons=", ".join(active_reasons) if active_reasons else None,
        process_types=tuple(proc_types),
    )


@dataclass(frozen=True)
class SmartParseResult:
    """Parsed SMART / NVMe health output from smartctl -j."""

    smart_supported: bool = False
    smart_passed: Optional[bool] = None
    smart_status: str = "Unavailable"
    permission_required: bool = False
    temperature_c: Optional[float] = None
    wear_percent: Optional[float] = None
    available_spare_percent: Optional[float] = None
    power_on_hours: Optional[int] = None
    media_errors: Optional[int] = None


def parse_smartctl_json(
    stdout_text: str, stderr_text: str, returncode: int
) -> SmartParseResult:
    """Parse `smartctl -j -a <dev>` output, detecting permission errors cleanly."""
    combined_low = f"{stdout_text or ''}\n{stderr_text or ''}".lower()
    data: Optional[dict] = None
    if stdout_text and stdout_text.strip().startswith("{"):
        try:
            parsed = json.loads(stdout_text)
            if isinstance(parsed, dict):
                data = parsed
        except json.JSONDecodeError:
            data = None

    messages: list[str] = []
    if data and isinstance(data.get("smartctl"), dict):
        for msg in data["smartctl"].get("messages") or ():
            if isinstance(msg, dict) and msg.get("string"):
                messages.append(str(msg["string"]))
    msg_blob = " ".join(messages).lower()

    if (
        "permission denied" in combined_low
        or "permission denied" in msg_blob
        or "operation not permitted" in combined_low
        or "operation not permitted" in msg_blob
        or (returncode == 2 and data is not None and "smart_status" not in data)
    ):
        return SmartParseResult(
            smart_supported=True,
            smart_passed=None,
            smart_status="Requires elevated permissions (root/disk)",
            permission_required=True,
        )

    if data is None:
        return SmartParseResult(
            smart_supported=False,
            smart_status="SMART unavailable",
        )

    smart_status_obj = data.get("smart_status")
    passed: Optional[bool] = None
    if isinstance(smart_status_obj, dict) and "passed" in smart_status_obj:
        passed = bool(smart_status_obj["passed"])

    temp_c: Optional[float] = None
    temp_obj = data.get("temperature")
    if isinstance(temp_obj, dict) and isinstance(temp_obj.get("current"), (int, float)):
        temp_c = float(temp_obj["current"])

    poh: Optional[int] = None
    poh_obj = data.get("power_on_time")
    if isinstance(poh_obj, dict) and isinstance(poh_obj.get("hours"), (int, float)):
        poh = int(poh_obj["hours"])

    wear_pct: Optional[float] = None
    avail_spare: Optional[float] = None
    media_errors: Optional[int] = None

    nvme_log = data.get("nvme_smart_health_information_log")
    if isinstance(nvme_log, dict):
        if isinstance(nvme_log.get("percentage_used"), (int, float)):
            wear_pct = float(nvme_log["percentage_used"])
        if isinstance(nvme_log.get("available_spare"), (int, float)):
            avail_spare = float(nvme_log["available_spare"])
        if isinstance(nvme_log.get("media_errors"), (int, float)):
            media_errors = int(nvme_log["media_errors"])
        if temp_c is None and isinstance(nvme_log.get("temperature"), (int, float)):
            temp_c = float(nvme_log["temperature"])
        if poh is None and isinstance(nvme_log.get("power_on_hours"), (int, float)):
            poh = int(nvme_log["power_on_hours"])

    ata_table = (
        data.get("ata_smart_attributes", {}).get("table")
        if isinstance(data.get("ata_smart_attributes"), dict)
        else None
    )
    if isinstance(ata_table, list):
        for attr in ata_table:
            if not isinstance(attr, dict):
                continue
            name = str(attr.get("name", "")).lower()
            raw_val = (
                attr.get("raw", {}).get("value")
                if isinstance(attr.get("raw"), dict)
                else None
            )
            val = attr.get("value")
            if wear_pct is None and any(
                k in name for k in ("percent_lifetime", "wear_leveling", "media_wearout")
            ):
                if isinstance(val, (int, float)) and 0 <= val <= 100:
                    wear_pct = float(100 - val)
            if (
                media_errors is None
                and "reallocated_sector" in name
                and isinstance(raw_val, (int, float))
            ):
                media_errors = int(raw_val)

    if passed is True:
        status_text = "PASSED"
    elif passed is False:
        status_text = "FAILED"
    else:
        status_text = "SMART unsupported"

    return SmartParseResult(
        smart_supported=(passed is not None or nvme_log is not None or ata_table is not None),
        smart_passed=passed,
        smart_status=status_text,
        permission_required=False,
        temperature_c=temp_c,
        wear_percent=wear_pct,
        available_spare_percent=avail_spare,
        power_on_hours=poh,
        media_errors=media_errors,
    )


def _resolve_tool(name: str, which_fn: Callable[[str], Optional[str]]) -> Optional[str]:
    found = which_fn(name)
    if found:
        return found
    for prefix in ("/usr/sbin", "/sbin", "/usr/bin", "/bin", "/usr/local/sbin", "/usr/local/bin"):
        cand = os.path.join(prefix, name)
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


class DriveHealthCollector:
    """Enumerates physical storage drives with cached SMART/NVMe health and live per-drive I/O."""

    def __init__(
        self,
        psutil_module=psutil,
        subprocess_run: Callable = subprocess.run,
        which_fn: Callable[[str], Optional[str]] = shutil.which,
        monotonic_fn: Callable[[], float] = time.monotonic,
        nvme_sysfs_root: str = "/sys/class/nvme",
        smart_cache_seconds: float = 30.0,
    ) -> None:
        self._psutil = psutil_module
        self._subprocess_run = subprocess_run
        self._which = which_fn
        self._monotonic = monotonic_fn
        self._nvme_root = nvme_sysfs_root
        self._smart_cache_seconds = smart_cache_seconds

        self._smart_cache: dict[str, tuple[float, SmartParseResult]] = {}
        self._prev_perdisk: dict[str, tuple[int, int]] = {}
        self._prev_perdisk_time: Optional[float] = None
        self._block_cache: Optional[tuple[float, list[dict]]] = None

    def _read_nvme_sysfs(self) -> dict[str, dict[str, Optional[str]]]:
        result: dict[str, dict[str, Optional[str]]] = {}
        if not os.path.isdir(self._nvme_root):
            return result
        for nvdir in sorted(glob.glob(os.path.join(self._nvme_root, "nvme[0-9]*"))):
            ctrl = os.path.basename(nvdir)
            result[ctrl] = {
                "model": _read_text_file(os.path.join(nvdir, "model")),
                "serial": _read_text_file(os.path.join(nvdir, "serial")),
                "firmware": _read_text_file(os.path.join(nvdir, "firmware_rev")),
                "state": _read_text_file(os.path.join(nvdir, "state")),
            }
        return result

    def _query_lsblk(self, now: float) -> list[dict]:
        if self._block_cache is not None and (now - self._block_cache[0]) < 15.0:
            return self._block_cache[1]
        lsblk_path = _resolve_tool("lsblk", self._which)
        if not lsblk_path:
            return []
        try:
            proc = self._subprocess_run(
                [
                    lsblk_path,
                    "-J",
                    "-b",
                    "-o",
                    "NAME,KNAME,TYPE,SIZE,MODEL,SERIAL,TRAN,ROTA,MOUNTPOINT,FSTYPE",
                ],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
            if proc.returncode != 0 or not proc.stdout:
                return []
            parsed = json.loads(proc.stdout)
            devs = parsed.get("blockdevices", []) if isinstance(parsed, dict) else []
            physical = [
                d
                for d in devs
                if isinstance(d, dict)
                and d.get("type") == "disk"
                and not str(d.get("name", "")).startswith(("loop", "ram", "zram", "sr"))
            ]
            self._block_cache = (now, physical)
            return physical
        except Exception:
            return []

    def _query_smart(self, device: str, now: float) -> SmartParseResult:
        cached = self._smart_cache.get(device)
        if cached is not None and (now - cached[0]) < self._smart_cache_seconds:
            return cached[1]

        smartctl_path = _resolve_tool("smartctl", self._which)
        if not smartctl_path:
            res = SmartParseResult(smart_supported=False, smart_status="smartctl not installed")
            self._smart_cache[device] = (now, res)
            return res

        try:
            proc = self._subprocess_run(
                [smartctl_path, "-j", "-a", device],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
            res = parse_smartctl_json(proc.stdout or "", proc.stderr or "", proc.returncode)
            ro_helper = "/usr/local/libexec/dev-utilities-smartctl-ro"
            sudo_path = _resolve_tool("sudo", self._which)
            if res.permission_required and sudo_path and os.path.isfile(ro_helper):
                proc2 = self._subprocess_run(
                    [sudo_path, "-n", ro_helper, device],
                    capture_output=True,
                    text=True,
                    timeout=4,
                    check=False,
                )
                res2 = parse_smartctl_json(proc2.stdout or "", proc2.stderr or "", proc2.returncode)
                if not res2.permission_required and res2.smart_supported:
                    res = res2
        except subprocess.TimeoutExpired:
            res = SmartParseResult(smart_supported=True, smart_status="SMART query timed out")
        except OSError as exc:
            res = SmartParseResult(smart_supported=False, smart_status=f"SMART error: {exc}")

        self._smart_cache[device] = (now, res)
        return res

    def _compute_perdisk_rates(
        self, now: float
    ) -> dict[str, tuple[Optional[float], Optional[float]]]:
        rates: dict[str, tuple[Optional[float], Optional[float]]] = {}
        try:
            counters = self._psutil.disk_io_counters(perdisk=True)
        except Exception:
            return rates
        if not isinstance(counters, dict) or not counters:
            return rates

        dt = (now - self._prev_perdisk_time) if self._prev_perdisk_time is not None else 0.0
        new_map: dict[str, tuple[int, int]] = {}
        for dev_name, cnt in counters.items():
            rb = int(cnt.read_bytes)
            wb = int(cnt.write_bytes)
            new_map[dev_name] = (rb, wb)
            if dev_name in self._prev_perdisk and dt > 0.05:
                prb, pwb = self._prev_perdisk[dev_name]
                r_rate = (rb - prb) / dt if rb >= prb else None
                w_rate = (wb - pwb) / dt if wb >= pwb else None
                rates[dev_name] = (r_rate, w_rate)
            else:
                rates[dev_name] = (None, None)

        self._prev_perdisk = new_map
        self._prev_perdisk_time = now
        return rates

    def _collect_mountpoints(
        self, block_dev: dict, disks: tuple[DiskMetrics, ...]
    ) -> tuple[str, ...]:
        mounts: list[str] = []
        name = str(block_dev.get("name") or "")
        if block_dev.get("mountpoint"):
            mounts.append(str(block_dev["mountpoint"]))
        for child in block_dev.get("children") or ():
            if isinstance(child, dict) and child.get("mountpoint"):
                mounts.append(str(child["mountpoint"]))
        if not mounts and name:
            prefix = f"/dev/{name}"
            for d in disks:
                if d.device.startswith(prefix):
                    mounts.append(d.mountpoint)
        return tuple(dict.fromkeys(mounts))

    def collect(
        self,
        temperatures: tuple[TemperatureReading, ...],
        disks: tuple[DiskMetrics, ...],
    ) -> tuple[StorageDriveHealth, ...]:
        """Collect physical storage drives with NVMe/SMART health and live I/O."""
        now = self._monotonic()
        nvme_info = self._read_nvme_sysfs()
        block_devs = self._query_lsblk(now)
        perdisk_rates = self._compute_perdisk_rates(now)

        nvme_temps = [
            t.current_c
            for t in temperatures
            if t.group.lower().startswith("nvme") and "composite" in t.label.lower()
        ]
        if not nvme_temps:
            nvme_temps = [t.current_c for t in temperatures if t.group.lower().startswith("nvme")]

        drives: list[StorageDriveHealth] = []
        nvme_temp_idx = 0

        for bdev in block_devs:
            name = str(bdev.get("name") or bdev.get("kname") or "").strip()
            if not name:
                continue
            device = f"/dev/{name}"
            tran_raw = str(bdev.get("tran") or "").strip().lower()
            rota = bool(bdev.get("rota"))

            is_nvme = name.startswith("nvme") or tran_raw == "nvme"
            if is_nvme:
                transport = "NVMe"
                media_type = "NVMe SSD"
            elif tran_raw:
                transport = tran_raw.upper()
                media_type = "HDD" if rota else "SSD"
            else:
                transport = "SATA/Block"
                media_type = "HDD" if rota else "SSD"

            ctrl_name = re.sub(r"n\d+$", "", name) if is_nvme else ""
            sys_nv = nvme_info.get(ctrl_name, {})

            model = str(bdev.get("model") or "").strip() or sys_nv.get("model") or None
            serial = str(bdev.get("serial") or "").strip() or sys_nv.get("serial") or None
            firmware = sys_nv.get("firmware")
            size_raw = bdev.get("size")
            try:
                size_bytes = int(size_raw) if size_raw is not None else None
            except (TypeError, ValueError):
                size_bytes = None

            smart = self._query_smart(device, now)
            temp_c = smart.temperature_c
            if temp_c is None and is_nvme and nvme_temp_idx < len(nvme_temps):
                temp_c = nvme_temps[nvme_temp_idx]
                nvme_temp_idx += 1

            r_rate, w_rate = perdisk_rates.get(name, (None, None))
            mounts = self._collect_mountpoints(bdev, disks)

            drives.append(
                StorageDriveHealth(
                    name=name,
                    device=device,
                    model=model,
                    serial=serial,
                    firmware=firmware,
                    transport=transport,
                    media_type=media_type,
                    size_bytes=size_bytes,
                    temperature_c=temp_c,
                    smart_supported=smart.smart_supported,
                    smart_passed=smart.smart_passed,
                    smart_status=smart.smart_status,
                    permission_required=smart.permission_required,
                    wear_percent=smart.wear_percent,
                    available_spare_percent=smart.available_spare_percent,
                    power_on_hours=smart.power_on_hours,
                    media_errors=smart.media_errors,
                    read_bytes_per_sec=r_rate,
                    write_bytes_per_sec=w_rate,
                    mountpoints=mounts,
                )
            )

        return tuple(drives)


# ============================================================================
# Network Latency, Socket Mapping & Process Hierarchy Intelligence
# ============================================================================

_PING_RTT_RE = re.compile(r"time[=<]\s*([0-9]+(?:\.[0-9]+)?)\s*ms", re.IGNORECASE)


def detect_default_gateway_ip(proc_route_path: str = "/proc/net/route") -> Optional[str]:
    """Read the default IPv4 gateway from Linux /proc/net/route (local LAN only)."""
    try:
        with open(proc_route_path, "r", encoding="utf-8") as fh:
            next(fh, None)
            for line in fh:
                parts = line.strip().split()
                if len(parts) < 4:
                    continue
                dest_hex, gw_hex, flags_hex = parts[1], parts[2], parts[3]
                if dest_hex != "00000000":
                    continue
                try:
                    flags = int(flags_hex, 16)
                    if not (flags & 0x2):
                        continue
                    gw_int = int(gw_hex, 16)
                    return socket.inet_ntoa(struct.pack("<L", gw_int))
                except (ValueError, OSError):
                    continue
    except OSError:
        return None
    return None


def probe_network_latency(
    target: Optional[str] = None,
    *,
    subprocess_run: Callable = subprocess.run,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
    time_fn: Callable[[], float] = time.time,
    proc_route_path: str = "/proc/net/route",
) -> LatencyReading:
    """Measure real ICMP RTT (ms) to the local default gateway without fabricating values."""
    now = time_fn()
    host = (target or "").strip() or detect_default_gateway_ip(proc_route_path)
    if not host:
        return LatencyReading(target="No default gateway", rtt_ms=None, status="Offline", measured_at=now)

    ping_bin = which_fn("ping")
    if not ping_bin:
        return LatencyReading(target=host, rtt_ms=None, status="ping unavailable", measured_at=now)

    try:
        proc = subprocess_run(
            [ping_bin, "-n", "-c", "1", "-W", "1", host],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        out = f"{proc.stdout or ''}\n{proc.stderr or ''}"
        match = _PING_RTT_RE.search(out)
        if proc.returncode == 0 and match:
            rtt = round(float(match.group(1)), 2)
            return LatencyReading(target=host, rtt_ms=rtt, status="OK", measured_at=now)
        return LatencyReading(target=host, rtt_ms=None, status="Unreachable", measured_at=now)
    except subprocess.TimeoutExpired:
        return LatencyReading(target=host, rtt_ms=None, status="Timeout", measured_at=now)
    except OSError:
        return LatencyReading(target=host, rtt_ms=None, status="Unavailable", measured_at=now)


class ProcessHistoryTracker:
    """Thread-safe rolling CPU% and RAM% history per active PID."""

    def __init__(self, max_points: int = 40) -> None:
        self._max_points = max(10, int(max_points))
        self._lock = threading.Lock()
        self._cpu: dict[int, deque[float]] = {}
        self._mem: dict[int, deque[float]] = {}

    def record(self, processes: list[ProcessInfo]) -> None:
        live_pids: set[int] = set()
        with self._lock:
            for proc in processes:
                pid = proc.pid
                live_pids.add(pid)
                if pid not in self._cpu:
                    self._cpu[pid] = deque(maxlen=self._max_points)
                    self._mem[pid] = deque(maxlen=self._max_points)
                self._cpu[pid].append(proc.cpu_percent)
                self._mem[pid].append(proc.memory_percent)

            stale = [pid for pid in self._cpu if pid not in live_pids]
            for pid in stale:
                del self._cpu[pid]
                self._mem.pop(pid, None)

    def get_history(self, pid: int) -> tuple[list[float], list[float]]:
        """Return (cpu_series, mem_series) copies for the requested PID."""
        with self._lock:
            cpu_buf = self._cpu.get(pid)
            mem_buf = self._mem.get(pid)
            return (list(cpu_buf) if cpu_buf else [], list(mem_buf) if mem_buf else [])


def build_process_tree(
    processes: list[ProcessInfo],
    sort_by: str = "cpu_percent",
    descending: bool = True,
) -> list[ProcessTreeRow]:
    """Order processes hierarchically by parent -> child relationships using ProcessTreeRow."""
    by_pid = {p.pid: p for p in processes}
    children_map: dict[int, list[ProcessInfo]] = defaultdict(list)
    roots: list[ProcessInfo] = []

    for proc in processes:
        if proc.ppid in by_pid and proc.ppid != proc.pid:
            children_map[proc.ppid].append(proc)
        else:
            roots.append(proc)

    key_map = {
        "pid": lambda p: p.pid,
        "name": lambda p: p.name.lower(),
        "username": lambda p: p.username.lower(),
        "status": lambda p: p.status.lower(),
        "cpu_percent": lambda p: p.cpu_percent,
        "memory_percent": lambda p: p.memory_percent,
        "memory_rss_bytes": lambda p: p.memory_rss_bytes,
        "io_read_bytes_per_sec": lambda p: p.io_read_bytes_per_sec if p.io_read_bytes_per_sec is not None else -1.0,
        "io_write_bytes_per_sec": lambda p: p.io_write_bytes_per_sec if p.io_write_bytes_per_sec is not None else -1.0,
        "net_connections": lambda p: p.net_connections,
    }
    sort_key = key_map.get(sort_by, key_map["cpu_percent"])

    rows: list[ProcessTreeRow] = []
    visited: set[int] = set()

    def walk(node: ProcessInfo, depth: int) -> None:
        if node.pid in visited:
            return
        visited.add(node.pid)
        kids = sorted(children_map.get(node.pid, []), key=sort_key, reverse=descending)
        rows.append(ProcessTreeRow(process=node, depth=depth, child_count=len(kids)))
        for kid in kids:
            walk(kid, depth + 1)

    for root in sorted(roots, key=sort_key, reverse=descending):
        walk(root, 0)

    if len(visited) < len(processes):
        for proc in sorted(processes, key=sort_key, reverse=descending):
            if proc.pid not in visited:
                walk(proc, 0)

    return rows


def _format_addr(addr) -> str:
    if not addr:
        return "—"
    ip = getattr(addr, "ip", None)
    port = getattr(addr, "port", None)
    if ip is None:
        return "—"
    if ":" in str(ip) and not str(ip).startswith("["):
        return f"[{ip}]:{port}" if port is not None else str(ip)
    return f"{ip}:{port}" if port is not None else str(ip)


def collect_network_connections(
    psutil_module=psutil,
    pid_name_lookup: Optional[dict[int, str]] = None,
    max_connections: int = 250,
) -> tuple[tuple[NetworkConnectionInfo, ...], tuple[ProcessNetworkSummary, ...], Optional[str]]:
    """Collect active TCP/UDP connections and aggregate per-process socket counts."""
    if not hasattr(psutil_module, "net_connections"):
        return ((), (), "Network connection listing unsupported on this platform")

    permission_note: Optional[str] = None
    try:
        raw_conns = psutil_module.net_connections(kind="inet")
    except Exception as exc:
        if exc.__class__.__name__ in ("AccessDenied", "PermissionError"):
            return ((), (), "Active connections require elevated permissions")
        return ((), (), None)

    if not raw_conns:
        return ((), (), "Per-process packet byte rates require root/eBPF; showing active sockets")

    name_cache: dict[int, str] = dict(pid_name_lookup) if pid_name_lookup else {}
    hidden_pid_count = 0
    conn_rows: list[NetworkConnectionInfo] = []
    proc_buckets: dict[int, dict] = {}

    for conn in raw_conns:
        sock_type = getattr(conn, "type", None)
        proto = "TCP" if sock_type == socket.SOCK_STREAM else ("UDP" if sock_type == socket.SOCK_DGRAM else "INET")
        laddr = _format_addr(getattr(conn, "laddr", None))
        raddr = _format_addr(getattr(conn, "raddr", None))
        status_raw = str(getattr(conn, "status", "") or "")
        status = status_raw if (status_raw and status_raw != "NONE") else ("UDP" if proto == "UDP" else "—")
        pid = getattr(conn, "pid", None)

        proc_name = "—"
        if pid is None:
            hidden_pid_count += 1
        else:
            if pid not in name_cache:
                try:
                    name_cache[pid] = str(psutil_module.Process(pid).name())
                except Exception:
                    name_cache[pid] = f"PID {pid}"
            proc_name = name_cache[pid]

            bucket = proc_buckets.setdefault(
                pid,
                {
                    "name": proc_name,
                    "total": 0,
                    "established": 0,
                    "listen": 0,
                    "sample_remote": None,
                },
            )
            bucket["total"] += 1
            if status == "ESTABLISHED":
                bucket["established"] += 1
            elif status == "LISTEN":
                bucket["listen"] += 1
            if raddr != "—" and bucket["sample_remote"] is None:
                bucket["sample_remote"] = raddr

        conn_rows.append(
            NetworkConnectionInfo(
                protocol=proto,
                local_addr=laddr,
                remote_addr=raddr,
                status=status,
                pid=pid,
                process_name=proc_name,
            )
        )

    status_rank = {"ESTABLISHED": 0, "SYN_SENT": 1, "LISTEN": 2, "CLOSE_WAIT": 3, "TIME_WAIT": 4}
    conn_rows.sort(
        key=lambda c: (
            status_rank.get(c.status, 9),
            0 if c.pid is not None else 1,
            c.process_name.lower(),
            c.local_addr,
        )
    )

    proc_summaries = [
        ProcessNetworkSummary(
            pid=pid,
            process_name=info["name"],
            total_sockets=info["total"],
            established_count=info["established"],
            listen_count=info["listen"],
            sample_remote=info["sample_remote"],
        )
        for pid, info in proc_buckets.items()
    ]
    proc_summaries.sort(key=lambda s: (-s.established_count, -s.total_sockets, s.process_name.lower()))

    if hidden_pid_count > 0:
        permission_note = (
            f"{hidden_pid_count} system socket(s) belong to other users "
            "(elevated permissions required for PID); per-process byte throughput requires root/eBPF"
        )
    else:
        permission_note = "Showing live per-process active sockets (packet-level byte counters require root/eBPF)"

    return (
        tuple(conn_rows[:max_connections]),
        tuple(proc_summaries),
        permission_note,
    )


# ============================================================================
# Core System Metrics Collector & Process Management
# ============================================================================

VIRTUAL_FSTYPES = frozenset(
    {
        "autofs",
        "binfmt_misc",
        "bpf",
        "cgroup",
        "cgroup2",
        "configfs",
        "debugfs",
        "devpts",
        "devtmpfs",
        "efivarfs",
        "fusectl",
        "hugetlbfs",
        "mqueue",
        "nsfs",
        "overlay",
        "proc",
        "pstore",
        "ramfs",
        "rpc_pipefs",
        "securityfs",
        "selinuxfs",
        "squashfs",
        "sysfs",
        "tmpfs",
        "tracefs",
    }
)

CPU_TEMP_PRIORITY = (
    "coretemp",
    "k10temp",
    "zenpower",
    "cpu_thermal",
    "soc_thermal",
    "x86_pkg_temp",
    "acpitz",
)

NVIDIA_GPU_QUERY_FIELDS = (
    "name",
    "driver_version",
    "pstate",
    "pci.bus_id",
    "utilization.gpu",
    "utilization.memory",
    "memory.used",
    "memory.total",
    "temperature.gpu",
    "power.draw",
    "enforced.power.limit",
    "power.default_limit",
    "clocks.gr",
    "clocks.mem",
    "fan.speed",
    "compute_cap",
)

_CUDA_VERSION_RE = re.compile(r"CUDA(?: UMD)? Version:\s*([0-9]+(?:\.[0-9]+)*)")


def _parse_optional_float(raw: str) -> Optional[float]:
    if raw is None:
        return None
    token = raw.strip()
    if not token:
        return None
    lower = token.lower()
    if lower in {"n/a", "[n/a]", "unknown", "[unknown]", "not supported", "[not supported]", "-"}:
        return None
    try:
        return float(token)
    except ValueError:
        return None


def _parse_optional_str(raw: str) -> Optional[str]:
    if raw is None:
        return None
    token = raw.strip()
    if not token:
        return None
    lower = token.lower()
    if lower in {"n/a", "[n/a]", "unknown", "[unknown]", "not supported", "[not supported]"}:
        return None
    return token


def _read_os_pretty_name() -> str:
    try:
        with open("/etc/os-release", "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("PRETTY_NAME="):
                    value = line.split("=", 1)[1].strip().strip('"').strip("'")
                    if value:
                        return value
    except OSError:
        pass
    system = platform.system()
    release = platform.release()
    return f"{system} {release}".strip() or "Linux"


def _read_cpu_model() -> Optional[str]:
    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.lower().startswith("model name"):
                    parts = line.split(":", 1)
                    if len(parts) == 2 and parts[1].strip():
                        return parts[1].strip()
    except OSError:
        pass
    proc = platform.processor()
    return proc.strip() if proc and proc.strip() else None


def _read_desktop_env() -> Optional[str]:
    for env_var in ("XDG_CURRENT_DESKTOP", "DESKTOP_SESSION"):
        value = os.environ.get(env_var, "").strip()
        if value:
            return value
    return None


def calculate_uptime_seconds(boot_time: float, now: Optional[float] = None) -> float:
    """Calculate elapsed uptime seconds, clamped safely to >= 0."""
    current = time.time() if now is None else now
    return max(0.0, float(current) - float(boot_time))


def _resolve_nvidia_smi_path(
    which_fn: Callable[[str], Optional[str]] = shutil.which,
) -> Optional[str]:
    found = which_fn("nvidia-smi")
    if found:
        return found
    for candidate in (
        "/usr/bin/nvidia-smi",
        "/bin/nvidia-smi",
        "/usr/local/bin/nvidia-smi",
        "/opt/bin/nvidia-smi",
        "/run/current-system/sw/bin/nvidia-smi",
    ):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


_PCI_BDF_RE = re.compile(r"(?:([0-9a-fA-F]{4,8}):)?([0-9a-fA-F]{2}):([0-9a-fA-F]{2})\.([0-7])")


def _normalize_pci_bdf(raw_bdf: Optional[str]) -> Optional[str]:
    """Normalize a PCI bus ID (including NVIDIA 8-hex-digit domains) to '0000:bb:dd.f'."""
    if not raw_bdf:
        return None
    m = _PCI_BDF_RE.search(raw_bdf.strip())
    if not m:
        return None
    dom = (m.group(1) or "0000")[-4:].lower()
    return f"{dom}:{m.group(2).lower()}:{m.group(3).lower()}.{m.group(4)}"


def is_pci_device_external(
    raw_bdf: Optional[str],
    pci_sysfs_root: str = "/sys/bus/pci/devices",
) -> bool:
    """Detect whether a PCI GPU is connected externally (Thunderbolt / USB4 / OCuLink hotplug eGPU)."""
    bdf = _normalize_pci_bdf(raw_bdf)
    if not bdf:
        return False
    dev_link = os.path.join(pci_sysfs_root, bdf)
    if not os.path.exists(dev_link):
        return False
    try:
        real_path = os.path.realpath(dev_link)
    except OSError:
        return False
    low_path = real_path.lower()
    if "thunderbolt" in low_path or "usb4" in low_path:
        return True

    cur = real_path
    while cur.startswith("/sys/devices") and cur != "/sys/devices":
        rem = (_read_text_file(os.path.join(cur, "removable")) or "").lower()
        if rem in ("1", "removable"):
            return True
        ext = (_read_text_file(os.path.join(cur, "external_facing")) or "").lower()
        if ext == "1":
            return True
        untr = (_read_text_file(os.path.join(cur, "untrusted")) or "").lower()
        if untr == "1":
            return True
        cur = os.path.dirname(cur)
    return False


def _clean_pci_gpu_name(raw_line: str, vendor: str) -> str:
    """Clean an lspci line into a concise human-readable GPU model string."""
    txt = raw_line.strip()
    if ": " in txt:
        txt = txt.split(": ", 1)[1].strip()
    txt = re.sub(r"\s*\(rev\s+[0-9a-fA-F]+\)\s*$", "", txt)
    txt = txt.replace("Advanced Micro Devices, Inc. [AMD/ATI]", "AMD")
    txt = txt.replace("Advanced Micro Devices, Inc.", "AMD")
    txt = txt.replace("Intel Corporation", "Intel")
    txt = txt.replace("NVIDIA Corporation", "NVIDIA")
    txt = re.sub(r"\s+", " ", txt).strip()
    if txt:
        return txt
    return {
        "nvidia": "NVIDIA Graphics",
        "amd": "AMD Radeon Graphics",
        "intel": "Intel Graphics",
    }.get(vendor, "Graphics Accelerator")


def _parse_dpm_active_clock_mhz(path: str) -> Optional[float]:
    """Parse active '*' frequency from AMD pp_dpm_sclk / pp_dpm_mclk sysfs files."""
    txt = _read_text_file(path)
    if not txt:
        return None
    for line in txt.splitlines():
        if "*" in line:
            m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*mhz", line, re.I)
            if m:
                try:
                    return float(m.group(1))
                except ValueError:
                    pass
    return None


def filter_and_sort_processes(
    processes: list[ProcessInfo],
    search_query: str = "",
    sort_by: str = "cpu_percent",
    descending: bool = True,
    status_filter: str = "All",
) -> list[ProcessInfo]:
    """Filter processes by search term/status/category and sort."""
    query = search_query.strip().lower()
    status_norm = status_filter.strip().lower()

    result: list[ProcessInfo] = []
    for proc in processes:
        if status_norm and status_norm != "all":
            if status_norm == "high load":
                if not proc.high_resource:
                    continue
            elif status_norm == "unresponsive":
                if not proc.unresponsive:
                    continue
            elif status_norm == "with network":
                if proc.net_connections <= 0:
                    continue
            elif proc.status.lower() != status_norm:
                continue
        if query:
            haystack = (
                f"{proc.pid} {proc.ppid} {proc.name} {proc.username} {proc.status} {proc.cmdline}"
            ).lower()
            if query not in haystack:
                continue
        result.append(proc)

    key_map = {
        "pid": lambda p: p.pid,
        "ppid": lambda p: p.ppid,
        "name": lambda p: p.name.lower(),
        "username": lambda p: p.username.lower(),
        "status": lambda p: p.status.lower(),
        "cpu_percent": lambda p: p.cpu_percent,
        "memory_percent": lambda p: p.memory_percent,
        "memory_rss_bytes": lambda p: p.memory_rss_bytes,
        "io_read_bytes_per_sec": lambda p: p.io_read_bytes_per_sec if p.io_read_bytes_per_sec is not None else -1.0,
        "io_write_bytes_per_sec": lambda p: p.io_write_bytes_per_sec if p.io_write_bytes_per_sec is not None else -1.0,
        "num_threads": lambda p: p.num_threads if p.num_threads is not None else -1,
        "net_connections": lambda p: p.net_connections,
    }
    sort_key = key_map.get(sort_by, key_map["cpu_percent"])
    result.sort(key=sort_key, reverse=descending)
    return result


def get_signal_number(force: bool = False) -> int:
    """Return the POSIX signal number corresponding to terminate/kill."""
    return signal.SIGKILL if force else signal.SIGTERM


class SystemMonitor:
    """Thread-safe collector for Linux hardware, OS, GPU, storage, network, and process metrics."""

    def __init__(
        self,
        psutil_module=psutil,
        platform_module=platform,
        subprocess_run: Callable = subprocess.run,
        which_fn: Callable[[str], Optional[str]] = shutil.which,
        time_fn: Callable[[], float] = time.time,
        monotonic_fn: Callable[[], float] = time.monotonic,
        power_reader: Optional[CpuPowerReader] = None,
        throttle_reader: Optional[CpuThrottleReader] = None,
        drive_collector: Optional[DriveHealthCollector] = None,
    ) -> None:
        self._psutil = psutil_module
        self._platform = platform_module
        self._subprocess_run = subprocess_run
        self._which = which_fn
        self._time = time_fn
        self._monotonic = monotonic_fn
        self._power_reader = power_reader if power_reader is not None else CpuPowerReader()
        self._throttle_reader = (
            throttle_reader if throttle_reader is not None else CpuThrottleReader()
        )
        self._drive_collector = (
            drive_collector
            if drive_collector is not None
            else DriveHealthCollector(
                psutil_module=psutil_module,
                subprocess_run=subprocess_run,
                which_fn=which_fn,
                monotonic_fn=monotonic_fn,
            )
        )

        self._cpu_model: Optional[str] = None
        self._os_name: Optional[str] = None
        self._desktop_env: Optional[str] = None
        self._boot_time: Optional[float] = None
        self._cuda_version_cache: Optional[str] = None
        self._cuda_checked: bool = False
        self._static_initialized: bool = False

        self._prev_net_counters = None
        self._prev_net_time: Optional[float] = None
        self._prev_disk_counters = None
        self._prev_disk_time: Optional[float] = None
        self._cpu_primed: bool = False

        self._gpu_xml_cache: tuple[float, str] = (0.0, "")
        self._drm_rc6_prev: dict[str, tuple[float, int]] = {}
        self._drm_energy_prev: dict[str, tuple[float, int]] = {}
        self._pci_gpu_cache: dict[str, tuple[Optional[str], bool]] = {}
        self._drm_sysfs_root: str = "/sys/class/drm"
        self._pci_sysfs_root: str = "/sys/bus/pci/devices"
        self._net_conn_cache: tuple = (0.0, (), (), None)
        self._net_latency_cache: tuple = (0.0, None)
        self._pid_socket_counts: dict[int, int] = {}
        self._pid_name_cache: dict[int, str] = {}
        self._prev_proc_io: dict[int, tuple[float, int, int]] = {}
        self._disk_sleep_streaks: dict[int, int] = {}

    def prime(self) -> None:
        """Prime non-blocking psutil delta counters before the first snapshot."""
        self._ensure_static_info()
        try:
            self._psutil.cpu_percent(interval=None)
            self._psutil.cpu_percent(interval=None, percpu=True)
            self._cpu_primed = True
        except Exception:
            pass
        try:
            self._prev_net_counters = self._psutil.net_io_counters()
            self._prev_net_time = self._monotonic()
        except Exception:
            pass
        try:
            self._prev_disk_counters = self._psutil.disk_io_counters()
            self._prev_disk_time = self._monotonic()
        except Exception:
            pass
        try:
            self._power_reader.read_watts(self._monotonic())
        except Exception:
            pass
        try:
            self._prime_drm_gpu_counters()
        except Exception:
            pass

    def _ensure_static_info(self) -> None:
        if self._static_initialized:
            return
        self._cpu_model = _read_cpu_model()
        self._os_name = _read_os_pretty_name()
        self._desktop_env = _read_desktop_env()
        try:
            self._boot_time = float(self._psutil.boot_time())
        except Exception:
            self._boot_time = None
        self._static_initialized = True

    def collect_temperatures(self) -> tuple[TemperatureReading, ...]:
        """Collect all readable hardware temperature sensors."""
        if not hasattr(self._psutil, "sensors_temperatures"):
            return ()
        try:
            raw = self._psutil.sensors_temperatures()
        except Exception:
            return ()
        if not raw:
            return ()

        readings: list[TemperatureReading] = []
        for group, entries in raw.items():
            for idx, entry in enumerate(entries or ()):
                current = getattr(entry, "current", None)
                if current is None:
                    continue
                try:
                    current_f = float(current)
                except (TypeError, ValueError):
                    continue
                if current_f < -50.0 or current_f > 200.0:
                    continue
                raw_label = getattr(entry, "label", "") or ""
                label = raw_label.strip() if raw_label.strip() else f"Sensor {idx + 1}"
                high = getattr(entry, "high", None)
                critical = getattr(entry, "critical", None)
                high_f = (
                    float(high)
                    if isinstance(high, (int, float)) and 0 < high < 250
                    else None
                )
                crit_f = (
                    float(critical)
                    if isinstance(critical, (int, float)) and 0 < critical < 250
                    else None
                )
                category, hw_label = classify_sensor_group(group)
                readings.append(
                    TemperatureReading(
                        group=group,
                        label=label,
                        current_c=current_f,
                        high_c=high_f,
                        critical_c=crit_f,
                        category=category,
                        hardware_label=hw_label,
                    )
                )
        return tuple(readings)

    def _select_cpu_temperature(
        self, temperatures: tuple[TemperatureReading, ...]
    ) -> tuple[Optional[float], Optional[str]]:
        if not temperatures:
            return (None, None)

        for preferred_group in CPU_TEMP_PRIORITY:
            matches = [t for t in temperatures if t.group.lower() == preferred_group]
            if not matches:
                continue
            for t in matches:
                low = t.label.lower()
                if any(k in low for k in ("package", "tctl", "tdie", "cpu")):
                    return (t.current_c, f"{t.group} · {t.label}")
            return (matches[0].current_c, f"{matches[0].group} · {matches[0].label}")

        return (None, None)

    def collect_fans(self) -> tuple[FanReading, ...]:
        """Collect all readable fan speed sensors."""
        if not hasattr(self._psutil, "sensors_fans"):
            return ()
        try:
            raw = self._psutil.sensors_fans()
        except Exception:
            return ()
        if not raw:
            return ()

        fans: list[FanReading] = []
        for group, entries in raw.items():
            for idx, entry in enumerate(entries or ()):
                rpm = getattr(entry, "current", None)
                if rpm is None:
                    continue
                try:
                    rpm_int = int(rpm)
                except (TypeError, ValueError):
                    continue
                raw_label = getattr(entry, "label", "") or ""
                label = raw_label.strip() if raw_label.strip() else f"Fan {idx + 1}"
                _cat, hw_label = classify_sensor_group(group)
                fans.append(FanReading(group=group, label=label, rpm=rpm_int, hardware_label=hw_label))
        return tuple(fans)

    def collect_cpu(
        self, temperatures: Optional[tuple[TemperatureReading, ...]] = None
    ) -> CpuMetrics:
        """Collect non-blocking CPU utilization, topology, frequency, load, power, and temp."""
        self._ensure_static_info()
        if not self._cpu_primed:
            try:
                self._psutil.cpu_percent(interval=None)
                self._psutil.cpu_percent(interval=None, percpu=True)
                self._cpu_primed = True
            except Exception:
                pass

        percent: Optional[float] = None
        try:
            percent = float(self._psutil.cpu_percent(interval=None))
        except Exception:
            percent = None

        per_core: tuple[float, ...] = ()
        try:
            vals = self._psutil.cpu_percent(interval=None, percpu=True)
            per_core = tuple(float(v) for v in vals)
        except Exception:
            per_core = ()

        freq_cur = freq_min = freq_max = None
        per_core_freq: tuple[float, ...] = ()
        try:
            freq = self._psutil.cpu_freq()
            if freq is not None:
                freq_cur = float(freq.current) if freq.current is not None else None
                freq_min = float(freq.min) if freq.min else None
                freq_max = float(freq.max) if freq.max else None
        except Exception:
            pass
        try:
            pfreqs = self._psutil.cpu_freq(percpu=True)
            if isinstance(pfreqs, (list, tuple)) and pfreqs:
                vals = [float(f.current) for f in pfreqs if getattr(f, "current", None) is not None]
                if vals:
                    per_core_freq = tuple(vals)
        except Exception:
            per_core_freq = ()

        phys = logi = None
        try:
            phys = self._psutil.cpu_count(logical=False)
            logi = self._psutil.cpu_count(logical=True)
        except Exception:
            pass

        load_avg: Optional[tuple[float, float, float]] = None
        try:
            if hasattr(os, "getloadavg"):
                la = os.getloadavg()
                load_avg = (float(la[0]), float(la[1]), float(la[2]))
        except OSError:
            load_avg = None

        if temperatures is None:
            temperatures = self.collect_temperatures()
        temp_c, temp_source = self._select_cpu_temperature(temperatures)

        power_watts: Optional[float] = None
        power_status: Optional[str] = None
        try:
            power_watts, power_status = self._power_reader.read_watts(self._monotonic())
        except Exception:
            power_watts, power_status = None, "Unavailable"

        t_active = t_pkg = t_core = t_ms = None
        t_status: Optional[str] = None
        try:
            t_active, t_pkg, t_core, t_ms, t_status = self._throttle_reader.read()
        except Exception:
            t_status = "Unavailable"

        return CpuMetrics(
            percent=percent,
            per_core=per_core,
            per_core_freq_mhz=per_core_freq,
            freq_current_mhz=freq_cur,
            freq_min_mhz=freq_min,
            freq_max_mhz=freq_max,
            physical_cores=phys,
            logical_cores=logi,
            load_avg=load_avg,
            temperature_c=temp_c,
            temperature_source=temp_source,
            model_name=self._cpu_model,
            power_watts=power_watts,
            power_status=power_status,
            throttling_active=t_active,
            throttle_count_package=t_pkg,
            throttle_count_core=t_core,
            throttle_time_ms=t_ms,
            throttle_status=t_status,
        )

    def collect_memory(self) -> Optional[MemoryMetrics]:
        """Collect virtual memory (RAM) telemetry."""
        try:
            vm = self._psutil.virtual_memory()
        except Exception:
            return None
        return MemoryMetrics(
            total_bytes=int(vm.total),
            used_bytes=int(vm.used),
            available_bytes=int(vm.available),
            free_bytes=int(vm.free),
            percent=float(vm.percent),
            cached_bytes=int(vm.cached) if getattr(vm, "cached", None) is not None else None,
            buffers_bytes=int(vm.buffers) if getattr(vm, "buffers", None) is not None else None,
            shared_bytes=int(vm.shared) if getattr(vm, "shared", None) is not None else None,
        )

    def collect_swap(self) -> Optional[SwapMetrics]:
        """Collect swap memory telemetry; marks unavailable when total == 0."""
        try:
            sw = self._psutil.swap_memory()
        except Exception:
            return None
        total = int(sw.total)
        available = total > 0
        return SwapMetrics(
            total_bytes=total,
            used_bytes=int(sw.used),
            free_bytes=int(sw.free),
            percent=float(sw.percent) if available else None,
            sin_bytes=int(sw.sin) if getattr(sw, "sin", None) is not None else None,
            sout_bytes=int(sw.sout) if getattr(sw, "sout", None) is not None else None,
            available=available,
        )

    def collect_disks(self) -> tuple[DiskMetrics, ...]:
        """Collect real mounted storage partitions, skipping virtual/loop filesystems."""
        try:
            partitions = self._psutil.disk_partitions(all=False)
        except Exception:
            partitions = []

        results: list[DiskMetrics] = []
        seen_mounts: set[str] = set()

        for part in partitions:
            mount = getattr(part, "mountpoint", "")
            fstype = (getattr(part, "fstype", "") or "").lower()
            device = getattr(part, "device", "") or ""
            if not mount or mount in seen_mounts:
                continue
            if fstype in VIRTUAL_FSTYPES:
                continue
            if device.startswith("/dev/loop"):
                continue
            if mount.startswith("/snap/"):
                continue
            try:
                usage = self._psutil.disk_usage(mount)
            except (PermissionError, OSError):
                continue
            if usage.total <= 0:
                continue
            seen_mounts.add(mount)
            results.append(
                DiskMetrics(
                    device=device,
                    mountpoint=mount,
                    fstype=fstype or "unknown",
                    total_bytes=int(usage.total),
                    used_bytes=int(usage.used),
                    free_bytes=int(usage.free),
                    percent=float(usage.percent),
                )
            )

        if not results:
            try:
                usage = self._psutil.disk_usage("/")
                results.append(
                    DiskMetrics(
                        device="/",
                        mountpoint="/",
                        fstype="unknown",
                        total_bytes=int(usage.total),
                        used_bytes=int(usage.used),
                        free_bytes=int(usage.free),
                        percent=float(usage.percent),
                    )
                )
            except Exception:
                pass

        results.sort(
            key=lambda d: (0, d.mountpoint) if d.mountpoint == "/" else (1, d.mountpoint)
        )
        return tuple(results)

    def collect_disk_io(self) -> Optional[DiskIoMetrics]:
        """Collect aggregate disk read/write throughput rates."""
        try:
            counters = self._psutil.disk_io_counters()
        except Exception:
            return None
        if counters is None:
            return None

        now_mono = self._monotonic()
        read_rate: Optional[float] = None
        write_rate: Optional[float] = None

        if self._prev_disk_counters is not None and self._prev_disk_time is not None:
            dt = now_mono - self._prev_disk_time
            if dt > 0.05:
                d_read = counters.read_bytes - self._prev_disk_counters.read_bytes
                d_write = counters.write_bytes - self._prev_disk_counters.write_bytes
                if d_read >= 0:
                    read_rate = d_read / dt
                if d_write >= 0:
                    write_rate = d_write / dt

        self._prev_disk_counters = counters
        self._prev_disk_time = now_mono

        return DiskIoMetrics(
            read_bytes_per_sec=read_rate,
            write_bytes_per_sec=write_rate,
            read_bytes_total=int(counters.read_bytes),
            write_bytes_total=int(counters.write_bytes),
        )

    def collect_network(self) -> Optional[NetworkMetrics]:
        """Collect aggregate network throughput, active interfaces, sockets, and gateway latency."""
        try:
            counters = self._psutil.net_io_counters()
        except Exception:
            counters = None

        now_mono = self._monotonic()
        down_rate: Optional[float] = None
        up_rate: Optional[float] = None
        bytes_recv = int(counters.bytes_recv) if counters is not None else None
        bytes_sent = int(counters.bytes_sent) if counters is not None else None

        if counters is not None:
            if self._prev_net_counters is not None and self._prev_net_time is not None:
                dt = now_mono - self._prev_net_time
                if dt > 0.05:
                    d_recv = counters.bytes_recv - self._prev_net_counters.bytes_recv
                    d_sent = counters.bytes_sent - self._prev_net_counters.bytes_sent
                    if d_recv >= 0:
                        down_rate = d_recv / dt
                    if d_sent >= 0:
                        up_rate = d_sent / dt
            self._prev_net_counters = counters
            self._prev_net_time = now_mono

        interfaces: list[NetworkInterfaceInfo] = []
        try:
            addrs = self._psutil.net_if_addrs()
            stats = self._psutil.net_if_stats()
            for name in sorted(addrs.keys()):
                if name == "lo":
                    continue
                stat_obj = stats.get(name)
                is_up = bool(stat_obj.isup) if stat_obj is not None else False
                speed = int(stat_obj.speed) if stat_obj is not None and stat_obj.speed > 0 else None
                ipv4: Optional[str] = None
                ipv6: Optional[str] = None
                for addr in addrs[name]:
                    if addr.family == socket.AF_INET and ipv4 is None:
                        ipv4 = addr.address
                    elif addr.family == socket.AF_INET6 and ipv6 is None:
                        ipv6 = addr.address.split("%", 1)[0]
                interfaces.append(
                    NetworkInterfaceInfo(
                        name=name,
                        is_up=is_up,
                        speed_mbps=speed,
                        ipv4=ipv4,
                        ipv6=ipv6,
                    )
                )
        except Exception:
            pass

        if counters is None and not interfaces:
            return None

        if (now_mono - self._net_conn_cache[0]) >= 2.0 or self._net_conn_cache[0] == 0.0:
            conns, proc_act, perm_note = collect_network_connections(
                self._psutil,
                pid_name_lookup=self._pid_name_cache,
            )
            self._net_conn_cache = (now_mono, conns, proc_act, perm_note)
            self._pid_socket_counts = {item.pid: item.total_sockets for item in proc_act}
        else:
            _, conns, proc_act, perm_note = self._net_conn_cache

        if (now_mono - self._net_latency_cache[0]) >= 5.0 or self._net_latency_cache[0] == 0.0:
            latency = probe_network_latency(
                subprocess_run=self._subprocess_run,
                which_fn=self._which,
                time_fn=self._time,
            )
            self._net_latency_cache = (now_mono, latency)
        else:
            latency = self._net_latency_cache[1]

        return NetworkMetrics(
            download_bytes_per_sec=down_rate,
            upload_bytes_per_sec=up_rate,
            bytes_recv_total=bytes_recv,
            bytes_sent_total=bytes_sent,
            interfaces=tuple(interfaces),
            connections=conns,
            process_activity=proc_act,
            permission_note=perm_note,
            latency=latency,
        )

    def collect_battery(self) -> BatteryMetrics:
        """Collect battery metrics and extended sysfs health details when present."""
        if not hasattr(self._psutil, "sensors_battery"):
            return BatteryMetrics(available=False)
        try:
            batt = self._psutil.sensors_battery()
        except Exception:
            return BatteryMetrics(available=False)
        if batt is None:
            return BatteryMetrics(available=False)

        secs_raw = getattr(batt, "secsleft", None)
        secs_left: Optional[int] = None
        if isinstance(secs_raw, (int, float)) and secs_raw >= 0:
            secs_left = int(secs_raw)

        sysfs = read_battery_sysfs_details()
        plugged = getattr(batt, "power_plugged", None)
        if plugged is None and sysfs.status:
            low_st = sysfs.status.lower()
            if low_st in ("charging", "full", "not charging"):
                plugged = True
            elif low_st == "discharging":
                plugged = False

        return BatteryMetrics(
            available=True,
            percent=float(batt.percent) if getattr(batt, "percent", None) is not None else None,
            seconds_left=secs_left,
            power_plugged=plugged,
            status=sysfs.status,
            manufacturer=sysfs.manufacturer,
            model_name=sysfs.model_name,
            health_percent=sysfs.health_percent,
            cycle_count=sysfs.cycle_count,
            voltage_v=sysfs.voltage_v,
            power_watts=sysfs.power_watts,
            capacity_full_wh=sysfs.capacity_full_wh,
            capacity_design_wh=sysfs.capacity_design_wh,
        )

    def _query_gpu_xml_details(
        self,
        nvidia_smi_path: str,
        pci_bus_id: Optional[str] = None,
        gpu_index: int = 0,
    ) -> NvidiaXmlDetails:
        now = self._monotonic()
        raw_xml = ""
        if self._gpu_xml_cache[0] > 0.0 and (now - self._gpu_xml_cache[0]) < 3.0:
            raw_xml = self._gpu_xml_cache[1]
        else:
            try:
                proc = self._subprocess_run(
                    [nvidia_smi_path, "-q", "-x"],
                    capture_output=True,
                    text=True,
                    timeout=4,
                    check=False,
                )
                if proc.returncode == 0 and proc.stdout:
                    raw_xml = proc.stdout
                    self._gpu_xml_cache = (now, raw_xml)
            except Exception:
                raw_xml = self._gpu_xml_cache[1]
        return parse_nvidia_smi_xml(raw_xml, pci_bus_id=pci_bus_id, gpu_index=gpu_index)

    def _query_cuda_version(self, nvidia_smi_path: str) -> Optional[str]:
        if self._cuda_checked:
            return self._cuda_version_cache
        self._cuda_checked = True
        try:
            proc = self._subprocess_run(
                [nvidia_smi_path],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                match = _CUDA_VERSION_RE.search(proc.stdout)
                if match:
                    self._cuda_version_cache = match.group(1)
        except Exception:
            pass
        return self._cuda_version_cache

    def _query_gpu_processes(
        self,
        nvidia_smi_path: str,
        gpu_index: Optional[int] = None,
    ) -> tuple[GpuProcess, ...]:
        cmd = [
            nvidia_smi_path,
            "--query-compute-apps=pid,process_name,used_memory",
            "--format=csv,noheader,nounits",
        ]
        if gpu_index is not None and gpu_index >= 0:
            cmd.insert(1, f"-i={gpu_index}")
        try:
            proc = self._subprocess_run(
                cmd,
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
        except Exception:
            return ()
        if proc.returncode != 0 or not proc.stdout.strip():
            return ()

        gpu_procs: list[GpuProcess] = []
        for line in proc.stdout.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 3:
                continue
            try:
                pid = int(parts[0])
            except ValueError:
                continue
            raw_name = parts[1]
            display_name = os.path.basename(raw_name) if "/" in raw_name else raw_name
            used_mb = _parse_optional_float(parts[2])
            gpu_procs.append(GpuProcess(pid=pid, name=display_name or raw_name, used_memory_mb=used_mb))
        return tuple(gpu_procs)

    def _resolve_pci_gpu_identity(self, raw_bdf: Optional[str], vendor: str) -> tuple[Optional[str], bool]:
        """Return cached (friendly_model_name, is_external_egpu) for a PCI BDF."""
        bdf = _normalize_pci_bdf(raw_bdf)
        if not bdf:
            return (None, False)
        cached = self._pci_gpu_cache.get(bdf)
        is_ext = is_pci_device_external(bdf, pci_sysfs_root=self._pci_sysfs_root)
        if cached is not None and cached[0]:
            return (cached[0], is_ext)

        model_name: Optional[str] = None
        lspci_bin = _resolve_tool("lspci", self._which)
        if lspci_bin:
            short_bdf = bdf[5:] if bdf.startswith("0000:") else bdf
            try:
                proc = self._subprocess_run(
                    [lspci_bin, "-s", short_bdf],
                    capture_output=True,
                    text=True,
                    timeout=2,
                    check=False,
                )
                if proc.returncode == 0 and proc.stdout and proc.stdout.strip():
                    first_ln = proc.stdout.strip().splitlines()[0]
                    model_name = _clean_pci_gpu_name(first_ln, vendor)
            except Exception:
                model_name = None

        self._pci_gpu_cache[bdf] = (model_name, is_ext)
        return (model_name, is_ext)

    def _read_drm_idle_residency_ms(self, card_dir: str, dev_dir: str) -> Optional[int]:
        """Read Intel i915 RC6 or Intel xe gtidle residency counter in milliseconds."""
        candidates = (
            os.path.join(card_dir, "gt", "gt0", "rc6_residency_ms"),
            os.path.join(card_dir, "power", "rc6_residency_ms"),
            os.path.join(dev_dir, "tile0", "gt0", "gtidle", "idle_residency_ms"),
            os.path.join(dev_dir, "gt0", "gtidle", "idle_residency_ms"),
        )
        for path in candidates:
            val = _read_int_file(path)
            if val is not None and val >= 0:
                return val
        return None

    def _prime_drm_gpu_counters(self) -> None:
        """Prime Intel RC6 / gtidle and hwmon energy counters for single-shot CLI telemetry."""
        if not os.path.isdir(self._drm_sysfs_root):
            return
        now = self._monotonic()
        for entry in sorted(os.listdir(self._drm_sysfs_root)):
            if not re.fullmatch(r"card[0-9]+", entry):
                continue
            card_dir = os.path.join(self._drm_sysfs_root, entry)
            dev_dir = os.path.join(card_dir, "device")
            if not os.path.isdir(dev_dir):
                continue
            rc6 = self._read_drm_idle_residency_ms(card_dir, dev_dir)
            if rc6 is not None:
                self._drm_rc6_prev[entry] = (now, rc6)
            for hw in sorted(glob.glob(os.path.join(dev_dir, "hwmon", "hwmon*"))):
                e_uj = _read_int_file(os.path.join(hw, "energy1_input"))
                if e_uj is not None and e_uj >= 0:
                    self._drm_energy_prev[entry] = (now, e_uj)
                    break

    def _query_drm_fdinfo_processes(self, bdf: Optional[str]) -> tuple[GpuProcess, ...]:
        """Collect current-user DRM GPU client processes via /proc/<pid>/fdinfo without elevated privileges."""
        norm_bdf = _normalize_pci_bdf(bdf)
        if not norm_bdf:
            return ()
        uid = os.getuid()
        by_pid: dict[int, tuple[str, Optional[float], str]] = {}
        try:
            proc_entries = [e for e in os.listdir("/proc") if e.isdigit()]
        except OSError:
            return ()
        for pid_str in proc_entries:
            pdir = f"/proc/{pid_str}"
            try:
                if os.stat(pdir).st_uid != uid:
                    continue
                fdinfo_dir = os.path.join(pdir, "fdinfo")
                fds = os.listdir(fdinfo_dir)[:64]
            except OSError:
                continue
            matched = False
            vram_kib = 0.0
            has_vram = False
            has_compute = False
            for fd_name in fds:
                txt = _read_text_file(os.path.join(fdinfo_dir, fd_name))
                if not txt or "drm-driver:" not in txt:
                    continue
                pdev_match = re.search(r"(?m)^drm-pdev:\s*(\S+)", txt)
                if pdev_match and _normalize_pci_bdf(pdev_match.group(1)) != norm_bdf:
                    continue
                matched = True
                for vm in re.finditer(r"(?m)^drm-(?:memory|total)-vram:\s*([0-9]+)\s*KiB", txt):
                    vram_kib = max(vram_kib, float(vm.group(1)))
                    has_vram = True
                if "drm-engine-compute:" in txt:
                    has_compute = True
            if matched:
                pid_int = int(pid_str)
                comm = _read_text_file(os.path.join(pdir, "comm")) or f"pid-{pid_int}"
                mem_mb = round(vram_kib / 1024.0, 1) if has_vram and vram_kib > 0 else None
                ptype = "Compute" if has_compute else "Graphics/DRM"
                by_pid[pid_int] = (comm, mem_mb, ptype)
        procs = [
            GpuProcess(pid=p, name=info[0], used_memory_mb=info[1], proc_type=info[2])
            for p, info in sorted(by_pid.items(), key=lambda kv: (-(kv[1][1] or 0.0), kv[0]))[:16]
        ]
        return tuple(procs)

    def _collect_drm_gpus(
        self,
        temperatures: Optional[tuple[TemperatureReading, ...]] = None,
        skip_nvidia_bdfs: Optional[set[str]] = None,
    ) -> list[tuple[int, GpuMetrics]]:
        """Collect AMD Radeon, Intel Arc / Integrated, and Nouveau GPUs from Linux /sys/class/drm."""
        if not os.path.isdir(self._drm_sysfs_root):
            return []
        now = self._monotonic()
        skip_bdfs = skip_nvidia_bdfs or set()
        results: list[tuple[int, GpuMetrics]] = []

        cpu_pkg_temp: Optional[float] = None
        if temperatures:
            cpu_pkg_temp, _ = self._select_cpu_temperature(temperatures)

        try:
            entries = sorted(os.listdir(self._drm_sysfs_root))
        except OSError:
            return []

        for entry in entries:
            if not re.fullmatch(r"card[0-9]+", entry):
                continue
            card_dir = os.path.join(self._drm_sysfs_root, entry)
            dev_dir = os.path.join(card_dir, "device")
            if not os.path.isdir(dev_dir):
                continue

            vendor_hex = (_read_text_file(os.path.join(dev_dir, "vendor")) or "").lower()
            uevent_txt = _read_text_file(os.path.join(dev_dir, "uevent")) or ""
            bdf: Optional[str] = None
            driver_name: Optional[str] = None
            for ln in uevent_txt.splitlines():
                if ln.startswith("PCI_SLOT_NAME="):
                    bdf = _normalize_pci_bdf(ln.split("=", 1)[1])
                elif ln.startswith("DRIVER="):
                    driver_name = ln.split("=", 1)[1].strip()
            if not bdf:
                try:
                    bdf = _normalize_pci_bdf(os.path.basename(os.path.realpath(dev_dir)))
                except OSError:
                    bdf = None
            if not driver_name:
                drv_link = os.path.join(dev_dir, "driver")
                if os.path.islink(drv_link):
                    driver_name = os.path.basename(os.path.realpath(drv_link))

            # Skip DRM cards already collected with rich telemetry via proprietary nvidia-smi
            if (bdf and bdf in skip_bdfs) or driver_name == "nvidia":
                continue
            # Ignore virtual KMS / BMC / simpledrm display adapters if a real vendor isn't present
            if vendor_hex not in ("0x1002", "0x8086", "0x10de") and driver_name in (
                "simpledrm",
                "vkms",
                "bochs-drm",
                "qxl",
                "virtio_gpu",
                "ast",
                "mgag200",
            ):
                continue

            if vendor_hex == "0x1002" or driver_name in ("amdgpu", "radeon"):
                vendor = "amd"
            elif vendor_hex == "0x8086" or driver_name in ("i915", "xe"):
                vendor = "intel"
            elif vendor_hex == "0x10de" or driver_name == "nouveau":
                vendor = "nvidia"
            else:
                vendor = (driver_name or "drm").lower()

            model_name, is_ext = self._resolve_pci_gpu_identity(bdf, vendor)
            if not model_name:
                model_name = {
                    "amd": "AMD Radeon Graphics",
                    "intel": "Intel Graphics",
                    "nvidia": "NVIDIA Graphics (Nouveau)",
                }.get(vendor, f"Linux DRM GPU ({entry})")

            # Read hwmon sensors under device/hwmon/hwmon*
            temp_c: Optional[float] = None
            power_draw: Optional[float] = None
            power_limit: Optional[float] = None
            hwmon_gfx_mhz: Optional[float] = None
            hwmon_mem_mhz: Optional[float] = None
            fan_pct: Optional[float] = None

            for hw in sorted(glob.glob(os.path.join(dev_dir, "hwmon", "hwmon*"))):
                t_milli = _read_int_file(os.path.join(hw, "temp1_input"))
                if t_milli is not None and 0 < t_milli < 200_000:
                    temp_c = round(t_milli / 1000.0, 1)
                p_uw = _read_int_file(os.path.join(hw, "power1_average"))
                if p_uw is None:
                    p_uw = _read_int_file(os.path.join(hw, "power1_input"))
                if p_uw is not None and p_uw >= 0:
                    power_draw = round(p_uw / 1_000_000.0, 1)
                elif entry in self._drm_energy_prev:
                    e_uj = _read_int_file(os.path.join(hw, "energy1_input"))
                    if e_uj is not None and e_uj >= 0:
                        prev_t, prev_e = self._drm_energy_prev[entry]
                        dt = now - prev_t
                        if dt > 0.05 and e_uj >= prev_e:
                            power_draw = round(((e_uj - prev_e) / 1_000_000.0) / dt, 1)
                        self._drm_energy_prev[entry] = (now, e_uj)
                else:
                    e_uj = _read_int_file(os.path.join(hw, "energy1_input"))
                    if e_uj is not None and e_uj >= 0:
                        self._drm_energy_prev[entry] = (now, e_uj)

                pcap_uw = _read_int_file(os.path.join(hw, "power1_cap"))
                if pcap_uw is not None and pcap_uw > 0:
                    power_limit = round(pcap_uw / 1_000_000.0, 0)

                f1_hz = _read_int_file(os.path.join(hw, "freq1_input"))
                if f1_hz is not None and f1_hz > 0:
                    hwmon_gfx_mhz = round(f1_hz / 1_000_000.0, 0)
                f2_hz = _read_int_file(os.path.join(hw, "freq2_input"))
                if f2_hz is not None and f2_hz > 0:
                    hwmon_mem_mhz = round(f2_hz / 1_000_000.0, 0)

                pwm = _read_int_file(os.path.join(hw, "pwm1"))
                pwm_max = _read_int_file(os.path.join(hw, "pwm1_max")) or 255
                if pwm is not None and pwm >= 0 and pwm_max > 0:
                    fan_pct = round(min(100.0, max(0.0, (pwm / pwm_max) * 100.0)), 0)
                elif fan_pct is None:
                    fan_in = _read_int_file(os.path.join(hw, "fan1_input"))
                    fan_max = _read_int_file(os.path.join(hw, "fan1_max"))
                    if fan_in is not None and fan_max and fan_max > 0:
                        fan_pct = round(min(100.0, max(0.0, (fan_in / fan_max) * 100.0)), 0)

            # VRAM & GTT (AMD amdgpu and Intel Arc discrete GPUs)
            vram_total_b = _read_int_file(os.path.join(dev_dir, "mem_info_vram_total"))
            vram_used_b = _read_int_file(os.path.join(dev_dir, "mem_info_vram_used"))
            if vram_total_b is None:
                vram_total_b = _read_int_file(os.path.join(dev_dir, "lmem_total_bytes"))
            gtt_total_b = _read_int_file(os.path.join(dev_dir, "mem_info_gtt_total"))
            gtt_used_b = _read_int_file(os.path.join(dev_dir, "mem_info_gtt_used"))

            # Determine dedicated vs integrated form factor
            has_dedicated_vram = bool(vram_total_b and vram_total_b >= 1536 * 1024 * 1024)
            is_root_igpu_slot = bool(bdf and bdf.startswith("0000:00:02."))
            if is_ext:
                form_factor = "External eGPU"
                rank_tier = 3
            elif has_dedicated_vram or (vendor == "intel" and not is_root_igpu_slot and "arc" in model_name.lower()):
                form_factor = "Discrete GPU"
                rank_tier = 2
            elif vendor == "amd" and not is_root_igpu_slot and vram_total_b and vram_total_b > 512 * 1024 * 1024:
                form_factor = "Discrete GPU"
                rank_tier = 2
            else:
                form_factor = "Integrated GPU"
                rank_tier = 1

            mem_used_mb: Optional[float] = None
            mem_total_mb: Optional[float] = None
            if vram_total_b and vram_total_b > 0:
                if form_factor == "Integrated GPU" and gtt_total_b and gtt_total_b > vram_total_b:
                    # AMD Radeon APU with dynamic GTT shared memory + BIOS VRAM carveout
                    tot_b = vram_total_b + gtt_total_b
                    usd_b = (vram_used_b or 0) + (gtt_used_b or 0)
                    mem_total_mb = round(tot_b / (1024.0 * 1024.0), 1)
                    mem_used_mb = round(usd_b / (1024.0 * 1024.0), 1)
                else:
                    mem_total_mb = round(vram_total_b / (1024.0 * 1024.0), 1)
                    if vram_used_b is not None and vram_used_b >= 0:
                        mem_used_mb = round(vram_used_b / (1024.0 * 1024.0), 1)

            mem_pct: Optional[float] = None
            if mem_used_mb is not None and mem_total_mb is not None and mem_total_mb > 0:
                mem_pct = round(min(100.0, max(0.0, (mem_used_mb / mem_total_mb) * 100.0)), 1)

            # GPU Utilization %
            util_pct: Optional[float] = None
            busy_raw = _read_int_file(os.path.join(dev_dir, "gpu_busy_percent"))
            if busy_raw is not None and 0 <= busy_raw <= 100:
                util_pct = float(busy_raw)
            elif vendor == "intel":
                rc6_ms = self._read_drm_idle_residency_ms(card_dir, dev_dir)
                if rc6_ms is not None:
                    prev_rc6 = self._drm_rc6_prev.get(entry)
                    if prev_rc6 is not None:
                        dt_ms = (now - prev_rc6[0]) * 1000.0
                        d_idle = rc6_ms - prev_rc6[1]
                        if dt_ms > 40.0 and d_idle >= 0:
                            busy_ratio = 1.0 - min(1.0, d_idle / dt_ms)
                            util_pct = round(min(100.0, max(0.0, busy_ratio * 100.0)), 1)
                    self._drm_rc6_prev[entry] = (now, rc6_ms)

            # Clocks (AMD hwmon / pp_dpm_sclk, Intel i915 gt_*_freq_mhz / xe freq0/*_freq)
            clock_gr = hwmon_gfx_mhz
            clock_mem = hwmon_mem_mhz
            if clock_gr is None and vendor == "amd":
                clock_gr = _parse_dpm_active_clock_mhz(os.path.join(dev_dir, "pp_dpm_sclk"))
            if clock_mem is None and vendor == "amd":
                clock_mem = _parse_dpm_active_clock_mhz(os.path.join(dev_dir, "pp_dpm_mclk"))
            if clock_gr is None and vendor == "intel":
                for freq_rel in (
                    os.path.join(card_dir, "gt_act_freq_mhz"),
                    os.path.join(card_dir, "gt_cur_freq_mhz"),
                    os.path.join(card_dir, "gt", "gt0", "rps_act_freq_mhz"),
                    os.path.join(card_dir, "gt", "gt0", "rps_cur_freq_mhz"),
                    os.path.join(dev_dir, "tile0", "gt0", "freq0", "act_freq"),
                    os.path.join(dev_dir, "tile0", "gt0", "freq0", "cur_freq"),
                ):
                    f_mhz = _read_int_file(freq_rel)
                    if f_mhz is not None and f_mhz >= 0:
                        clock_gr = float(f_mhz)
                        break

            # Shared-die integrated GPU temperature fallback to CPU package sensor
            if temp_c is None and form_factor == "Integrated GPU" and cpu_pkg_temp is not None:
                temp_c = cpu_pkg_temp

            pstate = _read_text_file(os.path.join(dev_dir, "power_dpm_force_performance_level"))
            mod_ver = (
                _read_text_file(f"/sys/module/{driver_name}/version")
                if driver_name
                else None
            )
            drv_display = f"{driver_name} ({mod_ver})" if (driver_name and mod_ver) else (driver_name or "kernel-drm")
            drm_procs = self._query_drm_fdinfo_processes(bdf)
            throttling = (temp_c >= 95.0) if temp_c is not None else False

            results.append(
                (
                    rank_tier,
                    GpuMetrics(
                        available=True,
                        name=model_name,
                        driver_version=drv_display,
                        pstate=pstate,
                        pci_bus_id=bdf,
                        utilization_percent=util_pct,
                        memory_utilization_percent=mem_pct,
                        memory_used_mb=mem_used_mb,
                        memory_total_mb=mem_total_mb,
                        memory_percent=mem_pct,
                        temperature_c=temp_c,
                        power_draw_watts=power_draw,
                        power_limit_watts=power_limit,
                        clock_graphics_mhz=clock_gr,
                        clock_memory_mhz=clock_mem,
                        fan_speed_percent=fan_pct,
                        thermal_throttling=throttling,
                        processes=drm_procs,
                        vendor=vendor,
                        form_factor=form_factor,
                    ),
                )
            )
        return results

    def _collect_nvidia_gpus(self, nvidia_smi: str) -> tuple[list[tuple[int, int, GpuMetrics]], Optional[str]]:
        """Query all active NVIDIA GPUs (internal PCIe dGPUs and external Thunderbolt/USB4/OCuLink eGPUs)."""
        query_str = ",".join(NVIDIA_GPU_QUERY_FIELDS)
        try:
            proc = self._subprocess_run(
                [
                    nvidia_smi,
                    f"--query-gpu={query_str}",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return ([], "nvidia-smi query timed out")
        except OSError as exc:
            return ([], f"Unable to run nvidia-smi: {exc}")

        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip().splitlines()
            detail = err[0] if err else f"exit code {proc.returncode}"
            return ([], f"NVIDIA GPU unavailable ({detail})")

        lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
        if not lines:
            return ([], "No NVIDIA GPU reported by nvidia-smi")

        parsed_rows: list[tuple[int, int, dict]] = []
        for gpu_idx, line in enumerate(lines):
            fields = [f.strip() for f in line.split(",")]
            if len(fields) < 10:
                continue

            def field_at(idx: int, _f=fields) -> str:
                return _f[idx] if idx < len(_f) else ""

            pci_bus = _parse_optional_str(field_at(3))
            is_ext = is_pci_device_external(pci_bus, pci_sysfs_root=self._pci_sysfs_root)
            rank_tier = 3 if is_ext else 2
            parsed_rows.append(
                (
                    rank_tier,
                    gpu_idx,
                    {
                        "name": _parse_optional_str(field_at(0)),
                        "driver": _parse_optional_str(field_at(1)),
                        "pstate": _parse_optional_str(field_at(2)),
                        "pci_bus": pci_bus,
                        "norm_bdf": _normalize_pci_bdf(pci_bus),
                        "util_gpu": _parse_optional_float(field_at(4)),
                        "util_mem": _parse_optional_float(field_at(5)),
                        "mem_used": _parse_optional_float(field_at(6)),
                        "mem_total": _parse_optional_float(field_at(7)),
                        "temp_c": _parse_optional_float(field_at(8)),
                        "power_draw": _parse_optional_float(field_at(9)),
                        "enforced_limit": _parse_optional_float(field_at(10)),
                        "default_limit": _parse_optional_float(field_at(11)),
                        "clock_gr": _parse_optional_float(field_at(12)),
                        "clock_mem": _parse_optional_float(field_at(13)),
                        "fan_speed": _parse_optional_float(field_at(14)),
                        "compute_cap": _parse_optional_str(field_at(15)),
                        "form_factor": "External eGPU" if is_ext else "Discrete GPU",
                    },
                )
            )

        if not parsed_rows:
            return ([], "Unexpected nvidia-smi output format")

        cuda_ver = self._query_cuda_version(nvidia_smi)
        single_nv = len(parsed_rows) == 1
        out: list[tuple[int, int, GpuMetrics]] = []

        for rank_tier, gpu_idx, row in parsed_rows:
            power_limit = row["enforced_limit"] if row["enforced_limit"] is not None else row["default_limit"]
            mem_used = row["mem_used"]
            mem_total = row["mem_total"]
            mem_percent: Optional[float] = None
            if mem_used is not None and mem_total is not None and mem_total > 0:
                mem_percent = min(100.0, max(0.0, (mem_used / mem_total) * 100.0))

            gpu_procs = self._query_gpu_processes(
                nvidia_smi,
                gpu_index=None if single_nv else gpu_idx,
            )
            xml_extra = self._query_gpu_xml_details(
                nvidia_smi,
                pci_bus_id=row["pci_bus"],
                gpu_index=gpu_idx,
            )
            if xml_extra.process_types and gpu_procs:
                type_map = dict(xml_extra.process_types)
                gpu_procs = tuple(
                    GpuProcess(
                        pid=gp.pid,
                        name=gp.name,
                        used_memory_mb=gp.used_memory_mb,
                        proc_type=type_map.get(gp.pid, gp.proc_type),
                        sm_util_percent=gp.sm_util_percent,
                        enc_util_percent=gp.enc_util_percent,
                        dec_util_percent=gp.dec_util_percent,
                    )
                    for gp in gpu_procs
                )

            has_compute_workload = any(
                gp.proc_type is None or "compute" in gp.proc_type.lower() for gp in gpu_procs
            )
            util_gpu = row["util_gpu"]
            cuda_util = util_gpu if has_compute_workload and util_gpu is not None else None

            out.append(
                (
                    rank_tier,
                    gpu_idx,
                    GpuMetrics(
                        available=True,
                        name=row["name"],
                        driver_version=row["driver"],
                        cuda_version=cuda_ver,
                        compute_capability=row["compute_cap"],
                        pstate=row["pstate"],
                        pci_bus_id=row["pci_bus"],
                        utilization_percent=util_gpu,
                        memory_utilization_percent=row["util_mem"],
                        encoder_utilization_percent=xml_extra.encoder_util,
                        decoder_utilization_percent=xml_extra.decoder_util,
                        cuda_utilization_percent=cuda_util,
                        memory_used_mb=mem_used,
                        memory_total_mb=mem_total,
                        memory_percent=mem_percent,
                        temperature_c=row["temp_c"],
                        power_draw_watts=row["power_draw"],
                        power_limit_watts=power_limit,
                        clock_graphics_mhz=row["clock_gr"],
                        clock_sm_mhz=xml_extra.sm_clock_mhz,
                        clock_memory_mhz=row["clock_mem"],
                        clock_video_mhz=xml_extra.video_clock_mhz,
                        fan_speed_percent=row["fan_speed"],
                        thermal_throttling=xml_extra.thermal_throttling,
                        throttle_reasons=xml_extra.throttle_reasons,
                        processes=gpu_procs,
                        vendor="nvidia",
                        form_factor=row["form_factor"],
                    ),
                )
            )
        return (out, None)

    def collect_gpu(
        self,
        temperatures: Optional[tuple[TemperatureReading, ...]] = None,
    ) -> GpuMetrics:
        """Collect universal GPU telemetry across internal & external NVIDIA, AMD Radeon, and Intel GPUs."""
        candidates: list[tuple[int, float, float, GpuMetrics]] = []
        nvidia_bdfs: set[str] = set()
        nv_reason: Optional[str] = None

        nvidia_smi = _resolve_nvidia_smi_path(self._which)
        if nvidia_smi:
            nv_gpus, nv_reason = self._collect_nvidia_gpus(nvidia_smi)
            for rank_tier, _idx, gm in nv_gpus:
                norm_bdf = _normalize_pci_bdf(gm.pci_bus_id)
                if norm_bdf:
                    nvidia_bdfs.add(norm_bdf)
                candidates.append(
                    (
                        rank_tier,
                        float(gm.memory_total_mb or 0.0),
                        float(gm.utilization_percent or 0.0),
                        gm,
                    )
                )
        else:
            nv_reason = "NVIDIA driver utility (nvidia-smi) not found"

        drm_gpus = self._collect_drm_gpus(
            temperatures=temperatures,
            skip_nvidia_bdfs=nvidia_bdfs,
        )
        for rank_tier, gm in drm_gpus:
            candidates.append(
                (
                    rank_tier,
                    float(gm.memory_total_mb or 0.0),
                    float(gm.utilization_percent or 0.0),
                    gm,
                )
            )

        if not candidates:
            return GpuMetrics(
                available=False,
                reason=nv_reason or "No active NVIDIA, AMD, or Intel GPU detected",
            )

        # Rank: External eGPU (3) > Discrete GPU (2) > Integrated GPU (1), then VRAM MiB, then utilization %
        candidates.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        primary = candidates[0][3]
        others = tuple(
            f"{item[3].name or 'GPU'} ({item[3].form_factor})"
            for item in candidates[1:]
        )
        if not others:
            return primary
        return replace(primary, secondary_gpus=others)

    def collect_system_info(self) -> SystemInfo:
        """Collect host identification, OS/kernel version, and live uptime."""
        self._ensure_static_info()
        now = self._time()
        boot = self._boot_time
        if boot is None:
            try:
                boot = float(self._psutil.boot_time())
                self._boot_time = boot
            except Exception:
                boot = now
        uptime_secs = calculate_uptime_seconds(boot, now=now)

        return SystemInfo(
            hostname=self._platform.node() or "Unknown",
            os_name=self._os_name or self._platform.system() or "Linux",
            kernel=self._platform.release() or "Unknown",
            architecture=self._platform.machine() or "Unknown",
            python_version=self._platform.python_version(),
            boot_time=boot,
            uptime_seconds=uptime_secs,
            cpu_model=self._cpu_model,
            desktop_env=self._desktop_env,
        )

    def collect_snapshot(self, *, lightweight: bool = False) -> SystemSnapshot:
        """Collect a complete telemetry snapshot safely (lightweight=True skips heavy socket/SMART scans for Eco HUD mode)."""
        errors: list[str] = []
        temps = self.collect_temperatures()
        cpu = self.collect_cpu(temperatures=temps)
        memory = self.collect_memory()
        if memory is None:
            errors.append("Memory metrics unavailable")
        swap = self.collect_swap()
        disks = self.collect_disks()
        disk_io = self.collect_disk_io()
        drives = () if lightweight else self._drive_collector.collect(temps, disks)
        gpu = self.collect_gpu(temperatures=temps)
        network = None if lightweight else self.collect_network()
        fans = self.collect_fans()
        battery = self.collect_battery()
        system = self.collect_system_info()

        return SystemSnapshot(
            timestamp=self._time(),
            cpu=cpu,
            memory=memory,
            swap=swap,
            disks=disks,
            disk_io=disk_io,
            gpu=gpu,
            network=network,
            temperatures=temps,
            fans=fans,
            battery=battery,
            system=system,
            errors=tuple(errors),
            drives=drives,
        )

    def collect_processes(self) -> list[ProcessInfo]:
        """Collect snapshot of running OS processes with parent/child, I/O, network, and anomaly info."""
        attrs = [
            "pid",
            "ppid",
            "name",
            "username",
            "status",
            "cpu_percent",
            "memory_percent",
            "memory_info",
            "num_threads",
            "cmdline",
            "io_counters",
        ]
        processes: list[ProcessInfo] = []
        now_mono = self._monotonic()
        live_pids: set[int] = set()
        socket_counts = dict(self._pid_socket_counts)

        try:
            iterator = self._psutil.process_iter(attrs=attrs)
        except Exception:
            return []

        for proc in iterator:
            try:
                info = proc.info
                pid = int(info.get("pid", 0))
                live_pids.add(pid)
                ppid = int(info.get("ppid") or 0)
                name = str(info.get("name") or "unknown")
                self._pid_name_cache[pid] = name
                status = str(info.get("status") or "unknown")
                cpu_pct = float(info.get("cpu_percent") or 0.0)
                mem_pct = float(info.get("memory_percent") or 0.0)
                mem_info = info.get("memory_info")
                rss = int(mem_info.rss) if mem_info is not None and hasattr(mem_info, "rss") else 0

                raw_cmd = info.get("cmdline")
                if isinstance(raw_cmd, (list, tuple)):
                    cmdline = " ".join(str(part) for part in raw_cmd if part)[:260]
                elif isinstance(raw_cmd, str):
                    cmdline = raw_cmd[:260]
                else:
                    cmdline = ""

                io_read_rate: Optional[float] = None
                io_write_rate: Optional[float] = None
                io_cnt = info.get("io_counters")
                if (
                    io_cnt is not None
                    and hasattr(io_cnt, "read_bytes")
                    and hasattr(io_cnt, "write_bytes")
                ):
                    rb = int(io_cnt.read_bytes)
                    wb = int(io_cnt.write_bytes)
                    prev_io = self._prev_proc_io.get(pid)
                    if prev_io is not None:
                        dt = now_mono - prev_io[0]
                        if dt > 0.05:
                            if rb >= prev_io[1]:
                                io_read_rate = (rb - prev_io[1]) / dt
                            if wb >= prev_io[2]:
                                io_write_rate = (wb - prev_io[2]) / dt
                    self._prev_proc_io[pid] = (now_mono, rb, wb)

                low_status = status.lower()
                unresponsive = False
                unresponsive_reason: Optional[str] = None
                if low_status == "zombie":
                    unresponsive = True
                    unresponsive_reason = "Zombie process (defunct)"
                    self._disk_sleep_streaks.pop(pid, None)
                elif low_status == "stopped":
                    unresponsive = True
                    unresponsive_reason = "Stopped / suspended"
                    self._disk_sleep_streaks.pop(pid, None)
                elif low_status == "disk-sleep":
                    streak = self._disk_sleep_streaks.get(pid, 0) + 1
                    self._disk_sleep_streaks[pid] = streak
                    if streak >= 3:
                        unresponsive = True
                        unresponsive_reason = f"Stuck in uninterruptible I/O wait ({streak} scans)"
                else:
                    self._disk_sleep_streaks.pop(pid, None)

                high_resource = cpu_pct >= 50.0 or mem_pct >= 15.0

                processes.append(
                    ProcessInfo(
                        pid=pid,
                        ppid=ppid,
                        name=name,
                        username=str(info.get("username") or "—"),
                        status=status,
                        cpu_percent=cpu_pct,
                        memory_percent=mem_pct,
                        memory_rss_bytes=rss,
                        num_threads=(
                            int(info["num_threads"])
                            if info.get("num_threads") is not None
                            else None
                        ),
                        cmdline=cmdline,
                        io_read_bytes_per_sec=io_read_rate,
                        io_write_bytes_per_sec=io_write_rate,
                        net_connections=socket_counts.get(pid, 0),
                        high_resource=high_resource,
                        unresponsive=unresponsive,
                        unresponsive_reason=unresponsive_reason,
                    )
                )
            except (
                self._psutil.NoSuchProcess,
                self._psutil.AccessDenied,
                self._psutil.ZombieProcess,
            ):
                continue
            except Exception:
                continue

        for stale in [p for p in self._prev_proc_io if p not in live_pids]:
            del self._prev_proc_io[stale]
        for stale in [p for p in self._disk_sleep_streaks if p not in live_pids]:
            del self._disk_sleep_streaks[stale]
        for stale in [p for p in self._pid_name_cache if p not in live_pids]:
            del self._pid_name_cache[stale]

        return processes

    def terminate_process(self, pid: int, force: bool = False) -> TerminationResult:
        """Safely terminate (SIGTERM) or force-kill (SIGKILL) a process by PID."""
        sig_name = "SIGKILL" if force else "SIGTERM"
        if pid <= 0:
            return TerminationResult(
                success=False,
                pid=pid,
                signal_name=sig_name,
                message=f"Invalid PID: {pid}.",
            )
        if pid == os.getpid():
            return TerminationResult(
                success=False,
                pid=pid,
                signal_name=sig_name,
                message="Refused to terminate the active DEV UTILITIES process.",
            )

        try:
            proc = self._psutil.Process(pid)
            try:
                name = proc.name()
            except Exception:
                name = f"PID {pid}"

            try:
                cur_status = str(proc.status() or "").lower()
            except Exception:
                cur_status = ""
            if cur_status == "zombie":
                try:
                    parent_pid = proc.ppid()
                except Exception:
                    parent_pid = 0
                return TerminationResult(
                    success=False,
                    pid=pid,
                    signal_name=sig_name,
                    message=(
                        f"'{name}' (PID {pid}) has already exited (zombie/defunct) and uses 0% CPU / 0 B RAM. "
                        f"It clears automatically when parent PID {parent_pid} reaps it or exits."
                    ),
                )

            if force:
                proc.kill()
            else:
                proc.terminate()

            try:
                proc.wait(timeout=1.5)
                return TerminationResult(
                    success=True,
                    pid=pid,
                    signal_name=sig_name,
                    message=f"Process '{name}' (PID {pid}) terminated cleanly ({sig_name}).",
                )
            except self._psutil.TimeoutExpired:
                return TerminationResult(
                    success=True,
                    pid=pid,
                    signal_name=sig_name,
                    message=f"Sent {sig_name} to '{name}' (PID {pid}), but it is still exiting.",
                )
        except self._psutil.NoSuchProcess:
            return TerminationResult(
                success=False,
                pid=pid,
                signal_name=sig_name,
                message=f"Process {pid} no longer exists.",
            )
        except self._psutil.AccessDenied:
            return TerminationResult(
                success=False,
                pid=pid,
                signal_name=sig_name,
                message=(
                    f"Permission denied while sending {sig_name} to PID {pid}. "
                    "Administrator privileges may be required."
                ),
            )
        except OSError as exc:
            return TerminationResult(
                success=False,
                pid=pid,
                signal_name=sig_name,
                message=f"OS error sending {sig_name} to PID {pid}: {exc}",
            )
        except Exception as exc:
            return TerminationResult(
                success=False,
                pid=pid,
                signal_name=sig_name,
                message=f"Unexpected error terminating PID {pid}: {exc}",
            )

    def toggle_freeze_pid(self, pid: int, freeze: bool = True) -> TerminationResult:
        """Safely pause (SIGSTOP) or resume (SIGCONT) an eligible user process by PID."""
        sig_name = "SIGSTOP" if freeze else "SIGCONT"
        if pid <= 1:
            return TerminationResult(False, pid, sig_name, f"Refused {sig_name} on system PID {pid}.")
        if pid in (os.getpid(), os.getppid()):
            return TerminationResult(False, pid, sig_name, "Refused to freeze the active DEV UTILITIES session.")
        try:
            proc = self._psutil.Process(pid)
            name = proc.name()
            cmdline = " ".join(proc.cmdline() or ())
            uids = proc.uids() if hasattr(proc, "uids") else None
            proc_uid = int(uids.real) if uids is not None else os.getuid()
            if proc_uid != os.getuid():
                return TerminationResult(
                    False,
                    pid,
                    sig_name,
                    f"'{name}' (PID {pid}) belongs to another system account and stays protected.",
                )
            if freeze:
                prot, why = is_target_freeze_protected("process", name, cmdline=cmdline, pid=pid)
                if prot:
                    return TerminationResult(False, pid, sig_name, why)
                if str(proc.status() or "").lower() == "zombie":
                    return TerminationResult(False, pid, sig_name, f"'{name}' (PID {pid}) is already exited (zombie).")
                os.kill(pid, signal.SIGSTOP)
                return TerminationResult(
                    True,
                    pid,
                    sig_name,
                    f"Frozen '{name}' (PID {pid}) — 0% CPU while retaining memory. Right-click to resume anytime.",
                )
            os.kill(pid, signal.SIGCONT)
            return TerminationResult(True, pid, sig_name, f"Resumed '{name}' (PID {pid}).")
        except self._psutil.NoSuchProcess:
            return TerminationResult(False, pid, sig_name, f"Process {pid} is no longer running.")
        except (self._psutil.AccessDenied, PermissionError):
            return TerminationResult(False, pid, sig_name, f"Permission denied sending {sig_name} to PID {pid}.")
        except Exception as exc:
            return TerminationResult(False, pid, sig_name, f"Could not {sig_name} PID {pid}: {exc}")


# ============================================================================
# Configurable Alert Engine & Preferences Persistence
# ============================================================================

DEFAULT_ALERT_PREFS_PATH = get_config_file("alert_preferences.json")


@dataclass
class AlertPreferences:
    """User-configurable monitoring alert thresholds and notification preferences."""

    cpu_temp_warn_c: float = 80.0
    cpu_temp_crit_c: float = 92.0
    gpu_temp_warn_c: float = 80.0
    gpu_temp_crit_c: float = 90.0
    ram_warn_percent: float = 85.0
    ram_crit_percent: float = 95.0
    disk_warn_percent: float = 85.0
    disk_crit_percent: float = 95.0
    alert_thermal_throttling: bool = True
    alert_fan_abnormal: bool = True
    fan_max_rpm: int = 6500
    fan_zero_temp_c: float = 70.0
    in_app_banner: bool = True
    desktop_notifications: bool = False
    muted: bool = False
    cooldown_seconds: int = 60

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: object) -> "AlertPreferences":
        if not isinstance(raw, dict):
            return cls()
        cpu_warn = clamp_float(raw.get("cpu_temp_warn_c"), 45.0, 105.0, 80.0)
        cpu_crit = max(cpu_warn + 2.0, clamp_float(raw.get("cpu_temp_crit_c"), 50.0, 115.0, 92.0))
        gpu_warn = clamp_float(raw.get("gpu_temp_warn_c"), 45.0, 100.0, 80.0)
        gpu_crit = max(gpu_warn + 2.0, clamp_float(raw.get("gpu_temp_crit_c"), 50.0, 110.0, 90.0))
        ram_warn = clamp_float(raw.get("ram_warn_percent"), 50.0, 98.0, 85.0)
        ram_crit = max(ram_warn + 2.0, clamp_float(raw.get("ram_crit_percent"), 55.0, 99.5, 95.0))
        disk_warn = clamp_float(raw.get("disk_warn_percent"), 50.0, 98.0, 85.0)
        disk_crit = max(disk_warn + 2.0, clamp_float(raw.get("disk_crit_percent"), 55.0, 99.5, 95.0))
        return cls(
            cpu_temp_warn_c=cpu_warn,
            cpu_temp_crit_c=cpu_crit,
            gpu_temp_warn_c=gpu_warn,
            gpu_temp_crit_c=gpu_crit,
            ram_warn_percent=ram_warn,
            ram_crit_percent=ram_crit,
            disk_warn_percent=disk_warn,
            disk_crit_percent=disk_crit,
            alert_thermal_throttling=bool(raw.get("alert_thermal_throttling", True)),
            alert_fan_abnormal=bool(raw.get("alert_fan_abnormal", True)),
            fan_max_rpm=clamp_int(raw.get("fan_max_rpm"), 1500, 15000, 6500),
            fan_zero_temp_c=clamp_float(raw.get("fan_zero_temp_c"), 45.0, 95.0, 70.0),
            in_app_banner=bool(raw.get("in_app_banner", True)),
            desktop_notifications=bool(raw.get("desktop_notifications", False)),
            muted=bool(raw.get("muted", False)),
            cooldown_seconds=clamp_int(raw.get("cooldown_seconds"), 5, 3600, 60),
        )


class AlertPreferencesStore:
    """Atomic JSON persistence for AlertPreferences inside DEV UTILITIES config directory."""

    def __init__(self, path: Optional[Path] = None) -> None:
        if path is not None:
            self.path = Path(path)
        elif os.environ.get("DEV_UTILITIES_CONFIG_DIR", "").strip():
            self.path = get_config_file("alert_preferences.json")
        else:
            self.path = DEFAULT_ALERT_PREFS_PATH

    def load(self) -> AlertPreferences:
        if not self.path.is_file():
            return AlertPreferences()
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return AlertPreferences.from_dict(data)
        except (OSError, json.JSONDecodeError, ValueError):
            return AlertPreferences()

    def save(self, prefs: AlertPreferences) -> bool:
        return atomic_write_json(self.path, prefs.to_dict())


class AlertEngine:
    """Evaluates telemetry snapshots against user-configured thresholds with cooldown & history."""

    def __init__(
        self,
        store: Optional[AlertPreferencesStore] = None,
        max_history: int = 200,
        notify_fn: Optional[Callable[[AlertRecord], None]] = None,
    ) -> None:
        self._store = store if store is not None else AlertPreferencesStore()
        self._lock = threading.Lock()
        self._prefs = self._store.load()
        self._history: deque[AlertRecord] = deque(maxlen=max(20, int(max_history)))
        self._active: dict[str, AlertRecord] = {}
        self._last_fired: dict[str, tuple[float, str]] = {}
        self._seen_spinning_fans: set[str] = set()
        self._notify_fn = notify_fn if notify_fn is not None else self._send_desktop_notification

    @property
    def preferences(self) -> AlertPreferences:
        with self._lock:
            return AlertPreferences.from_dict(self._prefs.to_dict())

    def update_preferences(self, prefs: AlertPreferences, persist: bool = True) -> AlertPreferences:
        clean = AlertPreferences.from_dict(prefs.to_dict())
        with self._lock:
            self._prefs = clean
        if persist:
            self._store.save(clean)
        return clean

    def active_alerts(self) -> list[AlertRecord]:
        with self._lock:
            order = {"CRIT": 0, "WARN": 1}
            return sorted(
                self._active.values(),
                key=lambda a: (order.get(a.severity, 9), -a.timestamp),
            )

    def history(self) -> list[AlertRecord]:
        with self._lock:
            return list(reversed(self._history))

    def unacknowledged_count(self) -> int:
        with self._lock:
            return sum(1 for a in self._active.values() if not a.acknowledged)

    def acknowledge_all(self) -> None:
        with self._lock:
            self._active = {
                k: AlertRecord(
                    alert_key=a.alert_key,
                    timestamp=a.timestamp,
                    severity=a.severity,
                    category=a.category,
                    title=a.title,
                    message=a.message,
                    metric_value=a.metric_value,
                    threshold_value=a.threshold_value,
                    acknowledged=True,
                )
                for k, a in self._active.items()
            }
            self._history = deque(
                (
                    AlertRecord(
                        alert_key=a.alert_key,
                        timestamp=a.timestamp,
                        severity=a.severity,
                        category=a.category,
                        title=a.title,
                        message=a.message,
                        metric_value=a.metric_value,
                        threshold_value=a.threshold_value,
                        acknowledged=True,
                    )
                    for a in self._history
                ),
                maxlen=self._history.maxlen,
            )

    def clear_history(self) -> None:
        with self._lock:
            self._history.clear()

    def evaluate(self, snapshot: SystemSnapshot) -> list[AlertRecord]:
        """Evaluate a snapshot and return newly triggered/escalated AlertRecords."""
        with self._lock:
            prefs = self._prefs

        now = snapshot.timestamp if snapshot.timestamp else time.time()
        candidates: list[AlertRecord] = []

        # 1. CPU Temperature
        cpu_t = snapshot.cpu.temperature_c
        if cpu_t is not None:
            if cpu_t >= prefs.cpu_temp_crit_c:
                candidates.append(
                    AlertRecord(
                        alert_key="cpu_temp",
                        timestamp=now,
                        severity="CRIT",
                        category="Thermal",
                        title="Critical CPU Temperature",
                        message=f"CPU reached {cpu_t:.0f}°C (critical threshold {prefs.cpu_temp_crit_c:.0f}°C).",
                        metric_value=f"{cpu_t:.0f}°C",
                        threshold_value=f"{prefs.cpu_temp_crit_c:.0f}°C",
                    )
                )
            elif cpu_t >= prefs.cpu_temp_warn_c:
                candidates.append(
                    AlertRecord(
                        alert_key="cpu_temp",
                        timestamp=now,
                        severity="WARN",
                        category="Thermal",
                        title="High CPU Temperature",
                        message=f"CPU reached {cpu_t:.0f}°C (warning threshold {prefs.cpu_temp_warn_c:.0f}°C).",
                        metric_value=f"{cpu_t:.0f}°C",
                        threshold_value=f"{prefs.cpu_temp_warn_c:.0f}°C",
                    )
                )

        # 2. GPU Temperature
        if snapshot.gpu.available and snapshot.gpu.temperature_c is not None:
            gpu_t = snapshot.gpu.temperature_c
            if gpu_t >= prefs.gpu_temp_crit_c:
                candidates.append(
                    AlertRecord(
                        alert_key="gpu_temp",
                        timestamp=now,
                        severity="CRIT",
                        category="Thermal",
                        title="Critical GPU Temperature",
                        message=f"NVIDIA GPU reached {gpu_t:.0f}°C (critical threshold {prefs.gpu_temp_crit_c:.0f}°C).",
                        metric_value=f"{gpu_t:.0f}°C",
                        threshold_value=f"{prefs.gpu_temp_crit_c:.0f}°C",
                    )
                )
            elif gpu_t >= prefs.gpu_temp_warn_c:
                candidates.append(
                    AlertRecord(
                        alert_key="gpu_temp",
                        timestamp=now,
                        severity="WARN",
                        category="Thermal",
                        title="High GPU Temperature",
                        message=f"NVIDIA GPU reached {gpu_t:.0f}°C (warning threshold {prefs.gpu_temp_warn_c:.0f}°C).",
                        metric_value=f"{gpu_t:.0f}°C",
                        threshold_value=f"{prefs.gpu_temp_warn_c:.0f}°C",
                    )
                )

        # 3. RAM Usage
        if snapshot.memory is not None:
            ram_p = snapshot.memory.percent
            if ram_p >= prefs.ram_crit_percent:
                candidates.append(
                    AlertRecord(
                        alert_key="ram_usage",
                        timestamp=now,
                        severity="CRIT",
                        category="Memory",
                        title="Critical Memory Pressure",
                        message=f"System RAM is at {ram_p:.1f}% (critical threshold {prefs.ram_crit_percent:.0f}%).",
                        metric_value=f"{ram_p:.1f}%",
                        threshold_value=f"{prefs.ram_crit_percent:.0f}%",
                    )
                )
            elif ram_p >= prefs.ram_warn_percent:
                candidates.append(
                    AlertRecord(
                        alert_key="ram_usage",
                        timestamp=now,
                        severity="WARN",
                        category="Memory",
                        title="High Memory Usage",
                        message=f"System RAM is at {ram_p:.1f}% (warning threshold {prefs.ram_warn_percent:.0f}%).",
                        metric_value=f"{ram_p:.1f}%",
                        threshold_value=f"{prefs.ram_warn_percent:.0f}%",
                    )
                )

        # 4. Disk Space
        for disk in snapshot.disks:
            if disk.total_bytes < 256 * 1024 * 1024 and disk.mountpoint != "/":
                continue
            key = f"disk:{disk.mountpoint}"
            if disk.percent >= prefs.disk_crit_percent:
                candidates.append(
                    AlertRecord(
                        alert_key=key,
                        timestamp=now,
                        severity="CRIT",
                        category="Storage",
                        title=f"Critical Disk Space ({disk.mountpoint})",
                        message=f"Volume {disk.mountpoint} is {disk.percent:.1f}% full (critical {prefs.disk_crit_percent:.0f}%).",
                        metric_value=f"{disk.percent:.1f}%",
                        threshold_value=f"{prefs.disk_crit_percent:.0f}%",
                    )
                )
            elif disk.percent >= prefs.disk_warn_percent:
                candidates.append(
                    AlertRecord(
                        alert_key=key,
                        timestamp=now,
                        severity="WARN",
                        category="Storage",
                        title=f"Low Disk Space ({disk.mountpoint})",
                        message=f"Volume {disk.mountpoint} is {disk.percent:.1f}% full (warning {prefs.disk_warn_percent:.0f}%).",
                        metric_value=f"{disk.percent:.1f}%",
                        threshold_value=f"{prefs.disk_warn_percent:.0f}%",
                    )
                )

        # 5. Thermal Throttling
        if prefs.alert_thermal_throttling:
            if snapshot.cpu.throttling_active is True:
                candidates.append(
                    AlertRecord(
                        alert_key="cpu_throttle",
                        timestamp=now,
                        severity="CRIT",
                        category="Throttling",
                        title="CPU Thermal Throttling Active",
                        message="Kernel reported active CPU thermal throttling events.",
                        metric_value="Active",
                        threshold_value="0 events",
                    )
                )
            if snapshot.gpu.available and snapshot.gpu.thermal_throttling is True:
                candidates.append(
                    AlertRecord(
                        alert_key="gpu_throttle",
                        timestamp=now,
                        severity="CRIT",
                        category="Throttling",
                        title="GPU Thermal Throttling Active",
                        message="NVIDIA GPU clocks are being reduced due to thermal limits.",
                        metric_value="Active",
                        threshold_value="Nominal",
                    )
                )

        # 6. Abnormal Fan Behavior
        if prefs.alert_fan_abnormal and snapshot.fans:
            max_temp = max(
                (
                    t
                    for t in (
                        snapshot.cpu.temperature_c,
                        snapshot.gpu.temperature_c if snapshot.gpu.available else None,
                    )
                    if t is not None
                ),
                default=None,
            )
            nonzero_fans = 0
            for fan in snapshot.fans:
                fan_id = f"{fan.group}:{fan.label}"
                if fan.rpm > 0:
                    nonzero_fans += 1
                    with self._lock:
                        self._seen_spinning_fans.add(fan_id)
                if fan.rpm > prefs.fan_max_rpm:
                    candidates.append(
                        AlertRecord(
                            alert_key=f"fan_high:{fan_id}",
                            timestamp=now,
                            severity="WARN",
                            category="Cooling",
                            title=f"Abnormal Fan Speed ({fan.label})",
                            message=f"{fan.group} · {fan.label} reached {fan.rpm} RPM (limit {prefs.fan_max_rpm} RPM).",
                            metric_value=f"{fan.rpm} RPM",
                            threshold_value=f"{prefs.fan_max_rpm} RPM",
                        )
                    )
                else:
                    with self._lock:
                        seen_spinning = fan_id in self._seen_spinning_fans
                    if (
                        fan.rpm == 0
                        and seen_spinning
                        and max_temp is not None
                        and max_temp >= prefs.fan_zero_temp_c
                    ):
                        candidates.append(
                            AlertRecord(
                                alert_key=f"fan_zero:{fan_id}",
                                timestamp=now,
                                severity="CRIT",
                                category="Cooling",
                                title=f"Fan Stopped Under Load ({fan.label})",
                                message=f"{fan.group} · {fan.label} dropped to 0 RPM while system temperature is {max_temp:.0f}°C.",
                                metric_value="0 RPM",
                                threshold_value=f">0 RPM @ {prefs.fan_zero_temp_c:.0f}°C",
                            )
                        )
            if nonzero_fans == 0 and max_temp is not None and max_temp >= prefs.fan_zero_temp_c:
                candidates.append(
                    AlertRecord(
                        alert_key="fan_all_zero",
                        timestamp=now,
                        severity="CRIT",
                        category="Cooling",
                        title="Cooling Fan Failure Warning",
                        message=f"All {len(snapshot.fans)} detected fans report 0 RPM at {max_temp:.0f}°C.",
                        metric_value="0 RPM",
                        threshold_value=f">0 RPM @ {prefs.fan_zero_temp_c:.0f}°C",
                    )
                )

        newly_fired: list[AlertRecord] = []
        current_keys = {c.alert_key for c in candidates}

        with self._lock:
            for old_key in list(self._active.keys()):
                if old_key not in current_keys:
                    del self._active[old_key]

            for alert in candidates:
                prev_active = self._active.get(alert.alert_key)
                last_info = self._last_fired.get(alert.alert_key)
                escalated = last_info is not None and last_info[1] == "WARN" and alert.severity == "CRIT"
                cooldown_elapsed = last_info is None or (now - last_info[0]) >= prefs.cooldown_seconds

                if escalated or cooldown_elapsed:
                    self._active[alert.alert_key] = alert
                    self._history.append(alert)
                    self._last_fired[alert.alert_key] = (now, alert.severity)
                    newly_fired.append(alert)
                elif prev_active is not None:
                    self._active[alert.alert_key] = AlertRecord(
                        alert_key=alert.alert_key,
                        timestamp=prev_active.timestamp,
                        severity=alert.severity,
                        category=alert.category,
                        title=alert.title,
                        message=alert.message,
                        metric_value=alert.metric_value,
                        threshold_value=alert.threshold_value,
                        acknowledged=prev_active.acknowledged,
                    )

            should_notify = not prefs.muted and prefs.desktop_notifications

        if should_notify and newly_fired:
            for item in newly_fired:
                try:
                    self._notify_fn(item)
                except Exception:
                    pass

        return newly_fired

    @staticmethod
    def _send_desktop_notification(alert: AlertRecord) -> None:
        notify_bin = shutil.which("notify-send")
        if not notify_bin:
            return
        urgency = "critical" if alert.severity == "CRIT" else "normal"
        try:
            subprocess.Popen(
                [
                    notify_bin,
                    "-a",
                    "DEV UTILITIES",
                    "-u",
                    urgency,
                    f"DEV UTILITIES — {alert.title}",
                    alert.message,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            pass


# ============================================================================
# Rolling Telemetry History Buffer
# ============================================================================

class TelemetryHistory:
    """Thread-safe rolling deque(maxlen=60) history for live sparklines and metric charts."""

    SERIES_KEYS: tuple[str, ...] = (
        "cpu",
        "ram",
        "gpu",
        "gpu_vram",
        "disk_read",
        "disk_write",
        "net_down",
        "net_up",
        "cpu_freq",
        "load_1m",
    )

    _ALIASES: dict[str, str] = {
        "memory": "ram",
        "gpu_util": "gpu",
        "gpu_mem": "gpu_vram",
    }

    def __init__(self, maxlen: int = 60, *, max_points: Optional[int] = None) -> None:
        cap = int(max_points) if max_points is not None else int(maxlen)
        self.maxlen = max(2, cap)
        self._lock = threading.Lock()
        self._snapshots: deque[SystemSnapshot] = deque(maxlen=self.maxlen)
        self._series: dict[str, deque[float]] = {
            key: deque(maxlen=self.maxlen) for key in self.SERIES_KEYS
        }

    def append(self, snapshot: SystemSnapshot) -> None:
        """Append values from a SystemSnapshot into the rolling history buffers."""
        cpu_val = float(snapshot.cpu.percent) if snapshot.cpu.percent is not None else 0.0
        ram_val = float(snapshot.memory.percent) if snapshot.memory is not None else 0.0
        gpu_val = (
            float(snapshot.gpu.utilization_percent)
            if snapshot.gpu.available and snapshot.gpu.utilization_percent is not None
            else 0.0
        )
        gpu_vram_val = (
            float(snapshot.gpu.memory_percent)
            if snapshot.gpu.available and snapshot.gpu.memory_percent is not None
            else 0.0
        )
        disk_read_val = (
            float(snapshot.disk_io.read_bytes_per_sec)
            if snapshot.disk_io is not None and snapshot.disk_io.read_bytes_per_sec is not None
            else 0.0
        )
        disk_write_val = (
            float(snapshot.disk_io.write_bytes_per_sec)
            if snapshot.disk_io is not None and snapshot.disk_io.write_bytes_per_sec is not None
            else 0.0
        )
        net_down_val = (
            float(snapshot.network.download_bytes_per_sec)
            if snapshot.network is not None and snapshot.network.download_bytes_per_sec is not None
            else 0.0
        )
        net_up_val = (
            float(snapshot.network.upload_bytes_per_sec)
            if snapshot.network is not None and snapshot.network.upload_bytes_per_sec is not None
            else 0.0
        )
        cpu_freq_val = (
            float(snapshot.cpu.freq_current_mhz)
            if snapshot.cpu.freq_current_mhz is not None
            else 0.0
        )
        load_1m_val = (
            float(snapshot.cpu.load_avg[0])
            if snapshot.cpu.load_avg is not None and len(snapshot.cpu.load_avg) > 0
            else 0.0
        )

        with self._lock:
            self._snapshots.append(snapshot)
            self._series["cpu"].append(cpu_val)
            self._series["ram"].append(ram_val)
            self._series["gpu"].append(gpu_val)
            self._series["gpu_vram"].append(gpu_vram_val)
            self._series["disk_read"].append(disk_read_val)
            self._series["disk_write"].append(disk_write_val)
            self._series["net_down"].append(net_down_val)
            self._series["net_up"].append(net_up_val)
            self._series["cpu_freq"].append(cpu_freq_val)
            self._series["load_1m"].append(load_1m_val)

    def record(self, snapshot: SystemSnapshot) -> None:
        """Alias for append()."""
        self.append(snapshot)

    def series(self, key: str) -> list[float]:
        """Return a thread-safe shallow copy of a named history series."""
        resolved = self._ALIASES.get(key, key)
        with self._lock:
            buf = self._series.get(resolved)
            return list(buf) if buf is not None else []

    def snapshots(self) -> list[SystemSnapshot]:
        """Return a thread-safe copy of stored SystemSnapshots."""
        with self._lock:
            return list(self._snapshots)

    def clear(self) -> None:
        with self._lock:
            self._snapshots.clear()
            for buf in self._series.values():
                buf.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._snapshots)


# ============================================================================
# Unified System Diagnostics
# ============================================================================

def run_system_diagnostics(
    snapshot: Optional[SystemSnapshot],
    alerts: Iterable[AlertRecord] = (),
    ollama_state: Optional[str] = None,
) -> SystemDiagnosticReport:
    """Generate a grounded, non-fabricated system diagnostic report from live telemetry."""
    if snapshot is None:
        return SystemDiagnosticReport(
            generated_at=time.time(),
            hostname=platform.node() or "Unknown",
            overall_status="ATTENTION",
            summary="Telemetry initializing.",
            checks=(
                DiagnosticCheckItem(
                    subsystem="Telemetry",
                    status="INFO",
                    headline="Waiting for initial telemetry snapshot",
                    details="Monitoring workers have not produced the first reading yet.",
                ),
            ),
        )

    now = snapshot.timestamp if snapshot.timestamp else time.time()
    hostname = snapshot.system.hostname or platform.node() or "Unknown"
    checks: list[DiagnosticCheckItem] = []

    # 1. CPU & Thermals
    cpu = snapshot.cpu
    cpu_st = "OK"
    if cpu.throttling_active is True:
        cpu_st = "CRIT"
    elif (cpu.temperature_c is not None and cpu.temperature_c >= 85.0) or (
        cpu.percent is not None and cpu.percent >= 92.0
    ):
        cpu_st = "WARN"
    checks.append(
        DiagnosticCheckItem(
            subsystem="CPU & Thermals",
            status=cpu_st,
            headline=f"Load {format_percent(cpu.percent)} · Clock {format_clock(cpu.freq_current_mhz)} · Temp {format_temp(cpu.temperature_c)}",
            details=(
                f"Throttling: {cpu.throttle_status or 'Unavailable'} · Power: "
                f"{format_power(cpu.power_watts) if cpu.power_watts is not None else (cpu.power_status or 'Unavailable')}"
            ),
        )
    )

    # 2. Memory & Swap
    if snapshot.memory is not None:
        m = snapshot.memory
        mem_st = "CRIT" if m.percent >= 95.0 else ("WARN" if m.percent >= 85.0 else "OK")
        sw_txt = (
            f"Swap {snapshot.swap.percent:.0f}% ({format_bytes_gb(snapshot.swap.used_bytes)}/{format_bytes_gb(snapshot.swap.total_bytes)})"
            if snapshot.swap and snapshot.swap.available and snapshot.swap.percent is not None
            else "Swap unavailable"
        )
        checks.append(
            DiagnosticCheckItem(
                subsystem="Memory & Swap",
                status=mem_st,
                headline=f"RAM {m.percent:.1f}% ({format_bytes_gb(m.used_bytes)} / {format_bytes_gb(m.total_bytes)})",
                details=f"Available: {format_bytes_gb(m.available_bytes)} · {sw_txt}",
            )
        )
    else:
        checks.append(
            DiagnosticCheckItem(
                subsystem="Memory & Swap",
                status="INFO",
                headline="Memory metrics unavailable",
                details="Could not read virtual_memory.",
            )
        )

    # 3. GPU Accelerator
    gpu = snapshot.gpu
    if gpu.available:
        gpu_st = (
            "CRIT"
            if gpu.thermal_throttling is True
            else ("WARN" if (gpu.temperature_c is not None and gpu.temperature_c >= 85.0) else "OK")
        )
        ff = getattr(gpu, "form_factor", "Discrete GPU") or "Discrete GPU"
        vram_txt = (
            f"VRAM {format_percent(gpu.memory_percent, 0)}"
            if gpu.memory_total_mb is not None
            else "Memory: Shared System RAM"
        )
        sec_gpus = getattr(gpu, "secondary_gpus", ()) or ()
        sec_txt = f" · Secondary: {', '.join(sec_gpus)}" if sec_gpus else ""
        checks.append(
            DiagnosticCheckItem(
                subsystem="GPU Accelerator",
                status=gpu_st,
                headline=(
                    f"{gpu.name or 'GPU'} [{ff}] · Load {format_percent(gpu.utilization_percent, 0)} · "
                    f"Temp {format_temp(gpu.temperature_c)}"
                ),
                details=(
                    f"{vram_txt} · Clock {format_clock_mhz(gpu.clock_graphics_mhz)} · "
                    f"Power {format_power(gpu.power_draw_watts, gpu.power_limit_watts)} · "
                    f"Driver {gpu.driver_version or 'N/A'}{sec_txt}"
                ),
            )
        )
    else:
        checks.append(
            DiagnosticCheckItem(
                subsystem="GPU Accelerator",
                status="INFO",
                headline="No active GPU accelerator detected",
                details=gpu.reason or "System operating in CPU-only mode.",
            )
        )

    # 4. Storage & SMART
    disk_st = "OK"
    disk_headlines: list[str] = []
    for d in snapshot.disks:
        if d.percent >= 95.0:
            disk_st = "CRIT"
        elif d.percent >= 85.0 and disk_st == "OK":
            disk_st = "WARN"
        disk_headlines.append(f"{d.mountpoint} {d.percent:.0f}%")
    smart_notes: list[str] = []
    for drv in snapshot.drives:
        if drv.smart_passed is False:
            disk_st = "CRIT"
            smart_notes.append(f"{drv.name}: SMART FAILED")
        elif drv.permission_required:
            smart_notes.append(f"{drv.name}: SMART requires root/disk")
        elif drv.smart_passed is True:
            smart_notes.append(f"{drv.name}: SMART PASSED")
    checks.append(
        DiagnosticCheckItem(
            subsystem="Storage & SMART",
            status=disk_st,
            headline=" · ".join(disk_headlines) if disk_headlines else "No mounted volumes",
            details=" · ".join(smart_notes) if smart_notes else "Physical drive SMART status not reported.",
        )
    )

    # 5. Cooling & Battery
    if snapshot.battery.available and snapshot.battery.health_percent is not None:
        b_st = "WARN" if snapshot.battery.health_percent < 70.0 else "OK"
        batt_txt = f"Battery {format_percent(snapshot.battery.percent, 0)} (Health {snapshot.battery.health_percent:.1f}%)"
    elif snapshot.battery.available:
        b_st = "OK"
        batt_txt = f"Battery {format_percent(snapshot.battery.percent, 0)}"
    else:
        b_st = "INFO"
        batt_txt = "No battery detected"
    fan_txt = (
        f"{len(snapshot.fans)} fan(s), max {max(f.rpm for f in snapshot.fans):,} RPM"
        if snapshot.fans
        else "No system fan sensors"
    )
    checks.append(
        DiagnosticCheckItem(
            subsystem="Cooling & Battery",
            status=b_st,
            headline=fan_txt,
            details=batt_txt,
        )
    )

    # 6. Network & Latency
    net = snapshot.network
    if net is not None:
        up_ifaces = [i.name for i in net.interfaces if i.is_up]
        lat = getattr(net, "latency", None)
        if lat is not None and lat.rtt_ms is not None:
            lat_txt = f"Gateway latency {lat.rtt_ms:.1f} ms ({lat.target})"
            net_st = "WARN" if lat.rtt_ms > 150.0 else "OK"
        elif lat is not None:
            lat_txt = f"Latency {lat.status} ({lat.target})"
            net_st = "INFO"
        else:
            lat_txt = "Latency probe idle"
            net_st = "OK" if up_ifaces else "INFO"
        checks.append(
            DiagnosticCheckItem(
                subsystem="Network & Latency",
                status=net_st,
                headline=f"{len(up_ifaces)} active adapter(s) · {len(net.connections)} socket(s)",
                details=lat_txt,
            )
        )

    # 7. Active Alerts
    alert_list = list(alerts)
    if alert_list:
        has_crit = any(a.severity == "CRIT" for a in alert_list)
        checks.append(
            DiagnosticCheckItem(
                subsystem="Alert Intelligence",
                status="CRIT" if has_crit else "WARN",
                headline=f"{len(alert_list)} active threshold alert(s)",
                details="; ".join(a.title for a in alert_list[:3]),
            )
        )
    else:
        checks.append(
            DiagnosticCheckItem(
                subsystem="Alert Intelligence",
                status="OK",
                headline="No active alerts",
                details="All thermal, memory, storage, throttling & fan thresholds are nominal.",
            )
        )

    # 8. Optional Local AI / Ollama Status
    if ollama_state:
        checks.append(
            DiagnosticCheckItem(
                subsystem="Local AI Engine",
                status="OK" if ollama_state.strip().lower() in ("ready", "online", "running", "active") else "INFO",
                headline=f"Ollama state: {ollama_state.upper()}",
                details="Optional local assistant; core DEV UTILITIES monitoring is independent of Ollama.",
            )
        )

    crit_cnt = sum(1 for c in checks if c.status == "CRIT")
    warn_cnt = sum(1 for c in checks if c.status == "WARN")
    if crit_cnt > 0:
        overall = "WARNING"
        summary = f"{crit_cnt} critical finding(s) and {warn_cnt} warning(s) detected."
    elif warn_cnt > 0:
        overall = "ATTENTION"
        summary = f"{warn_cnt} warning(s) detected; no critical hardware faults."
    else:
        overall = "HEALTHY"
        summary = (
            f"All {len(checks)} checked subsystems are nominal "
            f"(Uptime {format_uptime(snapshot.system.uptime_seconds)})."
        )

    return SystemDiagnosticReport(
        generated_at=now,
        hostname=hostname,
        overall_status=overall,
        summary=summary,
        checks=tuple(checks),
    )


def format_diagnostic_report_text(
    report: SystemDiagnosticReport,
    snapshot: Optional[SystemSnapshot] = None,
    deep_analysis: Optional[DeepHealthAnalysis] = None,
) -> str:
    """Render a plain-text diagnostic report suitable for saving or sharing."""
    ts = format_timestamp(report.generated_at)
    lines = [
        "DEV UTILITIES — SYSTEM DIAGNOSTIC REPORT",
        f"Generated: {ts}",
        f"Host: {report.hostname}",
    ]
    if snapshot is not None:
        sys_info = snapshot.system
        lines.append(
            f"Platform: {sys_info.os_name} · Kernel {sys_info.kernel} · Uptime {format_uptime(sys_info.uptime_seconds)}"
        )
    lines.extend(
        [
            f"Overall Status: {report.overall_status}",
            f"Summary: {report.summary}",
            "-" * 60,
        ]
    )
    for item in report.checks:
        lines.append(f"[{item.status:4s}] {item.subsystem}: {item.headline}")
        lines.append(f"       {item.details}")
    if deep_analysis is not None:
        lines.extend(
            [
                "",
                "=" * 60,
                f"DEEP HARDWARE, FAN, THERMAL & SERVICE ANALYSIS — SCORE {deep_analysis.health_score}/100 ({deep_analysis.overall_verdict})",
                deep_analysis.summary,
                "-" * 60,
            ]
        )
        for f in deep_analysis.findings:
            lines.append(f"[{f.severity:9s}] {f.category} · {f.component}")
            lines.append(f"            Observed: {f.observation}")
            lines.append(f"            Action:   {f.recommendation}")
    return "\n".join(lines) + "\n"


# ============================================================================
# User-Curated App & Service Freeze Profiles (Studio / Gamer / Developer)
# ============================================================================

PROTECTED_PROCESS_EXACT = frozenset(
    {
        "init",
        "systemd",
        "kthreadd",
        "dbus-daemon",
        "dbus-broker",
        "dbus-broker-launch",
        "pipewire",
        "pipewire-pulse",
        "wireplumber",
        "pulseaudio",
        "kwin_wayland",
        "kwin_x11",
        "kwin_wayland_wrapper",
        "plasmashell",
        "ksmserver",
        "kded5",
        "kded6",
        "gnome-shell",
        "mutter",
        "xorg",
        "xwayland",
        "sddm",
        "gdm",
        "gdm3",
        "lightdm",
        "networkmanager",
        "wpa_supplicant",
        "polkitd",
        "sshd",
        "ssh-agent",
        "gpg-agent",
        "tailscaled",
        "ollama",
        "dev-utilities",
        "utilities_ui.py",
        "utilityctl.py",
        "devbrain-pulse",
        "dev-pulse",
        "dev-center",
        "syncthing",
        "aria2c",
        "smbd",
        "nfsd",
        "antigravity",
        "codex",
    }
)

PROTECTED_SUBSTRINGS: tuple[str, ...] = (
    "xdg-desktop-portal",
    "polkit-kde-authentication",
    "polkit-gnome-authentication",
    "kwalletd",
    "gnome-keyring",
    "dev-utilities-watch",
    "at-spi-bus",
    "at-spi2-registryd",
    "dconf-service",
    "gvfsd",
    "kactivitymanagerd",
    "powerdevil",
    "org_kde_powerdevil",
    "gnome-session",
    "plasma_session",
)


def is_target_freeze_protected(
    kind: str,
    identifier: str,
    *,
    cmdline: str = "",
    pid: Optional[int] = None,
) -> tuple[bool, str]:
    """Check whether a process or systemd user service is protected system/desktop infrastructure."""
    ident = (identifier or "").strip()
    if not ident:
        return (True, "Empty process or service name.")
    low = ident.lower()
    base = Path(low.split()[0]).name
    if pid is not None and (pid <= 2 or pid in (os.getpid(), os.getppid())):
        return (True, "Active DEV UTILITIES or kernel PID stays protected.")
    if base in PROTECTED_PROCESS_EXACT or low in PROTECTED_PROCESS_EXACT:
        return (True, f"'{ident}' is core OS, desktop, audio, network, or DEV infrastructure and cannot be frozen.")
    for sub in PROTECTED_SUBSTRINGS:
        if sub in low or (cmdline and sub in cmdline.lower()):
            return (True, f"'{ident}' is a protected desktop session component ({sub}).")
    if cmdline:
        cmd_low = cmdline.lower()
        if "utilities_ui.py" in cmd_low or "utilities_hud.py" in cmd_low or "utilityctl.py" in cmd_low:
            return (True, "DEV UTILITIES cannot freeze itself.")
    if kind == "service":
        for bad_svc in (
            "dbus",
            "pipewire",
            "wireplumber",
            "pulseaudio",
            "plasma-",
            "xdg-desktop-portal",
            "gnome-session",
            "ssh",
            "gpg-agent",
            "gvfs",
            "dconf",
            "dev-utilities",
            "dev-pulse",
            "devbrain-pulse",
            "syncthing",
        ):
            if bad_svc in low:
                return (True, f"Service '{ident}' is protected session/infrastructure and stays active.")
    return (False, "Eligible user app/service — safe to freeze and auto-thaw.")


DEFAULT_FREEZE_PROFILES: tuple[FreezeProfile, ...] = (
    FreezeProfile(
        name="Studio",
        description="Audio, Video & 3D Production — freezes game launchers, chat apps & background indexers while keeping GPU/audio pipelines responsive.",
        power_mode="performance",
        targets=(
            FreezeTarget("process", "steam", "Steam Client"),
            FreezeTarget("process", "lutris", "Lutris Launcher"),
            FreezeTarget("process", "discord", "Discord"),
            FreezeTarget("service", "tracker-miner-fs-3.service", "GNOME File Indexer (tracker-miner-fs-3)"),
            FreezeTarget("service", "app-org.kde.discover.notifier@autostart.service", "KDE Discover Update Notifier"),
        ),
        builtin=True,
    ),
    FreezeProfile(
        name="Gamer",
        description="Low-Latency Gaming — freezes heavy web browsers, code editors & background indexers to free RAM and prevent frame-time spikes.",
        power_mode="performance",
        targets=(
            FreezeTarget("process", "code", "VS Code"),
            FreezeTarget("process", "slack", "Slack"),
            FreezeTarget("process", "thunderbird", "Thunderbird Mail"),
            FreezeTarget("service", "tracker-miner-fs-3.service", "GNOME File Indexer (tracker-miner-fs-3)"),
            FreezeTarget("service", "app-org.kde.discover.notifier@autostart.service", "KDE Discover Update Notifier"),
        ),
        builtin=True,
    ),
    FreezeProfile(
        name="Developer",
        description="Code, Builds & Local LLM Runs — freezes game launchers, media players & distractions during heavy compilation and AI inference.",
        power_mode="performance",
        targets=(
            FreezeTarget("process", "steam", "Steam Client"),
            FreezeTarget("process", "vlc", "VLC Media Player"),
            FreezeTarget("process", "elisa", "Elisa Music Player"),
            FreezeTarget("process", "discord", "Discord"),
            FreezeTarget("service", "app-org.kde.discover.notifier@autostart.service", "KDE Discover Update Notifier"),
        ),
        builtin=True,
    ),
)

_ATEEXIT_REGISTERED_MANAGERS: set[int] = set()


class FreezeProfileManager:
    """Manages Studio / Gamer / Developer & custom app/service freeze profiles with crash-safe auto-thaw."""

    def __init__(
        self,
        config_path: Optional[Path] = None,
        session_path: Optional[Path] = None,
        psutil_module=psutil,
        subprocess_run: Callable = subprocess.run,
    ) -> None:
        self.config_path = Path(config_path) if config_path is not None else get_config_file("freeze_profiles.json")
        self.session_path = (
            Path(session_path)
            if session_path is not None
            else (get_runtime_dir() / "freeze_profile_session.json")
        )
        self._psutil = psutil_module
        self._run = subprocess_run
        self._lock = threading.RLock()
        self._profiles: dict[str, FreezeProfile] = {}
        self._load_profiles()
        self._recover_stale_session_if_needed()

    def _load_profiles(self) -> None:
        with self._lock:
            loaded: dict[str, FreezeProfile] = {}
            if self.config_path.is_file():
                try:
                    raw = json.loads(self.config_path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict) and isinstance(raw.get("profiles"), list):
                        for entry in raw["profiles"]:
                            fp = FreezeProfile.from_dict(entry)
                            if fp is not None:
                                loaded[fp.name] = fp
                except (OSError, json.JSONDecodeError, ValueError):
                    loaded = {}
            if not loaded:
                for preset in DEFAULT_FREEZE_PROFILES:
                    loaded[preset.name] = preset
                self._profiles = loaded
                self._save_profiles()
            else:
                self._profiles = loaded

    def _save_profiles(self) -> bool:
        with self._lock:
            payload = {
                "version": 1,
                "profiles": [p.to_dict() for p in self._profiles.values()],
            }
            return atomic_write_json(self.config_path, payload, mode=0o600)

    def list_profiles(self) -> list[FreezeProfile]:
        with self._lock:
            order = {"Studio": 0, "Gamer": 1, "Developer": 2}
            return sorted(
                self._profiles.values(),
                key=lambda p: (order.get(p.name, 99), p.name.casefold()),
            )

    def get_profile(self, name: str) -> Optional[FreezeProfile]:
        with self._lock:
            for k, p in self._profiles.items():
                if k.casefold() == (name or "").strip().casefold():
                    return p
            return None

    def create_profile(
        self,
        name: str,
        description: str = "",
        power_mode: str = "performance",
        initial_targets: Sequence[FreezeTarget] = (),
    ) -> tuple[bool, str]:
        clean_name = " ".join((name or "").split())[:55]
        if not clean_name:
            return (False, "Enter a profile name between 1 and 55 characters.")
        with self._lock:
            if self.get_profile(clean_name) is not None:
                return (False, f"A freeze profile named '{clean_name}' already exists.")
            pm = power_mode if power_mode in ("performance", "balanced", "power-saver", "keep") else "performance"
            desc = (description or f"Custom app & service freeze profile ({clean_name}).").strip()[:240]
            fp = FreezeProfile(
                name=clean_name,
                description=desc,
                power_mode=pm,
                targets=tuple(initial_targets),
                builtin=False,
            )
            self._profiles[clean_name] = fp
            self._save_profiles()
            return (True, f"Created freeze profile '{clean_name}'.")

    def set_profile_power_mode(self, profile_name: str, power_mode: str) -> tuple[bool, str]:
        pm = (power_mode or "").strip().lower()
        if pm not in ("performance", "balanced", "power-saver", "keep"):
            return (False, f"Unsupported power mode '{power_mode}'.")
        with self._lock:
            prof = self.get_profile(profile_name)
            if prof is None:
                return (False, f"Profile '{profile_name}' not found.")
            updated = replace(prof, power_mode=pm)
            self._profiles[prof.name] = updated
            self._save_profiles()
            return (True, f"Updated '{prof.name}' power target to {pm}.")

    def delete_profile(self, name: str) -> tuple[bool, str]:
        with self._lock:
            prof = self.get_profile(name)
            if prof is None:
                return (False, f"Profile '{name}' was not found.")
            sess = self._read_session()
            if sess.get("active_profile") == prof.name:
                self.deactivate_all()
            if len(self._profiles) <= 1:
                return (False, "Keep at least one freeze profile.")
            del self._profiles[prof.name]
            self._save_profiles()
            return (True, f"Removed freeze profile '{prof.name}'.")

    def reset_defaults(self) -> tuple[bool, str]:
        with self._lock:
            for preset in DEFAULT_FREEZE_PROFILES:
                if preset.name not in self._profiles:
                    self._profiles[preset.name] = preset
            self._save_profiles()
            return (True, "Restored Studio, Gamer, and Developer starter profiles.")

    def add_target(
        self,
        profile_name: str,
        kind: str,
        identifier: str,
        label: str = "",
    ) -> tuple[bool, str]:
        norm_kind = "service" if str(kind).strip().lower() == "service" else "process"
        clean_id = str(identifier or "").strip()
        if not clean_id:
            return (False, "Specify a process or service name to add.")
        prot, why = is_target_freeze_protected(norm_kind, clean_id)
        if prot:
            return (False, why)
        with self._lock:
            prof = self.get_profile(profile_name)
            if prof is None:
                return (False, f"Profile '{profile_name}' was not found.")
            for existing in prof.targets:
                if existing.kind == norm_kind and existing.identifier.lower() == clean_id.lower():
                    return (False, f"'{clean_id}' is already in '{prof.name}'.")
            new_target = FreezeTarget(
                kind=norm_kind,
                identifier=clean_id,
                label=(label or clean_id).strip(),
            )
            updated = replace(prof, targets=prof.targets + (new_target,))
            self._profiles[prof.name] = updated
            self._save_profiles()
            return (True, f"Added {norm_kind} '{new_target.display_label()}' to '{prof.name}' profile.")

    def remove_target(self, profile_name: str, kind: str, identifier: str) -> tuple[bool, str]:
        norm_kind = "service" if str(kind).strip().lower() == "service" else "process"
        clean_id = str(identifier or "").strip().lower()
        with self._lock:
            prof = self.get_profile(profile_name)
            if prof is None:
                return (False, f"Profile '{profile_name}' was not found.")
            kept = tuple(
                t for t in prof.targets if not (t.kind == norm_kind and t.identifier.lower() == clean_id)
            )
            if len(kept) == len(prof.targets):
                return (False, f"'{identifier}' was not in '{prof.name}'.")
            self._profiles[prof.name] = replace(prof, targets=kept)
            self._save_profiles()
            return (True, f"Removed '{identifier}' from '{prof.name}' profile.")

    def profiles_containing_process(self, proc_name: str) -> list[str]:
        low = (proc_name or "").strip().lower()
        if not low:
            return []
        with self._lock:
            hits = []
            for p in self.list_profiles():
                if any(t.kind == "process" and t.identifier.lower() == low for t in p.targets):
                    hits.append(p.name)
            return hits

    def list_user_services(self) -> list[dict]:
        """List active systemd --user services & app scopes for profile configuration."""
        systemctl_bin = shutil.which("systemctl") or "/usr/bin/systemctl"
        if not os.path.isfile(systemctl_bin):
            return []
        try:
            res = self._run(
                [
                    systemctl_bin,
                    "--user",
                    "--no-ask-password",
                    "--no-pager",
                    "list-units",
                    "--type=service,scope",
                    "--state=running",
                    "--plain",
                    "--no-legend",
                    "--full",
                ],
                capture_output=True,
                text=True,
                timeout=2.2,
                check=False,
            )
        except Exception:
            return []
        if res.returncode != 0:
            return []
        items: list[dict] = []
        for raw_ln in (res.stdout or "").splitlines():
            parts = raw_ln.strip().split(None, 4)
            if len(parts) < 4:
                continue
            unit = parts[0]
            if not (unit.endswith(".service") or unit.endswith(".scope")):
                continue
            if unit.startswith("drkonqi-coredump-"):
                continue
            desc = parts[4].strip() if len(parts) >= 5 else unit
            prot, why = is_target_freeze_protected("service", unit)
            items.append(
                {
                    "unit": unit,
                    "description": desc,
                    "protected": prot,
                    "reason": why,
                }
            )
        items.sort(key=lambda d: (bool(d["protected"]), str(d["unit"]).lower()))
        return items

    def _read_session(self) -> dict:
        if not self.session_path.is_file():
            return {}
        try:
            if self.session_path.is_symlink():
                return {}
            data = json.loads(self.session_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _write_session(self, data: dict) -> None:
        try:
            _validate_runtime_dir(self.session_path.parent, create=True)
            atomic_write_json(self.session_path, data, mode=0o600)
        except Exception:
            pass

    def _recover_stale_session_if_needed(self) -> None:
        sess = self._read_session()
        if not sess or not sess.get("active_profile"):
            return
        owner_pid = sess.get("owner_pid")
        owner_ctime = sess.get("owner_create_time")
        alive = False
        if isinstance(owner_pid, int) and owner_pid > 1:
            try:
                p = self._psutil.Process(owner_pid)
                if owner_ctime is None or abs(float(p.create_time()) - float(owner_ctime)) < 1.0:
                    alive = True
            except Exception:
                alive = False
        if not alive:
            self.deactivate_all()

    def active_session_summary(self) -> dict:
        sess = self._read_session()
        active_prof = sess.get("active_profile")
        frozen_procs = list(sess.get("frozen_processes") or [])
        frozen_units = list(sess.get("frozen_units") or [])
        return {
            "active_profile": active_prof if isinstance(active_prof, str) and active_prof else None,
            "frozen_processes": frozen_procs,
            "frozen_units": frozen_units,
            "total_frozen": len(frozen_procs) + len(frozen_units),
        }

    def activate_profile(self, profile_name: str) -> tuple[bool, str]:
        """Switch to a Freeze Profile: thaws any prior profile first, then freezes matching running apps & services."""
        with self._lock:
            prof = self.get_profile(profile_name)
            if prof is None:
                return (False, f"Freeze profile '{profile_name}' not found.")

            # Always thaw previous profile session cleanly before switching
            self.deactivate_all()

            uid = os.getuid()
            self_pid = os.getpid()
            parent_pid = os.getppid()
            try:
                owner_ctime = float(self._psutil.Process(self_pid).create_time())
            except Exception:
                owner_ctime = time.time()

            proc_rules = {
                t.identifier.lower(): t for t in prof.targets if t.kind == "process"
            }
            svc_rules = [t for t in prof.targets if t.kind == "service"]

            frozen_procs: list[dict] = []
            frozen_units: list[str] = []
            skipped_notes: list[str] = []

            # 1. Freeze matching systemd --user services via cgroup freezer
            systemctl_bin = shutil.which("systemctl") or "/usr/bin/systemctl"
            if svc_rules and os.path.isfile(systemctl_bin):
                for starget in svc_rules:
                    prot, why = is_target_freeze_protected("service", starget.identifier)
                    if prot:
                        skipped_notes.append(why)
                        continue
                    try:
                        chk = self._run(
                            [systemctl_bin, "--user", "is-active", "--quiet", starget.identifier],
                            capture_output=True,
                            text=True,
                            timeout=1.5,
                            check=False,
                        )
                        if chk.returncode != 0:
                            continue
                        frz = self._run(
                            [systemctl_bin, "--user", "--no-ask-password", "freeze", starget.identifier],
                            capture_output=True,
                            text=True,
                            timeout=2.0,
                            check=False,
                        )
                        if frz.returncode == 0:
                            frozen_units.append(starget.identifier)
                    except Exception:
                        continue

            # 2. Freeze matching running user processes via SIGSTOP
            if proc_rules:
                try:
                    iterator = self._psutil.process_iter(
                        attrs=["pid", "name", "cmdline", "uids", "status", "create_time"]
                    )
                except Exception:
                    iterator = ()
                for p in iterator:
                    try:
                        info = p.info
                        pid = int(info.get("pid") or 0)
                        if pid <= 2 or pid in (self_pid, parent_pid):
                            continue
                        uids = info.get("uids")
                        p_uid = int(uids.real) if uids is not None and hasattr(uids, "real") else -1
                        if p_uid != uid:
                            continue
                        st_low = str(info.get("status") or "").lower()
                        if st_low in ("zombie", "dead"):
                            continue
                        pname = str(info.get("name") or "")
                        pname_low = pname.lower()
                        raw_cmd = info.get("cmdline") or ()
                        cmd_str = " ".join(str(x) for x in raw_cmd) if isinstance(raw_cmd, (list, tuple)) else str(raw_cmd)
                        exe_base = Path(raw_cmd[0]).name.lower() if (isinstance(raw_cmd, (list, tuple)) and raw_cmd) else ""

                        matched_rule = proc_rules.get(pname_low) or proc_rules.get(exe_base)
                        if matched_rule is None:
                            continue
                        prot, why = is_target_freeze_protected("process", pname, cmdline=cmd_str, pid=pid)
                        if prot:
                            skipped_notes.append(why)
                            continue
                        os.kill(pid, signal.SIGSTOP)
                        frozen_procs.append(
                            {
                                "pid": pid,
                                "name": pname,
                                "create_time": float(info.get("create_time") or 0.0),
                            }
                        )
                    except Exception:
                        continue

            sess_payload = {
                "active_profile": prof.name,
                "activated_at": time.time(),
                "owner_pid": self_pid,
                "owner_create_time": owner_ctime,
                "power_mode": prof.power_mode,
                "frozen_processes": frozen_procs,
                "frozen_units": frozen_units,
            }
            self._write_session(sess_payload)

            if id(self) not in _ATEEXIT_REGISTERED_MANAGERS:
                _ATEEXIT_REGISTERED_MANAGERS.add(id(self))
                atexit.register(self.deactivate_all)

            total = len(frozen_procs) + len(frozen_units)
            if total > 0:
                return (
                    True,
                    f"Profile '{prof.name}' active — froze {len(frozen_procs)} running process(es) and "
                    f"{len(frozen_units)} user service(s). All will thaw automatically on restore or close.",
                )
            return (
                True,
                f"Profile '{prof.name}' active — 0 configured target apps/services are currently running.",
            )

    def deactivate_all(self) -> tuple[bool, str]:
        """Thaw all frozen user services and resume (SIGCONT) all frozen PIDs verified by create_time."""
        with self._lock:
            sess = self._read_session()
            if not sess:
                return (True, "All freeze profile apps and services are already running.")
            prev_prof = sess.get("active_profile") or "Profile"
            restored_procs = 0
            restored_units = 0

            for entry in reversed(list(sess.get("frozen_processes") or [])):
                try:
                    pid = int(entry.get("pid") or 0)
                    saved_ct = float(entry.get("create_time") or 0.0)
                    if pid <= 2:
                        continue
                    proc = self._psutil.Process(pid)
                    if saved_ct > 0 and abs(float(proc.create_time()) - saved_ct) > 1.0:
                        continue
                    os.kill(pid, signal.SIGCONT)
                    restored_procs += 1
                except Exception:
                    continue

            systemctl_bin = shutil.which("systemctl") or "/usr/bin/systemctl"
            if os.path.isfile(systemctl_bin):
                for unit in reversed(list(sess.get("frozen_units") or [])):
                    try:
                        res = self._run(
                            [systemctl_bin, "--user", "--no-ask-password", "thaw", str(unit)],
                            capture_output=True,
                            text=True,
                            timeout=2.0,
                            check=False,
                        )
                        if res.returncode == 0:
                            restored_units += 1
                    except Exception:
                        continue

            self._write_session({"active_profile": None, "frozen_processes": [], "frozen_units": []})
            return (
                True,
                f"Deactivated '{prev_prof}' — resumed {restored_procs} process(es) and thawed {restored_units} service(s).",
            )


# ============================================================================
# Deep Hardware, Fan, Thermal & Service Failure / Improvement Analyzer
# ============================================================================

def _probe_failed_systemd_units(
    user_scope: bool,
    subprocess_run: Callable = subprocess.run,
) -> tuple[list[str], Optional[str]]:
    systemctl_bin = shutil.which("systemctl") or "/usr/bin/systemctl"
    if not os.path.isfile(systemctl_bin):
        return ([], "systemctl binary not present")
    cmd = [systemctl_bin]
    if user_scope:
        cmd.append("--user")
    cmd.extend(["--no-ask-password", "--no-pager", "--plain", "--no-legend", "--failed"])
    try:
        res = subprocess_run(cmd, capture_output=True, text=True, timeout=1.8, check=False)
    except Exception as exc:
        return ([], str(exc))
    if res.returncode != 0 and not (res.stdout or "").strip():
        return ([], (res.stderr or "").strip()[:120] or None)
    units: list[str] = []
    for ln in (res.stdout or "").splitlines():
        clean = ln.strip().lstrip("●*").strip()
        if not clean:
            continue
        parts = clean.split()
        if parts and (parts[0].endswith(".service") or "." in parts[0]):
            units.append(parts[0])
    return (units, None)


def analyze_system_health_and_improvements(
    snapshot: Optional[SystemSnapshot],
    processes: Sequence[ProcessInfo] = (),
    alerts: Iterable[AlertRecord] = (),
    *,
    ollama_state: Optional[str] = None,
    power_profile: Optional[str] = None,
    freeze_summary: Optional[dict] = None,
    subprocess_run: Callable = subprocess.run,
) -> DeepHealthAnalysis:
    """Comprehensive failure-risk and improvement audit across Services, Fans, Thermals, Hardware & DEV UTILITIES."""
    now = snapshot.timestamp if (snapshot is not None and snapshot.timestamp) else time.time()
    hostname = (snapshot.system.hostname if snapshot is not None else None) or platform.node() or "Unknown"
    if snapshot is None:
        return DeepHealthAnalysis(
            generated_at=now,
            hostname=hostname,
            health_score=100,
            overall_verdict="INITIALIZING",
            summary="Waiting for initial live telemetry snapshot to analyze hardware, fans, thermals, and services.",
            fail_risk_count=0,
            improve_count=0,
            healthy_count=0,
            findings=(),
        )

    findings: list[HealthFinding] = []
    cpu = snapshot.cpu
    gpu = snapshot.gpu

    # 1. SERVICES & PROCESS ANOMALY AUDIT (systemd system + user failed units, zombies, stuck I/O)
    sys_failed, _ = _probe_failed_systemd_units(user_scope=False, subprocess_run=subprocess_run)
    usr_failed, _ = _probe_failed_systemd_units(user_scope=True, subprocess_run=subprocess_run)

    if sys_failed:
        sample_u = ", ".join(sys_failed[:4])
        findings.append(
            HealthFinding(
                severity="FAIL_RISK",
                category="Services & Processes",
                component=f"System Services ({len(sys_failed)} failed)",
                observation=f"Failed system service unit(s): {sample_u}",
                recommendation=f"Inspect logs with 'journalctl -u {sys_failed[0]} -n 40' and restart or disable broken daemons.",
            )
        )
    if usr_failed:
        sample_u = ", ".join(usr_failed[:4])
        findings.append(
            HealthFinding(
                severity="IMPROVE",
                category="Services & Processes",
                component=f"User Services ({len(usr_failed)} failed)",
                observation=f"Failed desktop user service(s): {sample_u}",
                recommendation=f"Check 'systemctl --user status {usr_failed[0]}' or run 'systemctl --user reset-failed'.",
            )
        )

    by_pid = {p.pid: p for p in processes}
    zombies = [p for p in processes if p.status.lower() == "zombie"]
    stuck_io = [p for p in processes if p.status.lower() == "disk-sleep" and p.unresponsive]
    heavy_bg = sorted(
        [p for p in processes if p.cpu_percent >= 70.0 and p.pid != os.getpid()],
        key=lambda p: p.cpu_percent,
        reverse=True,
    )

    if zombies:
        z0 = zombies[0]
        parent = by_pid.get(z0.ppid)
        p_desc = f"{parent.name} (PID {z0.ppid})" if parent is not None else f"PPID {z0.ppid}"
        findings.append(
            HealthFinding(
                severity="IMPROVE",
                category="Services & Processes",
                component=f"Zombie Process Table ({len(zombies)} defunct)",
                observation=f"Exited process '{z0.name}' (PID {z0.pid}) has not been reaped by parent {p_desc}.",
                recommendation=f"Uses 0% CPU/RAM, but restarting parent {p_desc} clears un-reaped zombie entries.",
            )
        )
    if stuck_io:
        s0 = stuck_io[0]
        findings.append(
            HealthFinding(
                severity="FAIL_RISK",
                category="Services & Processes",
                component=f"Uninterruptible I/O Stall ({s0.name})",
                observation=f"'{s0.name}' (PID {s0.pid}) is stuck in kernel disk-sleep (D-state).",
                recommendation="Check NVMe/SATA cables, SMART media errors, or stale network (NFS/SMB) mounts.",
            )
        )
    if heavy_bg:
        h0 = heavy_bg[0]
        findings.append(
            HealthFinding(
                severity="IMPROVE",
                category="Services & Processes",
                component=f"High CPU Consumer ({h0.name})",
                observation=f"'{h0.name}' (PID {h0.pid}) is sustaining {h0.cpu_percent:.1f}% CPU ({format_bytes(h0.memory_rss_bytes)} RSS).",
                recommendation="Right-click in Processes tab to inspect, terminate, or add it to a Freeze Profile.",
            )
        )
    if not sys_failed and not usr_failed and not zombies and not stuck_io:
        findings.append(
            HealthFinding(
                severity="HEALTHY",
                category="Services & Processes",
                component="Systemd & Process Table",
                observation=f"0 failed systemd services, 0 stuck I/O tasks, {len(processes)} active processes healthy.",
                recommendation="No service intervention needed.",
            )
        )

    # 2. COOLING FANS & BEARING / AIRFLOW FAILURE ANALYSIS
    max_core_temp = max(
        [t for t in (cpu.temperature_c, gpu.temperature_c if gpu.available else None) if t is not None],
        default=None,
    )
    if snapshot.fans:
        rpms = [f.rpm for f in snapshot.fans]
        max_rpm = max(rpms)
        zero_fans = [f for f in snapshot.fans if f.rpm <= 0]
        spinning_fans = [f for f in snapshot.fans if f.rpm > 0]

        if zero_fans and max_core_temp is not None and max_core_temp >= 68.0:
            zf = zero_fans[0]
            findings.append(
                HealthFinding(
                    severity="FAIL_RISK",
                    category="Cooling & Fans",
                    component=f"{zf.group} · {zf.label}",
                    observation=f"Reports 0 RPM while system temperature is {max_core_temp:.0f} °C.",
                    recommendation="Inspect fan for seized bearing, disconnected PWM cable, or failed fan controller.",
                )
            )
        elif spinning_fans and zero_fans and max_rpm >= 3400 and (max_core_temp or 0.0) >= 62.0:
            zf = zero_fans[0]
            findings.append(
                HealthFinding(
                    severity="IMPROVE",
                    category="Cooling & Fans",
                    component=f"Fan Asymmetry ({zf.label})",
                    observation=f"Primary fan is at {max_rpm:,} RPM while '{zf.label}' is at 0 RPM ({max_core_temp:.0f} °C).",
                    recommendation="Verify whether secondary fan has a higher zero-RPM threshold or needs cleaning.",
                )
            )
        elif max_rpm >= 5000 and (cpu.percent or 0.0) < 30.0 and ((gpu.utilization_percent or 0.0) < 30.0):
            findings.append(
                HealthFinding(
                    severity="IMPROVE",
                    category="Cooling & Fans",
                    component="High Idle Fan Effort",
                    observation=f"Fans running at {max_rpm:,} RPM despite light CPU/GPU load (<30%).",
                    recommendation="Clean intake dust filters / heatsink fins or check BIOS fan curve.",
                )
            )
        else:
            findings.append(
                HealthFinding(
                    severity="HEALTHY",
                    category="Cooling & Fans",
                    component=f"{len(snapshot.fans)} Hardware Fan(s)",
                    observation=f"Active cooling nominal ({min(rpms):,}–{max_rpm:,} RPM across {len(snapshot.fans)} sensor(s)).",
                    recommendation="Fan operation and airflow response look healthy.",
                )
            )
    else:
        sev = "IMPROVE" if (max_core_temp is not None and max_core_temp >= 78.0) else "HEALTHY"
        findings.append(
            HealthFinding(
                severity=sev,
                category="Cooling & Fans",
                component="Fan Tachometer Visibility",
                observation="No Linux hwmon fan RPM tachometers exposed (common on EC-managed laptops & passive mini-PCs).",
                recommendation="Monitor CPU/GPU thermal headroom below; install vendor EC sensor module if desktop motherboard.",
            )
        )

    # 3. TEMPERATURES & THERMAL HEADROOM / PASTE DEGRADATION AUDIT
    if cpu.throttling_active is True:
        findings.append(
            HealthFinding(
                severity="FAIL_RISK",
                category="Thermals",
                component="CPU Thermal Throttling",
                observation=f"Active CPU thermal throttling ({format_temp(cpu.temperature_c)} · {cpu.throttle_status or 'throttled'}).",
                recommendation="Inspect CPU heatsink mounting pressure, dried thermal paste, or blocked exhaust vents.",
            )
        )
    elif cpu.temperature_c is not None:
        if cpu.temperature_c >= 86.0:
            findings.append(
                HealthFinding(
                    severity="FAIL_RISK",
                    category="Thermals",
                    component="CPU Package Temperature",
                    observation=f"CPU temperature is {cpu.temperature_c:.1f} °C (approaching thermal junction limit).",
                    recommendation="Improve chassis airflow, clean cooler fins, or repaste CPU thermal interface.",
                )
            )
        elif cpu.temperature_c >= 75.0 and (cpu.percent or 0.0) < 18.0:
            findings.append(
                HealthFinding(
                    severity="IMPROVE",
                    category="Thermals",
                    component="Elevated Idle CPU Temp",
                    observation=f"CPU is at {cpu.temperature_c:.1f} °C with only {format_percent(cpu.percent)} load.",
                    recommendation="High idle temperature often indicates aging thermal paste or restricted intake airflow.",
                )
            )
        else:
            findings.append(
                HealthFinding(
                    severity="HEALTHY",
                    category="Thermals",
                    component="CPU Thermal Margin",
                    observation=f"CPU at {cpu.temperature_c:.1f} °C under {format_percent(cpu.percent)} load ({format_power(cpu.power_watts)}).",
                    recommendation="CPU thermal headroom is healthy.",
                )
            )

    if gpu.available:
        if gpu.thermal_throttling is True:
            findings.append(
                HealthFinding(
                    severity="FAIL_RISK",
                    category="Thermals",
                    component=f"GPU Thermal Slowdown ({gpu.name or 'GPU'})",
                    observation=f"Driver reports active GPU thermal slowdown at {format_temp(gpu.temperature_c)}.",
                    recommendation="Clear GPU shroud/heatsink dust and ensure unobstructed case intake airflow.",
                )
            )
        elif gpu.temperature_c is not None and gpu.temperature_c >= 83.0:
            findings.append(
                HealthFinding(
                    severity="IMPROVE",
                    category="Thermals",
                    component=f"GPU Temperature ({gpu.name or 'GPU'})",
                    observation=f"GPU running warm at {gpu.temperature_c:.1f} °C ({format_power(gpu.power_draw_watts, gpu.power_limit_watts)}).",
                    recommendation="Increase GPU/case fan curve or clean GPU cooler fins.",
                )
            )
        else:
            findings.append(
                HealthFinding(
                    severity="HEALTHY",
                    category="Thermals",
                    component=gpu.name or "GPU Accelerator",
                    observation=f"GPU at {format_temp(gpu.temperature_c)} · Load {format_percent(gpu.utilization_percent, 0)} · Zero thermal slowdown.",
                    recommendation="GPU cooling and clock stability are nominal.",
                )
            )

    for sensor in snapshot.temperatures:
        if sensor.critical_c and sensor.critical_c > 0:
            margin = sensor.critical_c - sensor.current_c
            if margin <= 10.0:
                findings.append(
                    HealthFinding(
                        severity="FAIL_RISK",
                        category="Thermals",
                        component=f"{sensor.category} · {sensor.label}",
                        observation=f"{sensor.current_c:.1f} °C is within {margin:.1f} °C of critical limit ({sensor.critical_c:.0f} °C).",
                        recommendation="Reduce sustained thermal load and check cooling around this component immediately.",
                    )
                )

    # 4. STORAGE SMART WEAR, MEDIA ERRORS & HARDWARE LONGEVITY
    drive_issue_found = False
    for drv in snapshot.drives:
        if drv.smart_passed is False:
            drive_issue_found = True
            findings.append(
                HealthFinding(
                    severity="FAIL_RISK",
                    category="Storage & SMART",
                    component=f"{drv.name} ({drv.model or 'Drive'})",
                    observation="SMART self-assessment reports FAILED — imminent drive failure risk!",
                    recommendation="Back up critical data on this drive immediately and schedule replacement.",
                )
            )
        if drv.media_errors is not None and drv.media_errors > 0:
            drive_issue_found = True
            findings.append(
                HealthFinding(
                    severity="FAIL_RISK",
                    category="Storage & SMART",
                    component=f"{drv.name} Media Integrity",
                    observation=f"SMART logged {drv.media_errors} unrecovered media/data integrity error(s).",
                    recommendation="Verify backups and run 'smartctl -x /dev/" + drv.name + "' to monitor error growth.",
                )
            )
        if drv.wear_percent is not None and drv.wear_percent >= 70.0:
            drive_issue_found = True
            sev = "FAIL_RISK" if drv.wear_percent >= 90.0 else "IMPROVE"
            findings.append(
                HealthFinding(
                    severity=sev,
                    category="Storage & SMART",
                    component=f"{drv.name} Flash Wear",
                    observation=f"SSD/NVMe lifetime wear is at {drv.wear_percent:.0f}% (spare: {format_percent(drv.available_spare_percent, 0)}).",
                    recommendation="Plan replacement before reaching 100% rated TBW wear; keep verified backups.",
                )
            )
        if drv.temperature_c is not None and drv.temperature_c >= 63.0:
            drive_issue_found = True
            sev = "FAIL_RISK" if drv.temperature_c >= 72.0 else "IMPROVE"
            findings.append(
                HealthFinding(
                    severity=sev,
                    category="Storage & SMART",
                    component=f"{drv.name} NVMe Temp",
                    observation=f"Drive controller reached {drv.temperature_c:.0f} °C (NVMe throttles near 70–75 °C).",
                    recommendation="Add or reseat M.2 thermal pad / heatsink over the NVMe controller.",
                )
            )

    for vol in snapshot.disks:
        if vol.total_bytes < 512 * 1024 * 1024 and vol.mountpoint != "/":
            continue
        if vol.percent >= 80.0:
            drive_issue_found = True
            sev = "FAIL_RISK" if vol.percent >= 92.0 else "IMPROVE"
            findings.append(
                HealthFinding(
                    severity=sev,
                    category="Storage & SMART",
                    component=f"Volume {vol.mountpoint} Capacity",
                    observation=f"Filesystem {vol.mountpoint} is {vol.percent:.1f}% full ({format_bytes_gb(vol.free_bytes)} free).",
                    recommendation="Keep >=15–20% free on SSDs/NVMe so TRIM and wear-leveling prevent write slowdowns.",
                )
            )

    if not drive_issue_found:
        findings.append(
            HealthFinding(
                severity="HEALTHY",
                category="Storage & SMART",
                component=f"{len(snapshot.drives) or len(snapshot.disks)} Storage Device(s)",
                observation="SMART health, flash wear, media error counters, drive temps & free capacity are all nominal.",
                recommendation="No storage maintenance required.",
            )
        )

    # 5. BATTERY WEAR, MEMORY/SWAP PRESSURE & POWER DELIVERY
    if snapshot.battery.available and snapshot.battery.health_percent is not None:
        bh = snapshot.battery.health_percent
        if bh < 68.0:
            findings.append(
                HealthFinding(
                    severity="FAIL_RISK",
                    category="CPU & Power",
                    component="Battery Cell Degradation",
                    observation=f"Full-charge capacity is {bh:.1f}% of factory design Wh.",
                    recommendation="Battery shows heavy wear; consider battery service if unplugged runtime drops sharply.",
                )
            )
        elif bh < 82.0:
            findings.append(
                HealthFinding(
                    severity="IMPROVE",
                    category="CPU & Power",
                    component="Battery Capacity Wear",
                    observation=f"Battery health is {bh:.1f}% of original design capacity.",
                    recommendation="Use an 80% charge-limit threshold when plugged into AC to slow further cell aging.",
                )
            )
        else:
            findings.append(
                HealthFinding(
                    severity="HEALTHY",
                    category="CPU & Power",
                    component="Battery Health",
                    observation=f"Battery cell health is {bh:.1f}% ({format_percent(snapshot.battery.percent, 0)} charged).",
                    recommendation="Battery longevity is in great shape.",
                )
            )

    if snapshot.memory is not None and snapshot.memory.percent >= 85.0:
        sev = "FAIL_RISK" if snapshot.memory.percent >= 94.0 else "IMPROVE"
        findings.append(
            HealthFinding(
                severity=sev,
                category="Memory & GPU",
                component="System RAM Pressure",
                observation=f"RAM is {snapshot.memory.percent:.1f}% utilized ({format_bytes_gb(snapshot.memory.available_bytes)} available).",
                recommendation="Activate Gamer/Developer/Studio Freeze Profile or close high-RSS apps in Processes.",
            )
        )
    elif snapshot.swap and snapshot.swap.available and (snapshot.swap.percent or 0.0) >= 45.0:
        findings.append(
            HealthFinding(
                severity="IMPROVE",
                category="Memory & GPU",
                component="Swap Thrashing Check",
                observation=f"Swap usage is {snapshot.swap.percent:.0f}% ({format_bytes_gb(snapshot.swap.used_bytes)}).",
                recommendation="High swap utilization can add latency; review top RSS processes in the Processes tab.",
            )
        )

    # 6. DEV UTILITIES SELF-HEALTH & CAPABILITY AUDIT
    util_gaps: list[str] = []
    if cpu.power_watts is None:
        util_gaps.append("CPU RAPL wattage locked (install .deb or udev chmod 0444 rule)")
    if not shutil.which("powerprofilesctl") and not os.path.isfile("/usr/bin/powerprofilesctl"):
        util_gaps.append("power-profiles-daemon not installed")
    if any(drv.permission_required for drv in snapshot.drives):
        util_gaps.append("SMART details limited for non-root user")
    if power_profile == "power-saver" and (snapshot.battery.power_plugged is not False):
        util_gaps.append("System is on Eco/power-saver mode while on AC power (caps CPU boost clocks)")

    active_fp = (freeze_summary or {}).get("active_profile") if isinstance(freeze_summary, dict) else None
    fp_note = (
        f"Active Freeze Profile: {active_fp} ({freeze_summary.get('total_frozen', 0)} frozen)"
        if active_fp
        else "Freeze Profiles ready (Studio / Gamer / Developer)"
    )
    ai_note = f"Ollama: {(ollama_state or 'optional').upper()}"

    if util_gaps:
        findings.append(
            HealthFinding(
                severity="IMPROVE",
                category="DEV UTILITIES",
                component="Utility & Host Capabilities",
                observation="; ".join(util_gaps) + f" · {fp_note} · {ai_note}",
                recommendation="Switch to Performance on Overview when plugged in, or install recommended system helpers.",
            )
        )
    else:
        findings.append(
            HealthFinding(
                severity="HEALTHY",
                category="DEV UTILITIES",
                component="Utility Engine & Sensors",
                observation=f"All telemetry collectors, RAPL power, SMART, power profiles & {fp_note} operational ({ai_note}).",
                recommendation="DEV UTILITIES is running at 100% capability on this machine.",
            )
        )

    # Sort findings: FAIL_RISK first, IMPROVE second, HEALTHY last
    sev_rank = {"FAIL_RISK": 0, "IMPROVE": 1, "HEALTHY": 2}
    findings.sort(key=lambda f: (sev_rank.get(f.severity, 9), f.category))

    fail_cnt = sum(1 for f in findings if f.severity == "FAIL_RISK")
    imp_cnt = sum(1 for f in findings if f.severity == "IMPROVE")
    ok_cnt = sum(1 for f in findings if f.severity == "HEALTHY")

    score = max(15, min(100, 100 - (fail_cnt * 24) - (imp_cnt * 8)))
    if fail_cnt > 0:
        verdict = "FAILURE RISK DETECTED"
        summary = (
            f"Health Score {score}/100 — {fail_cnt} failure/critical risk sign(s), "
            f"{imp_cnt} improvement opportunity(s), and {ok_cnt} healthy subsystem(s)."
        )
    elif imp_cnt > 0:
        verdict = "IMPROVEMENT SUGGESTED"
        summary = (
            f"Health Score {score}/100 — No imminent hardware failure signs; "
            f"{imp_cnt} optimization/maintenance improvement(s) identified ({ok_cnt} subsystems optimal)."
        )
    else:
        verdict = "OPTIMAL"
        summary = (
            f"Health Score {score}/100 — All {ok_cnt} audited hardware, fan, thermal, service & utility checks are optimal."
        )

    return DeepHealthAnalysis(
        generated_at=now,
        hostname=hostname,
        health_score=score,
        overall_verdict=verdict,
        summary=summary,
        fail_risk_count=fail_cnt,
        improve_count=imp_cnt,
        healthy_count=ok_cnt,
        findings=tuple(findings),
    )


# ============================================================================
# Shared Live IPC Cache Helpers
# ============================================================================

def _validate_runtime_dir(runtime_dir: Path, *, create: bool = False) -> bool:
    """Verify runtime_dir is a real directory owned by os.getuid() and not a symlink."""
    uid = os.getuid()
    try:
        if runtime_dir.is_symlink():
            return False
        if create and not runtime_dir.exists():
            if runtime_dir.parent.is_symlink():
                return False
            runtime_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.chmod(runtime_dir, 0o700)
        st = os.lstat(runtime_dir)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        return False
    return st.st_uid == uid


def write_live_telemetry_cache(
    snapshot: SystemSnapshot,
    alerts: Iterable[AlertRecord] = (),
    extra: Optional[dict] = None,
) -> bool:
    """Atomically write live telemetry snapshot and active alerts to get_runtime_dir() / 'telemetry.json' (0o600)."""
    runtime_dir = get_runtime_dir()
    if not _validate_runtime_dir(runtime_dir, create=True):
        return False
    cache_path = runtime_dir / "telemetry.json"
    try:
        if cache_path.is_symlink():
            return False
    except OSError:
        return False
    payload = {
        "ok": True,
        "updated_at": snapshot.timestamp,
        "snapshot": snapshot.to_dict(),
        "active_alerts": [asdict(a) for a in alerts],
        **(extra or {}),
    }
    return atomic_write_json(cache_path, payload, mode=0o600)


def read_live_telemetry_cache(max_age_seconds: float = 4.0) -> Optional[dict]:
    """Safely read get_runtime_dir() / 'telemetry.json' if regular file, owned by uid, mode & 0o077 == 0, not symlink, and fresh."""
    runtime_dir = get_runtime_dir()
    if not _validate_runtime_dir(runtime_dir, create=False):
        return None
    cache_path = runtime_dir / "telemetry.json"
    uid = os.getuid()
    try:
        lst = os.lstat(cache_path)
        if stat.S_ISLNK(lst.st_mode) or not stat.S_ISREG(lst.st_mode):
            return None
        if lst.st_uid != uid or (lst.st_mode & 0o077) != 0:
            return None
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
        fd = os.open(cache_path, flags)
        try:
            fst = os.fstat(fd)
            if (
                not stat.S_ISREG(fst.st_mode)
                or fst.st_uid != uid
                or (fst.st_mode & 0o077) != 0
                or (fst.st_dev, fst.st_ino) != (lst.st_dev, lst.st_ino)
                or fst.st_size > 8 * 1024 * 1024
            ):
                os.close(fd)
                return None
            fh = os.fdopen(fd, "r", encoding="utf-8")
        except BaseException:
            os.close(fd)
            raise
        with fh:
            data = json.load(fh)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None

    if not isinstance(data, dict):
        return None
    updated_at = data.get("updated_at")
    if isinstance(updated_at, bool) or not isinstance(updated_at, (int, float)):
        return None
    age = time.time() - float(updated_at)
    if not (age <= float(max_age_seconds)) or age < -60.0:
        return None
    return data


__all__ = [
    "_HWMON_CATALOG",
    "classify_sensor_group",
    "CpuPowerReader",
    "CpuThrottleReader",
    "BatterySysfsInfo",
    "read_battery_sysfs_details",
    "NvidiaXmlDetails",
    "parse_nvidia_smi_xml",
    "SmartParseResult",
    "parse_smartctl_json",
    "DriveHealthCollector",
    "detect_default_gateway_ip",
    "probe_network_latency",
    "ProcessHistoryTracker",
    "build_process_tree",
    "collect_network_connections",
    "VIRTUAL_FSTYPES",
    "CPU_TEMP_PRIORITY",
    "NVIDIA_GPU_QUERY_FIELDS",
    "calculate_uptime_seconds",
    "filter_and_sort_processes",
    "get_signal_number",
    "SystemMonitor",
    "DEFAULT_ALERT_PREFS_PATH",
    "AlertPreferences",
    "AlertPreferencesStore",
    "AlertEngine",
    "TelemetryHistory",
    "run_system_diagnostics",
    "format_diagnostic_report_text",
    "PROTECTED_PROCESS_EXACT",
    "is_target_freeze_protected",
    "DEFAULT_FREEZE_PROFILES",
    "FreezeProfileManager",
    "analyze_system_health_and_improvements",
    "write_live_telemetry_cache",
    "read_live_telemetry_cache",
]
