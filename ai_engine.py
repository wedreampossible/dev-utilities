#!/usr/bin/python3
"""Local AI Engine Manager, hardware advisor, and grounded AI Assistant for DEV UTILITIES."""

from __future__ import annotations

import contextlib
from dataclasses import asdict, dataclass
import errno
import fcntl
import http.client
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from typing import Callable, Generator, Iterable, Optional
import urllib.error
import urllib.request
from urllib.parse import quote_plus, urlparse

try:
    import psutil  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    psutil = None  # type: ignore[assignment]

from telemetry_models import (
    AlertRecord,
    ProcessInfo,
    SystemSnapshot,
    atomic_write_json,
    format_bytes,
    format_bytes_gb,
    format_clock,
    format_clock_mhz,
    format_mb_as_gb,
    format_percent,
    format_power,
    format_rate,
    format_temp,
    format_uptime,
    get_config_file,
)


# ---------------------------------------------------------------------------
# Engine States & Data Models
# ---------------------------------------------------------------------------

ENGINE_STATE_NOT_INSTALLED = "not_installed"
ENGINE_STATE_STOPPED = "stopped"
ENGINE_STATE_READY = "ready"
ENGINE_STATE_ERROR = "error"


@dataclass(frozen=True)
class InstalledModel:
    """Metadata for a locally installed Ollama model."""

    name: str
    size_bytes: int = 0
    parameter_size: Optional[str] = None
    quantization: Optional[str] = None
    family: Optional[str] = None
    modified_at: Optional[str] = None
    digest: Optional[str] = None


@dataclass(frozen=True)
class RecommendedModel:
    """Curated official Ollama model specification with resource requirements."""

    name: str
    display_name: str
    description: str
    intended_use: str
    download_size_gb: float
    min_ram_gb: float
    min_vram_gb: float
    min_disk_gb: float
    tier: str
    cpu_friendly: bool = True


@dataclass(frozen=True)
class HardwareAssessment:
    """System hardware capability evaluation for local Ollama inference."""

    ram_total_gb: float
    ram_available_gb: float
    disk_free_gb: float
    cpu_arch: str
    gpu_name: Optional[str]
    gpu_vendor: str
    gpu_vram_gb: Optional[float]
    gpu_ollama_compatible: bool
    execution_mode: str
    recommended_tier: str
    recommended_models: tuple[RecommendedModel, ...]
    installed_models: tuple[str, ...]
    warnings: tuple[str, ...]
    summary: str


@dataclass(frozen=True)
class EngineStatus:
    """Current state of the local Ollama installation, service, API, and models."""

    state: str
    installed: bool
    binary_path: Optional[str] = None
    version: Optional[str] = None
    api_url: str = "http://127.0.0.1:11434"
    api_responding: bool = False
    service_managed: bool = False
    service_state: Optional[str] = None
    installed_models: tuple[InstalledModel, ...] = ()
    running_models: tuple[str, ...] = ()
    other_apps_using_engine: bool = False
    error_message: Optional[str] = None
    checked_at: float = 0.0


@dataclass(frozen=True)
class CompatibilityCheck:
    """Pre-installation compatibility check result for official Ollama Linux install."""

    supported: bool
    os_name: str
    architecture: str
    disk_free_gb: float
    has_curl: bool
    has_tar: bool
    has_zstd: bool
    has_pkexec: bool
    has_systemctl: bool
    download_url: Optional[str]
    reasons: tuple[str, ...] = ()
    install_plan_steps: tuple[str, ...] = ()


@dataclass(frozen=True)
class OperationResult:
    """Structured outcome for engine install, service control, model ops, or chat."""

    success: bool
    message: str
    details: Optional[str] = None
    recovery_hint: Optional[str] = None
    cancelled: bool = False


@dataclass(frozen=True)
class DownloadProgress:
    """Progress snapshot emitted during model downloads or Ollama installation."""

    target: str
    status: str
    completed_bytes: int = 0
    total_bytes: int = 0
    percent: Optional[float] = None
    done: bool = False
    cancelled: bool = False
    error: Optional[str] = None


@dataclass(frozen=True)
class DiagnosticReport:
    """Troubleshooting check results and repair suggestions for Ollama."""

    checks: tuple[tuple[str, bool, str], ...]
    summary: str
    suggestions: tuple[str, ...] = ()


@dataclass(frozen=True)
class TaskModelSuggestion:
    """A ranked local or downloadable LLM recommendation matched to hardware and task."""

    tag: str
    display_name: str
    source: str
    size_gb: float
    fit_label: str
    reason: str
    already_installed: bool = False


@dataclass(frozen=True)
class TaskRecommendationReport:
    """Result of scanning live hardware and installed models for a user-described job."""

    task_key: str
    task_label: str
    hardware_summary: str
    best_local_model: Optional[str]
    best_local_reason: Optional[str]
    suggestions: tuple[TaskModelSuggestion, ...]


@dataclass(frozen=True)
class HuggingFaceModelEntry:
    """GGUF model repository discovered from Hugging Face Hub with local hardware-fit sizing."""

    repo_id: str
    ollama_tag: str
    downloads: int
    likes: int
    estimated_gb: Optional[float]
    fit_label: str
    web_url: str


# ---------------------------------------------------------------------------
# Preferences & Loopback Endpoint Validation
# ---------------------------------------------------------------------------

DEFAULT_AI_PREFS_PATH = get_config_file("ai_preferences.json")
DEFAULT_LOCAL_OLLAMA_URL = "http://127.0.0.1:11434"

_ALLOWED_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def validate_local_api_url(url: Optional[str]) -> str:
    """Ensure the Ollama endpoint strictly targets loopback/localhost (no cloud uploads)."""
    if not url or not isinstance(url, str):
        return DEFAULT_LOCAL_OLLAMA_URL
    cleaned = url.strip().rstrip("/")
    if not cleaned:
        return DEFAULT_LOCAL_OLLAMA_URL
    try:
        parsed = urlparse(cleaned)
    except ValueError:
        return DEFAULT_LOCAL_OLLAMA_URL
    if parsed.scheme not in ("http", "https"):
        return DEFAULT_LOCAL_OLLAMA_URL
    host = (parsed.hostname or "").lower()
    if host not in _ALLOWED_LOCAL_HOSTS:
        return DEFAULT_LOCAL_OLLAMA_URL
    try:
        port = parsed.port or 11434
    except ValueError:
        return DEFAULT_LOCAL_OLLAMA_URL
    if not (1 <= port <= 65535):
        return DEFAULT_LOCAL_OLLAMA_URL
    host_fmt = f"[{host}]" if ":" in host else host
    return f"{parsed.scheme}://{host_fmt}:{port}"


def is_local_api_url(url: Optional[str]) -> bool:
    """Return True strictly when URL targets a local loopback host."""
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urlparse(url.strip())
        port = parsed.port
    except ValueError:
        return False
    if port is not None and not (1 <= port <= 65535):
        return False
    return parsed.scheme in ("http", "https") and (parsed.hostname or "").lower() in _ALLOWED_LOCAL_HOSTS


AI_BACKEND_AUTO = "auto"
AI_BACKEND_LOCAL = "local"
AI_BACKEND_DEV_BRAIN = "dev-brain"
VALID_AI_BACKENDS: tuple[str, ...] = (AI_BACKEND_AUTO, AI_BACKEND_LOCAL, AI_BACKEND_DEV_BRAIN)
SSH_BRAIN_API_URL = "ssh://dev-brain/127.0.0.1:11434"


def is_brain_host(hostname: Optional[str] = None) -> bool:
    h = (hostname if hostname is not None else socket.gethostname()).strip().lower()
    return h in ("box", "dev-brain", "dev-brain.lan")


def is_nas_host(hostname: Optional[str] = None) -> bool:
    if os.environ.get("DEV_UTILITIES_PORTABLE") == "1":
        return False
    h = (hostname if hostname is not None else socket.gethostname()).strip().lower()
    return h in ("devnas", "devnas-pc", "dev-nas", "dev-nas.lan")


def has_fleet_brain_ssh() -> bool:
    """Return True only inside the private DEV fleet (never on portable/shared friend builds)."""
    if os.environ.get("DEV_UTILITIES_PORTABLE") == "1":
        return False
    if is_brain_host() or is_nas_host():
        return True
    ssh_cfg = Path.home() / ".ssh" / "config"
    try:
        if ssh_cfg.is_file():
            txt = ssh_cfg.read_text(encoding="utf-8", errors="ignore")
            return bool(re.search(r"(?im)^\s*Host\s+.*\bdev-brain\b", txt))
    except OSError:
        pass
    return False


def normalize_ai_backend(raw: Optional[str]) -> str:
    if isinstance(raw, str) and raw.strip().lower() in VALID_AI_BACKENDS:
        return raw.strip().lower()
    return AI_BACKEND_AUTO


@dataclass
class AiPreferences:
    """Serializable local AI Engine configuration stored inside DEV UTILITIES."""

    default_model: Optional[str] = None
    api_url: str = DEFAULT_LOCAL_OLLAMA_URL
    auto_detect_on_open: bool = True
    ai_backend: str = AI_BACKEND_AUTO

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: object) -> "AiPreferences":
        if not isinstance(raw, dict):
            return cls()
        raw_model = raw.get("default_model")
        model = str(raw_model).strip() if isinstance(raw_model, str) and raw_model.strip() else None
        return cls(
            default_model=model,
            api_url=validate_local_api_url(raw.get("api_url")),
            auto_detect_on_open=bool(raw.get("auto_detect_on_open", True)),
            ai_backend=normalize_ai_backend(raw.get("ai_backend")),
        )


def _legacy_seed_prefs_path() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg:
        return Path(xdg).expanduser() / "sentinel" / "ai_preferences.json"
    return Path.home() / ".config" / "sentinel" / "ai_preferences.json"


class AiPreferencesStore:
    """Atomic JSON persistence for AiPreferences with one-time legacy seed fallback."""

    def __init__(self, path: Optional[Path] = None, legacy_path: Optional[Path] = None) -> None:
        if path is not None:
            self.path = Path(path)
            if legacy_path is not None:
                self._legacy_path: Optional[Path] = Path(legacy_path)
            elif self.path.parent.name == "dev-utilities":
                self._legacy_path = self.path.parent.parent / "sentinel" / "ai_preferences.json"
            else:
                self._legacy_path = None
        else:
            if os.environ.get("DEV_UTILITIES_CONFIG_DIR", "").strip():
                self.path = get_config_file("ai_preferences.json")
                self._legacy_path = Path(legacy_path) if legacy_path is not None else None
            else:
                self.path = Path(DEFAULT_AI_PREFS_PATH)
                self._legacy_path = (
                    Path(legacy_path) if legacy_path is not None else _legacy_seed_prefs_path()
                )

    def load(self) -> AiPreferences:
        if self.path.is_file():
            try:
                with open(self.path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                return AiPreferences.from_dict(data)
            except (OSError, json.JSONDecodeError, ValueError):
                return AiPreferences()

        if self._legacy_path is not None and self._legacy_path.is_file():
            try:
                with open(self._legacy_path, "r", encoding="utf-8") as fh:
                    legacy_data = json.load(fh)
                if isinstance(legacy_data, dict):
                    seeded = AiPreferences.from_dict(legacy_data)
                    return AiPreferences(
                        default_model=seeded.default_model,
                        api_url=validate_local_api_url(seeded.api_url),
                        auto_detect_on_open=seeded.auto_detect_on_open,
                    )
            except (OSError, json.JSONDecodeError, ValueError):
                return AiPreferences()

        return AiPreferences()

    def save(self, prefs: AiPreferences) -> bool:
        clean = AiPreferences.from_dict(prefs.to_dict())
        return atomic_write_json(self.path, clean.to_dict())


# ---------------------------------------------------------------------------
# Shared Advisory GPU Lock with DEV AI (dev-ask) & Local Ollama Client
# ---------------------------------------------------------------------------

_MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_GPU_BUSY_MESSAGE = (
    "Local GPU is currently busy serving another DEV AI request. Wait a moment and retry."
)


def _resolve_gpu_lock_path(lock_path: Optional[Path] = None) -> Optional[Path]:
    """Locate the shared DEV AI advisory GPU lock file if present on this machine."""
    if lock_path is not None:
        custom = Path(lock_path).expanduser()
        if custom.is_file() or custom.parent.is_dir():
            return custom
        return None

    candidates = (
        Path.home() / ".local" / "share" / "wilko-pair-lab" / "20261220T225845Z" / "logs" / "gpu.lock",
        Path.home() / ".local" / "state" / "dev-ask" / "gpu.lock",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    for candidate in candidates:
        if candidate.parent.is_dir():
            return candidate
    return None


@contextlib.contextmanager
def _advisory_gpu_lock(
    timeout_s: float = 12.0,
    lock_path: Optional[Path] = None,
) -> Generator[bool, None, None]:
    """Acquire shared non-blocking advisory flock with DEV AI (dev-ask) up to timeout_s.

    Yields True when the lock is acquired or when no DEV AI lock file/directory exists
    on this machine (clean no-op). Yields False if the lock remains busy after timeout_s.
    """
    target = _resolve_gpu_lock_path(lock_path)
    if target is None:
        yield True
        return
    if target.parent.is_symlink() or (target.exists() and target.is_symlink()):
        yield True
        return

    try:
        fh = open(target, "a", encoding="utf-8")
    except OSError:
        yield True
        return

    acquired = False
    deadline = time.monotonic() + max(0.0, float(timeout_s))
    try:
        while True:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except BlockingIOError:
                now = time.monotonic()
                if now >= deadline:
                    break
                time.sleep(min(0.1, max(0.01, deadline - now)))
            except OSError as exc:
                if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                    now = time.monotonic()
                    if now >= deadline:
                        break
                    time.sleep(min(0.1, max(0.01, deadline - now)))
                else:
                    # Filesystem does not support flock; proceed cleanly as no-op.
                    yield True
                    return
        yield acquired
    finally:
        if acquired:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        try:
            fh.close()
        except OSError:
            pass


def validate_model_name(name: Optional[str]) -> Optional[str]:
    """Validate an Ollama model tag strictly to prevent injection or path traversal."""
    if not name or not isinstance(name, str):
        return None
    cleaned = name.strip()
    if not cleaned or ".." in cleaned or cleaned.startswith(("/", "-", ".")):
        return None
    if not _MODEL_NAME_RE.match(cleaned):
        return None
    return cleaned


class OllamaConnectionError(Exception):
    """Raised when the local Ollama daemon cannot be reached (likely stopped)."""


class OllamaApiError(Exception):
    """Raised when Ollama returns an unexpected HTTP or protocol error."""


class OllamaClient:
    """HTTP client communicating strictly with a local loopback Ollama server."""

    def __init__(
        self,
        base_url: str = DEFAULT_LOCAL_OLLAMA_URL,
        urlopen_fn: Optional[Callable] = None,
        gpu_lock_timeout: float = 12.0,
        gpu_lock_path: Optional[Path] = None,
    ) -> None:
        if not is_local_api_url(base_url):
            raise ValueError("OllamaClient only permits local loopback endpoints (127.0.0.1 / localhost).")
        self.base_url = validate_local_api_url(base_url)
        self._urlopen = urlopen_fn if urlopen_fn is not None else urllib.request.urlopen
        self._gpu_lock_timeout = max(0.0, float(gpu_lock_timeout))
        self._gpu_lock_path = gpu_lock_path
        self._thinking_cache: dict[str, bool] = {}

    def _model_supports_thinking(self, model_name: str) -> bool:
        cached = self._thinking_cache.get(model_name)
        if cached is not None:
            return cached
        low = model_name.lower()
        if any(low.startswith(p) or ("/" + p) in low for p in ("gemma4", "qwen3", "gpt-oss", "deepseek-r1", "qwq")):
            self._thinking_cache[model_name] = True
            return True
        supports = False
        if self._urlopen is urllib.request.urlopen:
            try:
                info = self._request_json("POST", "/api/show", payload={"model": model_name}, timeout=3.0)
                caps = info.get("capabilities")
                fam = str((info.get("details") or {}).get("family") or "").lower()
                if (isinstance(caps, list) and "thinking" in caps) or fam.startswith(
                    ("gemma4", "qwen3", "gpt-oss", "deepseek", "qwq")
                ):
                    supports = True
            except Exception:
                supports = False
        self._thinking_cache[model_name] = supports
        return supports

    def _request_json(
        self,
        method: str,
        path: str,
        payload: Optional[dict] = None,
        timeout: float = 5.0,
    ) -> dict:
        url = f"{self.base_url}{path}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                if not raw.strip():
                    return {}
                parsed = json.loads(raw)
                return parsed if isinstance(parsed, dict) else {}
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="replace").strip()
            except Exception:
                pass
            detail = body or exc.reason
            raise OllamaApiError(f"HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, ConnectionRefusedError, TimeoutError, socket.timeout, OSError) as exc:
            raise OllamaConnectionError(str(exc)) from exc
        except json.JSONDecodeError as exc:
            raise OllamaApiError(f"Invalid JSON response from Ollama: {exc}") from exc

    def get_version(self, timeout: float = 2.5) -> str:
        """Query GET /api/version and return the version string."""
        data = self._request_json("GET", "/api/version", timeout=timeout)
        ver = str(data.get("version") or "").strip()
        if not ver:
            raise OllamaApiError("Ollama /api/version returned empty version.")
        return ver

    def list_models(self, timeout: float = 3.5) -> tuple[InstalledModel, ...]:
        """Query GET /api/tags and return locally installed models."""
        data = self._request_json("GET", "/api/tags", timeout=timeout)
        raw_models = data.get("models")
        if not isinstance(raw_models, list):
            return ()
        models: list[InstalledModel] = []
        for item in raw_models:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("model") or "").strip()
            if not name:
                continue
            details = item.get("details") if isinstance(item.get("details"), dict) else {}
            try:
                size_b = int(item.get("size") or 0)
            except (TypeError, ValueError):
                size_b = 0
            models.append(
                InstalledModel(
                    name=name,
                    size_bytes=max(0, size_b),
                    parameter_size=str(details.get("parameter_size") or "") or None,
                    quantization=str(details.get("quantization_level") or "") or None,
                    family=str(details.get("family") or "") or None,
                    modified_at=str(item.get("modified_at") or "") or None,
                    digest=str(item.get("digest") or "") or None,
                )
            )
        models.sort(key=lambda m: m.name.lower())
        return tuple(models)

    def list_running_models(self, timeout: float = 2.5) -> tuple[str, ...]:
        """Query GET /api/ps to detect models currently loaded in memory."""
        try:
            data = self._request_json("GET", "/api/ps", timeout=timeout)
        except Exception:
            return ()
        raw = data.get("models")
        if not isinstance(raw, list):
            return ()
        names = [
            str(m.get("name") or m.get("model") or "").strip()
            for m in raw
            if isinstance(m, dict)
        ]
        return tuple(n for n in names if n)

    def pull_model(
        self,
        model_name: str,
        progress_cb: Optional[Callable[[DownloadProgress], None]] = None,
        cancel_event: Optional[threading.Event] = None,
        timeout: float = 30.0,
    ) -> OperationResult:
        """Stream POST /api/pull with live progress updates and clean cancellation."""
        valid = validate_model_name(model_name)
        if not valid:
            return OperationResult(
                success=False,
                message=f"Invalid model name: '{model_name}'.",
            )

        parsed = urlparse(self.base_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 11434
        conn_cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
        conn = conn_cls(host, port, timeout=timeout)
        body = json.dumps({"name": valid, "stream": True}).encode("utf-8")

        try:
            conn.request(
                "POST",
                "/api/pull",
                body=body,
                headers={"Content-Type": "application/json", "Accept": "application/x-ndjson"},
            )
            resp = conn.getresponse()
            if resp.status >= 400:
                err_txt = resp.read().decode("utf-8", errors="replace").strip()
                return OperationResult(
                    success=False,
                    message=f"Download failed for {valid} (HTTP {resp.status}).",
                    details=err_txt or resp.reason,
                    recovery_hint="Verify internet connectivity, disk space, and the official Ollama model tag.",
                )

            while True:
                if cancel_event is not None and cancel_event.is_set():
                    conn.close()
                    if progress_cb:
                        progress_cb(
                            DownloadProgress(
                                target=valid,
                                status="Cancelled by user",
                                cancelled=True,
                                done=True,
                            )
                        )
                    return OperationResult(
                        success=False,
                        message=f"Download cancelled for {valid}.",
                        cancelled=True,
                    )

                raw_line = resp.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(ev, dict):
                    continue
                if ev.get("error"):
                    err_msg = str(ev["error"])
                    if progress_cb:
                        progress_cb(
                            DownloadProgress(target=valid, status="Failed", error=err_msg, done=True)
                        )
                    return OperationResult(
                        success=False,
                        message=f"Model download failed: {err_msg}",
                        recovery_hint="Check network access, disk space, and verify the model name exists in the official Ollama library.",
                    )

                status = str(ev.get("status") or "Downloading…")
                completed = int(ev.get("completed") or 0)
                total = int(ev.get("total") or 0)
                pct: Optional[float] = None
                if total > 0:
                    pct = min(100.0, max(0.0, (completed / total) * 100.0))
                elif status.lower() == "success":
                    pct = 100.0

                if progress_cb:
                    progress_cb(
                        DownloadProgress(
                            target=valid,
                            status=status,
                            completed_bytes=completed,
                            total_bytes=total,
                            percent=pct,
                            done=(status.lower() == "success"),
                        )
                    )

            return OperationResult(
                success=True,
                message=f"Downloaded '{valid}' successfully.",
            )
        except Exception as exc:
            if cancel_event is not None and cancel_event.is_set():
                return OperationResult(
                    success=False,
                    message=f"Download cancelled for {valid}.",
                    cancelled=True,
                )
            return OperationResult(
                success=False,
                message=f"Download interrupted for {valid}: {exc}",
                recovery_hint="Ensure the local Ollama service is running and you have network connectivity.",
            )
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def delete_model(self, model_name: str, timeout: float = 15.0) -> OperationResult:
        """Delete a locally installed model via DELETE /api/delete."""
        valid = validate_model_name(model_name)
        if not valid:
            return OperationResult(success=False, message=f"Invalid model name: '{model_name}'.")
        try:
            self._request_json("DELETE", "/api/delete", payload={"name": valid}, timeout=timeout)
            return OperationResult(success=True, message=f"Removed local model '{valid}'.")
        except OllamaConnectionError as exc:
            return OperationResult(
                success=False,
                message="Cannot connect to local Ollama service to remove model.",
                details=str(exc),
                recovery_hint="Start the Ollama service and try again.",
            )
        except OllamaApiError as exc:
            return OperationResult(
                success=False,
                message=f"Failed to remove model '{valid}'.",
                details=str(exc),
            )

    def test_model(self, model_name: str, timeout: float = 45.0) -> OperationResult:
        """Verify that a specific local model loads and responds."""
        valid = validate_model_name(model_name)
        if not valid:
            return OperationResult(success=False, message=f"Invalid model name: '{model_name}'.")
        with _advisory_gpu_lock(
            timeout_s=self._gpu_lock_timeout,
            lock_path=self._gpu_lock_path,
        ) as gpu_ready:
            if not gpu_ready:
                return OperationResult(False, _GPU_BUSY_MESSAGE)
            try:
                gen_payload: dict[str, object] = {
                    "model": valid,
                    "prompt": "Reply with exactly: DEV UTILITIES AI ready.",
                    "stream": False,
                    "keep_alive": "30s",
                    "options": {"num_ctx": 2048, "num_predict": 32, "temperature": 0.0},
                }
                if self._model_supports_thinking(valid):
                    gen_payload["think"] = False
                data = self._request_json(
                    "POST",
                    "/api/generate",
                    payload=gen_payload,
                    timeout=timeout,
                )
                reply = str(data.get("response") or "").strip()
                if not reply:
                    return OperationResult(
                        success=False,
                        message=f"Model '{valid}' returned an empty response.",
                        recovery_hint="Try restarting Ollama or testing another installed model.",
                    )
                return OperationResult(
                    success=True,
                    message=f"Model '{valid}' responded successfully.",
                    details=reply[:240],
                )
            except OllamaConnectionError as exc:
                return OperationResult(
                    success=False,
                    message="Local Ollama API is not reachable.",
                    details=str(exc),
                    recovery_hint="Start Ollama from AI Engine Manager and re-test.",
                )
            except OllamaApiError as exc:
                return OperationResult(
                    success=False,
                    message=f"Model '{valid}' failed verification.",
                    details=str(exc),
                    recovery_hint="Verify the model is installed and your system has enough free RAM/VRAM.",
                )

    def chat(
        self,
        model_name: str,
        messages: list[dict[str, str]],
        timeout: float = 90.0,
    ) -> OperationResult:
        """Send a grounded local chat request to POST /api/chat."""
        valid = validate_model_name(model_name)
        if not valid:
            return OperationResult(success=False, message=f"Invalid model name: '{model_name}'.")
        with _advisory_gpu_lock(
            timeout_s=self._gpu_lock_timeout,
            lock_path=self._gpu_lock_path,
        ) as gpu_ready:
            if not gpu_ready:
                return OperationResult(False, _GPU_BUSY_MESSAGE)
            try:
                chat_payload: dict[str, object] = {
                    "model": valid,
                    "messages": messages,
                    "stream": False,
                    "keep_alive": "30s",
                    "options": {"num_ctx": 8192, "num_predict": 1200, "temperature": 0.2},
                }
                if self._model_supports_thinking(valid):
                    chat_payload["think"] = False
                data = self._request_json(
                    "POST",
                    "/api/chat",
                    payload=chat_payload,
                    timeout=timeout,
                )
                msg_obj = data.get("message")
                content = (
                    str(msg_obj.get("content") or "").strip()
                    if isinstance(msg_obj, dict)
                    else str(data.get("response") or "").strip()
                )
                if not content:
                    return OperationResult(
                        success=False,
                        message=f"Model '{valid}' returned an empty reply.",
                    )
                return OperationResult(success=True, message=content)
            except OllamaConnectionError as exc:
                return OperationResult(
                    success=False,
                    message="Unable to reach the local Ollama service.",
                    details=str(exc),
                    recovery_hint="Check that Ollama is running in AI Engine Manager.",
                )
            except OllamaApiError as exc:
                return OperationResult(
                    success=False,
                    message=f"Ollama returned an error for model '{valid}'.",
                    details=str(exc),
                    recovery_hint="Verify the selected model is installed and try again.",
                )


_REMOTE_BRAIN_PROXY_CODE = r"""
import fcntl, json, os, pathlib, subprocess, sys, time, urllib.error, urllib.request

ALLOWED = {"/api/version", "/api/tags", "/api/ps", "/api/show", "/api/generate", "/api/chat"}
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

def call(method, path, payload=None, timeout=10.0):
    if path not in ALLOWED:
        raise ValueError("Disallowed path")
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request("http://127.0.0.1:11434" + path, data=body, headers=headers, method=method)
    with opener.open(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}

def lock_path():
    home = pathlib.Path.home()
    for p in (
        home / ".local/share/wilko-pair-lab/20261220T225845Z/logs/gpu.lock",
        home / ".local/state/dev-ask/gpu.lock",
    ):
        if p.is_file() or p.parent.is_dir():
            return p
    return None

req = json.loads(sys.stdin.read())
op = req.get("op")
try:
    if op == "probe":
        ver = call("GET", "/api/version", timeout=3.0).get("version", "")
        tags = call("GET", "/api/tags", timeout=3.5)
        ps = call("GET", "/api/ps", timeout=2.5)
        gpu = ""
        try:
            g = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
                capture_output=True, text=True, timeout=2.0, check=False,
            )
            if g.returncode == 0 and g.stdout.strip():
                gpu = g.stdout.strip().splitlines()[0].strip()
        except Exception:
            pass
        print(json.dumps({"ok": True, "version": ver, "tags": tags, "ps": ps, "gpu": gpu}))
    elif op == "request":
        fh = None
        try:
            if req.get("lock"):
                lp = lock_path()
                if lp is not None and not lp.is_symlink():
                    fh = open(lp, "a", encoding="utf-8")
                    deadline = time.monotonic() + 15.0
                    locked = False
                    while True:
                        try:
                            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                            locked = True
                            break
                        except BlockingIOError:
                            if time.monotonic() >= deadline:
                                break
                            time.sleep(0.08)
                    if not locked:
                        print(json.dumps({"ok": False, "gpu_busy": True}))
                        raise SystemExit(0)
            data = call(req["method"], req["path"], req.get("payload"), float(req.get("timeout", 30.0)))
            print(json.dumps({"ok": True, "data": data}))
        finally:
            if fh is not None:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except Exception:
                    pass
                fh.close()
    else:
        print(json.dumps({"ok": False, "error": "Unknown op"}))
except urllib.error.HTTPError as exc:
    body = ""
    try:
        body = exc.read().decode("utf-8", errors="replace")[:300]
    except Exception:
        pass
    print(json.dumps({"ok": False, "http_error": f"HTTP {exc.code}: {body or exc.reason}"}))
except Exception as exc:
    print(json.dumps({"ok": False, "conn_error": str(exc)}))
"""


class SshBrainOllamaClient:
    """Private SSH client routing DEV-NAS / fleet requests to DEV-BRAIN's loopback Ollama (zero open ports)."""

    def __init__(
        self,
        host_alias: str = "dev-brain",
        subprocess_run: Callable = subprocess.run,
    ) -> None:
        if host_alias != "dev-brain":
            raise ValueError("Only the trusted 'dev-brain' fleet SSH alias is permitted.")
        self.host_alias = host_alias
        self.base_url = SSH_BRAIN_API_URL
        self._subprocess_run = subprocess_run
        self._thinking_cache: dict[str, bool] = {}

    def _invoke(self, envelope: dict, timeout: float) -> dict:
        cmd = [
            "/usr/bin/ssh",
            "-T",
            "-oBatchMode=yes",
            "-oStrictHostKeyChecking=yes",
            "-oClearAllForwardings=yes",
            "-oForwardAgent=no",
            "-oConnectTimeout=4",
            "-oServerAliveInterval=5",
            "-oServerAliveCountMax=3",
            self.host_alias,
            f"/usr/bin/python3 -IB -c {shlex.quote(_REMOTE_BRAIN_PROXY_CODE)}",
        ]
        try:
            proc = self._subprocess_run(
                cmd,
                input=json.dumps(envelope),
                capture_output=True,
                text=True,
                timeout=max(5.0, float(timeout) + 8.0),
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise OllamaConnectionError("SSH request to DEV-BRAIN timed out.") from exc
        except OSError as exc:
            raise OllamaConnectionError(f"Unable to run ssh to DEV-BRAIN: {exc}") from exc

        out = (proc.stdout or "").strip()
        if proc.returncode != 0 or not out:
            err = (proc.stderr or "").strip() or f"ssh exit {proc.returncode}"
            raise OllamaConnectionError(f"DEV-BRAIN SSH unavailable ({err[:200]}).")
        try:
            res = json.loads(out.splitlines()[-1])
        except ValueError as exc:
            raise OllamaApiError("Invalid JSON response from DEV-BRAIN SSH AI proxy.") from exc
        if not isinstance(res, dict):
            raise OllamaApiError("Unexpected response from DEV-BRAIN SSH AI proxy.")
        if res.get("gpu_busy"):
            return {"_gpu_busy": True}
        if not res.get("ok"):
            if res.get("http_error"):
                raise OllamaApiError(str(res["http_error"]))
            raise OllamaConnectionError(str(res.get("conn_error") or res.get("error") or "DEV-BRAIN Ollama unreachable"))
        return res

    def probe_bundle(self, timeout: float = 5.0) -> tuple[str, tuple[InstalledModel, ...], tuple[str, ...], str]:
        res = self._invoke({"op": "probe"}, timeout=timeout)
        version = str(res.get("version") or "").strip()
        if not version:
            raise OllamaConnectionError("DEV-BRAIN Ollama version check returned empty.")
        raw_models = (res.get("tags") or {}).get("models")
        models: list[InstalledModel] = []
        if isinstance(raw_models, list):
            for item in raw_models:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or item.get("model") or "").strip()
                if not name:
                    continue
                details = item.get("details") if isinstance(item.get("details"), dict) else {}
                try:
                    size_b = int(item.get("size") or 0)
                except (TypeError, ValueError):
                    size_b = 0
                models.append(
                    InstalledModel(
                        name=name,
                        size_bytes=max(0, size_b),
                        parameter_size=str(details.get("parameter_size") or "") or None,
                        quantization=str(details.get("quantization_level") or "") or None,
                        family=str(details.get("family") or "") or None,
                        modified_at=str(item.get("modified_at") or "") or None,
                        digest=str(item.get("digest") or "") or None,
                    )
                )
        models.sort(key=lambda m: m.name.lower())
        raw_ps = (res.get("ps") or {}).get("models")
        running = (
            tuple(
                str(m.get("name") or m.get("model") or "").strip()
                for m in raw_ps
                if isinstance(m, dict) and str(m.get("name") or m.get("model") or "").strip()
            )
            if isinstance(raw_ps, list)
            else ()
        )
        gpu_desc = str(res.get("gpu") or "").strip()
        return version, tuple(models), running, gpu_desc

    def _model_supports_thinking(self, model_name: str) -> bool:
        cached = self._thinking_cache.get(model_name)
        if cached is not None:
            return cached
        low = model_name.lower()
        if any(low.startswith(p) or ("/" + p) in low for p in ("gemma4", "qwen3", "gpt-oss", "deepseek-r1", "qwq")):
            self._thinking_cache[model_name] = True
            return True
        supports = False
        try:
            res = self._invoke(
                {"op": "request", "method": "POST", "path": "/api/show", "payload": {"model": model_name}, "timeout": 3.5},
                timeout=4.5,
            )
            info = res.get("data") or {}
            caps = info.get("capabilities")
            fam = str((info.get("details") or {}).get("family") or "").lower()
            if (isinstance(caps, list) and "thinking" in caps) or fam.startswith(
                ("gemma4", "qwen3", "gpt-oss", "deepseek", "qwq")
            ):
                supports = True
        except Exception:
            supports = False
        self._thinking_cache[model_name] = supports
        return supports

    def get_version(self, timeout: float = 4.0) -> str:
        res = self._invoke({"op": "request", "method": "GET", "path": "/api/version", "timeout": timeout}, timeout=timeout)
        ver = str((res.get("data") or {}).get("version") or "").strip()
        if not ver:
            raise OllamaApiError("DEV-BRAIN Ollama returned empty version.")
        return ver

    def list_models(self, timeout: float = 4.5) -> tuple[InstalledModel, ...]:
        _, models, _, _ = self.probe_bundle(timeout=timeout)
        return models

    def list_running_models(self, timeout: float = 4.0) -> tuple[str, ...]:
        try:
            _, _, running, _ = self.probe_bundle(timeout=timeout)
            return running
        except Exception:
            return ()

    def pull_model(self, model_name: str, progress_cb=None, cancel_event=None, timeout: float = 30.0) -> OperationResult:
        return OperationResult(
            success=False,
            message="Download DEV-BRAIN models directly on DEV-BRAIN, or switch AI Host to 'This Machine'.",
        )

    def delete_model(self, model_name: str, timeout: float = 15.0) -> OperationResult:
        return OperationResult(
            success=False,
            message="Remove DEV-BRAIN models directly on DEV-BRAIN, or switch AI Host to 'This Machine'.",
        )

    def test_model(self, model_name: str, timeout: float = 45.0) -> OperationResult:
        valid = validate_model_name(model_name)
        if not valid:
            return OperationResult(success=False, message=f"Invalid model name: '{model_name}'.")
        gen_payload: dict[str, object] = {
            "model": valid,
            "prompt": "Reply with exactly: DEV UTILITIES AI ready.",
            "stream": False,
            "keep_alive": "2m",
            "options": {"num_ctx": 2048, "num_predict": 32, "temperature": 0.0},
        }
        if self._model_supports_thinking(valid):
            gen_payload["think"] = False
        try:
            res = self._invoke(
                {
                    "op": "request",
                    "method": "POST",
                    "path": "/api/generate",
                    "payload": gen_payload,
                    "timeout": timeout,
                    "lock": True,
                },
                timeout=timeout,
            )
            if res.get("_gpu_busy"):
                return OperationResult(False, "DEV-BRAIN GPU is currently busy serving another AI request. Wait a moment and retry.")
            data = res.get("data") or {}
            reply = str(data.get("response") or "").strip()
            if not reply:
                return OperationResult(False, f"DEV-BRAIN model '{valid}' returned an empty response.")
            return OperationResult(True, f"DEV-BRAIN model '{valid}' responded over SSH.", details=reply[:240])
        except (OllamaConnectionError, OllamaApiError) as exc:
            return OperationResult(
                False,
                "Unable to reach DEV-BRAIN Ollama over SSH.",
                details=str(exc),
                recovery_hint="Verify wired/Tailscale SSH to dev-brain or switch AI Host to 'This Machine'.",
            )

    def chat(self, model_name: str, messages: list[dict[str, str]], timeout: float = 90.0) -> OperationResult:
        valid = validate_model_name(model_name)
        if not valid:
            return OperationResult(success=False, message=f"Invalid model name: '{model_name}'.")
        chat_payload: dict[str, object] = {
            "model": valid,
            "messages": messages,
            "stream": False,
            "keep_alive": "2m",
            "options": {"num_ctx": 8192, "num_predict": 1200, "temperature": 0.2},
        }
        if self._model_supports_thinking(valid):
            chat_payload["think"] = False
        try:
            res = self._invoke(
                {
                    "op": "request",
                    "method": "POST",
                    "path": "/api/chat",
                    "payload": chat_payload,
                    "timeout": timeout,
                    "lock": True,
                },
                timeout=timeout,
            )
            if res.get("_gpu_busy"):
                return OperationResult(False, "DEV-BRAIN GPU is currently busy serving another AI request. Wait a moment and retry.")
            data = res.get("data") or {}
            msg_obj = data.get("message")
            content = (
                str(msg_obj.get("content") or "").strip()
                if isinstance(msg_obj, dict)
                else str(data.get("response") or "").strip()
            )
            if not content:
                return OperationResult(False, f"DEV-BRAIN model '{valid}' returned an empty reply.")
            return OperationResult(True, content)
        except (OllamaConnectionError, OllamaApiError) as exc:
            return OperationResult(
                False,
                "Unable to reach DEV-BRAIN Ollama over SSH.",
                details=str(exc),
                recovery_hint="Check SSH connectivity to dev-brain or switch AI Host to 'This Machine'.",
            )


# ---------------------------------------------------------------------------
# Hardware Compatibility Assessment & Curated Model Catalog
# ---------------------------------------------------------------------------

RECOMMENDED_MODEL_CATALOG: tuple[RecommendedModel, ...] = (
    RecommendedModel(
        name="qwen2.5:1.5b",
        display_name="Qwen 2.5 (1.5B)",
        description="Ultra-compact model optimized for low-RAM and CPU-only systems.",
        intended_use="Quick telemetry summaries on modest hardware",
        download_size_gb=1.0,
        min_ram_gb=4.0,
        min_vram_gb=0.0,
        min_disk_gb=2.5,
        tier="lightweight",
        cpu_friendly=True,
    ),
    RecommendedModel(
        name="llama3.2:3b",
        display_name="Llama 3.2 (3B)",
        description="Fast, lightweight general assistant suitable for CPU or entry GPUs.",
        intended_use="Everyday system Q&A and responsive explanations",
        download_size_gb=2.0,
        min_ram_gb=6.0,
        min_vram_gb=0.0,
        min_disk_gb=4.0,
        tier="lightweight",
        cpu_friendly=True,
    ),
    RecommendedModel(
        name="phi4-mini:3.8b",
        display_name="Phi-4 Mini (3.8B)",
        description="Strong reasoning per gigabyte for technical diagnostics on 8 GB+ RAM.",
        intended_use="Structured hardware analysis and troubleshooting",
        download_size_gb=2.5,
        min_ram_gb=8.0,
        min_vram_gb=0.0,
        min_disk_gb=4.5,
        tier="lightweight",
        cpu_friendly=True,
    ),
    RecommendedModel(
        name="gemma3:4b",
        display_name="Gemma 3 (4B)",
        description="Fast 4B assistant fitting comfortably inside 6 GB+ GPUs (RTX 3060 / 3070) or 8 GB+ RAM.",
        intended_use="Responsive hardware & thermal Q&A on 6–8 GB VRAM GPUs",
        download_size_gb=3.3,
        min_ram_gb=8.0,
        min_vram_gb=4.5,
        min_disk_gb=5.0,
        tier="balanced",
        cpu_friendly=True,
    ),
    RecommendedModel(
        name="qwen2.5-coder:7b",
        display_name="Qwen 2.5 Coder (7B)",
        description="Technical Linux & systems specialist model with crisp diagnostic accuracy.",
        intended_use="Deep Linux system diagnostics, processes, and logs",
        download_size_gb=4.7,
        min_ram_gb=12.0,
        min_vram_gb=6.0,
        min_disk_gb=7.0,
        tier="balanced",
        cpu_friendly=True,
    ),
    RecommendedModel(
        name="qwen3:8b",
        display_name="Qwen 3 (8B)",
        description="Balanced high-capability assistant for 6–8 GB VRAM GPUs or 16 GB+ RAM.",
        intended_use="Comprehensive hardware intelligence & root-cause analysis",
        download_size_gb=5.2,
        min_ram_gb=12.0,
        min_vram_gb=6.0,
        min_disk_gb=7.5,
        tier="balanced",
        cpu_friendly=False,
    ),
    RecommendedModel(
        name="qwen2.5-coder:14b",
        display_name="Qwen 2.5 Coder (14B)",
        description="High-precision workstation model for 10+ GB VRAM or 24+ GB RAM systems.",
        intended_use="Advanced workstation diagnostics and detailed analysis",
        download_size_gb=9.0,
        min_ram_gb=20.0,
        min_vram_gb=10.0,
        min_disk_gb=12.0,
        tier="performance",
        cpu_friendly=False,
    ),
)

SUPPORTED_ARCHITECTURES = frozenset({"x86_64", "amd64", "aarch64", "arm64"})


def _read_proc_meminfo_gb() -> tuple[float, float]:
    """Fallback /proc/meminfo reader returning (total_gb, available_gb)."""
    total_kb = 0
    avail_kb = 0
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    total_kb = int(line.split()[1])
                elif line.startswith("MemAvailable:"):
                    avail_kb = int(line.split()[1])
    except (OSError, ValueError, IndexError):
        return 0.0, 0.0
    return total_kb / (1024.0 ** 2), avail_kb / (1024.0 ** 2)


def _disk_free_gb_for_ollama() -> float:
    """Return free disk space (GiB) on the filesystem where Ollama stores models."""
    candidates = (
        os.path.expanduser("~/.ollama"),
        os.path.expanduser("~"),
        "/usr/share/ollama",
        "/",
    )
    for path in candidates:
        if os.path.exists(path):
            try:
                usage = shutil.disk_usage(path)
                return round(usage.free / (1024.0 ** 3), 2)
            except OSError:
                continue
    return 0.0


def _parse_compute_capability(raw: Optional[str]) -> Optional[float]:
    if not raw:
        return None
    try:
        return float(raw.strip())
    except ValueError:
        return None


def assess_hardware(
    snapshot: Optional[SystemSnapshot] = None,
    installed_models: Iterable[str] = (),
    *,
    ram_total_gb: Optional[float] = None,
    ram_available_gb: Optional[float] = None,
    disk_free_gb: Optional[float] = None,
    cpu_arch: Optional[str] = None,
    gpu_name: Optional[str] = None,
    gpu_vendor: Optional[str] = None,
    gpu_vram_gb: Optional[float] = None,
    gpu_compute_cap: Optional[str] = None,
    gpu_available: Optional[bool] = None,
) -> HardwareAssessment:
    """Assess local hardware and recommend Ollama models that fit comfortably."""
    # 1. RAM
    if ram_total_gb is None or ram_available_gb is None:
        if snapshot is not None and snapshot.memory is not None:
            ram_total_gb = snapshot.memory.total_bytes / (1024.0 ** 3)
            ram_available_gb = snapshot.memory.available_bytes / (1024.0 ** 3)
        elif psutil is not None:
            try:
                vm = psutil.virtual_memory()
                ram_total_gb = vm.total / (1024.0 ** 3)
                ram_available_gb = vm.available / (1024.0 ** 3)
            except Exception:
                ram_total_gb, ram_available_gb = _read_proc_meminfo_gb()
        else:
            ram_total_gb, ram_available_gb = _read_proc_meminfo_gb()

    # 2. Disk free
    if disk_free_gb is None:
        if snapshot is not None and snapshot.root_disk is not None:
            disk_free_gb = snapshot.root_disk.free_bytes / (1024.0 ** 3)
        else:
            disk_free_gb = _disk_free_gb_for_ollama()

    # 3. CPU Architecture
    arch = (
        cpu_arch
        or (snapshot.system.architecture if snapshot is not None else None)
        or platform.machine()
        or "unknown"
    )

    # 4. GPU Detection (supports internal & external NVIDIA, AMD Radeon, Intel Arc & Integrated GPUs)
    gpu_form_factor = "Discrete GPU"
    if snapshot is not None and snapshot.gpu.available:
        gpu_form_factor = getattr(snapshot.gpu, "form_factor", "Discrete GPU") or "Discrete GPU"
    if gpu_available is None and snapshot is not None:
        gpu_available = snapshot.gpu.available
        if snapshot.gpu.available:
            gpu_name = gpu_name or snapshot.gpu.name
            snap_vendor = getattr(snapshot.gpu, "vendor", None)
            if snap_vendor and snap_vendor not in ("unknown", "none"):
                gpu_vendor = gpu_vendor or snap_vendor
            else:
                gpu_vendor = gpu_vendor or "nvidia"
            if gpu_vram_gb is None and snapshot.gpu.memory_total_mb is not None:
                gpu_vram_gb = snapshot.gpu.memory_total_mb / 1024.0
            gpu_compute_cap = gpu_compute_cap or snapshot.gpu.compute_capability

    vendor = (gpu_vendor or ("nvidia" if gpu_available else "none")).strip().lower()
    vram_gb = round(float(gpu_vram_gb), 2) if gpu_vram_gb is not None else None
    is_egpu = gpu_form_factor == "External eGPU"

    warnings: list[str] = []
    if arch.lower() not in SUPPORTED_ARCHITECTURES:
        warnings.append(f"CPU architecture '{arch}' is not officially supported by standard Ollama Linux builds.")

    gpu_compatible = False
    execution_mode = "CPU-Only"

    if vendor == "nvidia" and gpu_available is not False:
        cc = _parse_compute_capability(gpu_compute_cap)
        if cc is not None and cc < 5.0:
            gpu_compatible = False
            execution_mode = "CPU-Only"
            warnings.append(
                f"NVIDIA GPU ({gpu_name or 'detected'}) has CUDA Compute Capability {cc:.1f} "
                f"(< 5.0 required by Ollama CUDA); falling back to CPU-only inference."
            )
        elif vram_gb is not None and vram_gb < 2.0:
            gpu_compatible = False
            execution_mode = "CPU-Only"
            warnings.append(
                f"NVIDIA GPU VRAM ({vram_gb:.1f} GiB) is too limited for GPU offload; CPU-only mode recommended."
            )
        else:
            gpu_compatible = True
            execution_mode = "NVIDIA CUDA External eGPU" if is_egpu else "NVIDIA CUDA GPU"
    elif vendor == "amd":
        if vram_gb is not None and vram_gb >= 4.0 and gpu_form_factor != "Integrated GPU":
            gpu_compatible = True
            execution_mode = "AMD ROCm / Vulkan External eGPU" if is_egpu else "AMD ROCm / Vulkan GPU"
        else:
            gpu_compatible = False
            execution_mode = "CPU-Only"
            warnings.append("AMD GPU may require ROCm/Vulkan drivers and >= 4 GiB dedicated VRAM; CPU-only fallback ready.")
    elif vendor == "intel":
        if vram_gb is not None and vram_gb >= 4.0 and gpu_form_factor != "Integrated GPU":
            gpu_compatible = True
            execution_mode = "Intel Arc Vulkan / SYCL External eGPU" if is_egpu else "Intel Arc Vulkan / SYCL GPU"
        else:
            gpu_compatible = False
            execution_mode = "CPU-Only"
            warnings.append("Integrated Intel GPU detected; Ollama runs reliably in CPU-only mode on this system.")
    elif vendor not in ("none", ""):
        gpu_compatible = False
        execution_mode = "CPU-Only"
        warnings.append(f"Unsupported GPU vendor '{vendor}'; Ollama will run in CPU-only mode.")

    if ram_total_gb < 4.0:
        warnings.append(f"System RAM ({ram_total_gb:.1f} GiB) is below the 4 GiB minimum for smooth local LLM inference.")
    if disk_free_gb < 3.0:
        warnings.append(f"Low free disk space ({disk_free_gb:.1f} GiB); free space before downloading models.")

    # 5. Tier Selection
    if gpu_compatible and vram_gb is not None:
        if vram_gb >= 10.0 and ram_total_gb >= 16.0:
            tier = "performance"
        elif vram_gb >= 6.0 and ram_total_gb >= 12.0:
            tier = "balanced"
        else:
            tier = "lightweight"
    else:
        if ram_total_gb >= 20.0:
            tier = "balanced"
        else:
            tier = "lightweight"

    suitable: list[RecommendedModel] = []
    for model in RECOMMENDED_MODEL_CATALOG:
        if disk_free_gb < model.min_disk_gb:
            continue
        if gpu_compatible and vram_gb is not None:
            if vram_gb >= model.min_vram_gb and ram_total_gb >= max(4.0, model.min_ram_gb - 2.0):
                suitable.append(model)
        else:
            if model.cpu_friendly and ram_total_gb >= model.min_ram_gb:
                suitable.append(model)

    installed_tuple = tuple(sorted({str(m).strip() for m in installed_models if str(m).strip()}))

    if not suitable and disk_free_gb < 2.5:
        warnings.append("Insufficient disk space to download any recommended model (need at least 2.5 GiB free).")
    elif not suitable:
        warnings.append("Hardware resources are below thresholds for standard models; consider freeing RAM or disk space.")

    tier_order = {
        "performance": {"performance": 0, "balanced": 1, "lightweight": 2},
        "balanced": {"balanced": 0, "lightweight": 1, "performance": 2},
        "lightweight": {"lightweight": 0, "balanced": 1, "performance": 2},
    }[tier]
    suitable.sort(key=lambda m: (tier_order.get(m.tier, 9), m.download_size_gb))

    if gpu_compatible and vram_gb is not None:
        summary = (
            f"{execution_mode} ({gpu_name or vendor.upper()}, {vram_gb:.1f} GiB VRAM) · "
            f"{ram_total_gb:.1f} GiB RAM · {disk_free_gb:.1f} GiB disk free → {tier.title()} tier"
        )
    else:
        summary = (
            f"CPU-Only ({arch}) · {ram_total_gb:.1f} GiB RAM ({ram_available_gb:.1f} GiB avail) · "
            f"{disk_free_gb:.1f} GiB disk free → {tier.title()} tier"
        )

    return HardwareAssessment(
        ram_total_gb=round(ram_total_gb, 2),
        ram_available_gb=round(ram_available_gb, 2),
        disk_free_gb=round(disk_free_gb, 2),
        cpu_arch=arch,
        gpu_name=gpu_name,
        gpu_vendor=vendor,
        gpu_vram_gb=vram_gb,
        gpu_ollama_compatible=gpu_compatible,
        execution_mode=execution_mode,
        recommended_tier=tier,
        recommended_models=tuple(suitable),
        installed_models=installed_tuple,
        warnings=tuple(warnings),
        summary=summary,
    )


# ---------------------------------------------------------------------------
# AI Engine Manager (Lifecycle, Per-Machine Model Auto-Selection, Diagnostics)
# ---------------------------------------------------------------------------

OFFICIAL_DOWNLOAD_URLS: dict[str, str] = {
    "x86_64": "https://ollama.com/download/ollama-linux-amd64.tar.zst",
    "amd64": "https://ollama.com/download/ollama-linux-amd64.tar.zst",
    "aarch64": "https://ollama.com/download/ollama-linux-arm64.tar.zst",
    "arm64": "https://ollama.com/download/ollama-linux-arm64.tar.zst",
}

PREFERRED_LOCAL_MODEL_ORDER: tuple[str, ...] = (
    "gemma4:12b",
    "qwen2.5:14b",
    "qwen2.5-coder:14b",
    "qwen3.5:9b",
    "qwen3:8b",
    "qwen2.5-coder:7b",
    "gemma3:4b",
    "qwen3.5:4b",
    "mimo-v2.6:9b",
    "qwen3:4b-instruct",
    "qwen3:4b",
    "phi4-mini:3.8b",
    "llama3.2:3b",
    "lfm3:1.7b",
    "qwen2.5:1.5b",
)

MIN_INSTALL_DISK_GB = 3.0
_VERSION_RE = re.compile(r"([0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.]+)?)")


def _detect_local_vram_bytes(subprocess_run: Callable = subprocess.run) -> Optional[int]:
    """Return local primary GPU dedicated VRAM in bytes (NVIDIA multi-GPU/eGPU + AMD/Intel DRM sysfs)."""
    best_bytes = 0
    smi = shutil.which("nvidia-smi")
    if not smi:
        for cand in ("/usr/bin/nvidia-smi", "/bin/nvidia-smi", "/usr/local/bin/nvidia-smi"):
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                smi = cand
                break
    if smi and os.path.isfile(smi):
        try:
            proc = subprocess_run(
                [smi, "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                for ln in proc.stdout.strip().splitlines():
                    try:
                        mib = float(ln.strip())
                        if mib > 0:
                            best_bytes = max(best_bytes, int(mib * 1024 * 1024))
                    except ValueError:
                        continue
        except Exception:
            pass
    if best_bytes > 0:
        return best_bytes

    drm_root = "/sys/class/drm"
    if os.path.isdir(drm_root):
        try:
            for entry in sorted(os.listdir(drm_root)):
                if not re.fullmatch(r"card[0-9]+", entry):
                    continue
                for fname in ("mem_info_vram_total", "lmem_total_bytes"):
                    fpath = os.path.join(drm_root, entry, "device", fname)
                    if os.path.isfile(fpath):
                        try:
                            with open(fpath, "r", encoding="utf-8") as fh:
                                val = int(fh.read().strip())
                            if val >= 1536 * 1024 * 1024:
                                best_bytes = max(best_bytes, val)
                        except (OSError, ValueError):
                            pass
        except OSError:
            pass
    return best_bytes if best_bytes > 0 else None


def _select_best_installed_model(
    installed_models: tuple[InstalledModel, ...],
    max_vram_bytes: Optional[int] = None,
) -> Optional[str]:
    """Select the highest-priority local Ollama model that fits cleanly in detected GPU VRAM."""
    if not installed_models:
        return None
    pool = installed_models
    if max_vram_bytes is not None and max_vram_bytes > 0:
        # Leave ~12% headroom for CUDA context + KV cache (crucial on 6 GB RTX 3060 / 8 GB RTX 3070)
        budget = int(max_vram_bytes * 0.88)
        fitting = tuple(m for m in installed_models if 0 < m.size_bytes <= budget)
        if fitting:
            pool = fitting
    by_name = {m.name: m for m in pool if m.name}
    for preferred in PREFERRED_LOCAL_MODEL_ORDER:
        if preferred in by_name:
            return preferred
    return pool[0].name


def _read_os_release() -> tuple[str, str]:
    """Return (pretty_name, distro_id_blob) from /etc/os-release."""
    pretty = ""
    ids = []
    try:
        with open("/etc/os-release", "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("PRETTY_NAME="):
                    pretty = line.split("=", 1)[1].strip().strip('"').strip("'")
                elif line.startswith(("ID=", "ID_LIKE=")):
                    ids.append(line.split("=", 1)[1].strip().strip('"').strip("'").lower())
    except OSError:
        pass
    return (pretty or platform.system() or "Linux", " ".join(ids))


def _validate_archive_members(listing_stdout: str) -> tuple[bool, Optional[str]]:
    """Verify tar archive contains only safe relative entries (no path traversal)."""
    members = [ln.strip() for ln in listing_stdout.splitlines() if ln.strip()]
    if not members:
        return False, "Downloaded archive is empty."
    has_ollama_bin = False
    for entry in members:
        norm = entry.lstrip("./")
        if entry.startswith("/") or ".." in entry.split("/"):
            return False, f"Rejected unsafe archive entry: '{entry}'."
        if norm.endswith("bin/ollama") or norm == "ollama":
            has_ollama_bin = True
    if not has_ollama_bin:
        return False, "Archive does not contain an 'ollama' binary."
    return True, None


class AiEngineManager:
    """Manages local Ollama lifecycle, official installation, model library, and diagnostics."""

    def __init__(
        self,
        prefs_store: Optional[AiPreferencesStore] = None,
        client_factory: Optional[Callable[[str], OllamaClient]] = None,
        subprocess_run: Callable = subprocess.run,
        popen_cls: Callable = subprocess.Popen,
        which_fn: Callable[[str], Optional[str]] = shutil.which,
        disk_usage_fn: Callable = shutil.disk_usage,
        time_fn: Callable[[], float] = time.time,
        cache_ttl_seconds: float = 15.0,
    ) -> None:
        self._store = prefs_store if prefs_store is not None else AiPreferencesStore()
        self._prefs = self._store.load()
        self._client_factory = client_factory if client_factory is not None else OllamaClient
        self._subprocess_run = subprocess_run
        self._popen_cls = popen_cls
        self._which = which_fn
        self._disk_usage = disk_usage_fn
        self._time = time_fn
        self._cache_ttl = max(1.0, float(cache_ttl_seconds))

        self._lock = threading.Lock()
        self._cached_status: Optional[EngineStatus] = None
        self._managed_serve_proc: Optional[subprocess.Popen] = None
        self._remote_gpu_desc: str = ""

    @property
    def preferences(self) -> AiPreferences:
        with self._lock:
            return AiPreferences.from_dict(self._prefs.to_dict())

    def effective_backend(self) -> str:
        if is_brain_host() or not has_fleet_brain_ssh():
            return AI_BACKEND_LOCAL
        pref = normalize_ai_backend(self.preferences.ai_backend)
        if pref == AI_BACKEND_DEV_BRAIN:
            return AI_BACKEND_DEV_BRAIN
        if pref == AI_BACKEND_LOCAL:
            return AI_BACKEND_LOCAL
        return AI_BACKEND_DEV_BRAIN if is_nas_host() else AI_BACKEND_LOCAL

    def set_ai_backend(self, backend: str) -> OperationResult:
        norm = normalize_ai_backend(backend)
        if backend.strip().lower() not in VALID_AI_BACKENDS:
            return OperationResult(False, f"Invalid AI backend '{backend}'. Use auto, local, or dev-brain.")
        with self._lock:
            self._prefs.ai_backend = norm
            saved = self._store.save(self._prefs)
            self._cached_status = None
        if not saved:
            return OperationResult(False, "Failed to save AI host preference.")
        return OperationResult(True, f"AI host set to '{norm}'.")

    def get_client(self):
        if self.effective_backend() == AI_BACKEND_DEV_BRAIN and not is_brain_host():
            return SshBrainOllamaClient(subprocess_run=self._subprocess_run)
        url = validate_local_api_url(self.preferences.api_url)
        return self._client_factory(url)

    def invalidate_cache(self) -> None:
        with self._lock:
            self._cached_status = None

    def set_default_model(self, model_name: Optional[str]) -> OperationResult:
        if model_name is not None:
            valid = validate_model_name(model_name)
            if not valid:
                return OperationResult(success=False, message=f"Invalid model name: '{model_name}'.")
            model_name = valid
        with self._lock:
            self._prefs.default_model = model_name
            saved = self._store.save(self._prefs)
        if not saved:
            return OperationResult(success=False, message="Failed to save AI preferences.")
        return OperationResult(
            success=True,
            message=f"Default model set to '{model_name}'." if model_name else "Cleared default model.",
        )

    def find_ollama_binary(self) -> Optional[str]:
        found = self._which("ollama")
        if found:
            return found
        candidates = (
            "/usr/local/bin/ollama",
            "/usr/bin/ollama",
            os.path.expanduser("~/.local/bin/ollama"),
        )
        for path in candidates:
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return path
        return None

    def _read_cli_version(self, binary_path: str) -> Optional[str]:
        try:
            proc = self._subprocess_run(
                [binary_path, "--version"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            blob = f"{proc.stdout or ''} {proc.stderr or ''}"
            m = _VERSION_RE.search(blob)
            return m.group(1) if m else None
        except Exception:
            return None

    def _check_systemd_service(self) -> tuple[bool, Optional[str]]:
        systemctl = self._which("systemctl")
        if not systemctl:
            return False, None
        unit_exists = os.path.isfile("/etc/systemd/system/ollama.service") or os.path.isfile(
            "/usr/lib/systemd/system/ollama.service"
        )
        try:
            proc = self._subprocess_run(
                [systemctl, "is-active", "ollama"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            state = (proc.stdout or proc.stderr or "").strip().splitlines()
            state_str = state[0].strip() if state else None
            if proc.returncode == 0 or unit_exists or state_str in ("active", "inactive", "failed", "activating"):
                return True, state_str
        except Exception:
            pass
        return unit_exists, None

    def detect_status(self, force: bool = False) -> EngineStatus:
        """Detect Ollama installation, service state, version, API health, and installed models."""
        now = self._time()
        with self._lock:
            if (
                not force
                and self._cached_status is not None
                and (now - self._cached_status.checked_at) < self._cache_ttl
            ):
                return self._cached_status

        prefs = self.preferences
        eff = self.effective_backend()

        if eff == AI_BACKEND_DEV_BRAIN and not is_brain_host():
            ssh_bin = self._which("ssh") or "/usr/bin/ssh"
            remote_client = SshBrainOllamaClient(subprocess_run=self._subprocess_run)
            try:
                r_ver, r_models, r_running, r_gpu = remote_client.probe_bundle(timeout=5.0)
                with self._lock:
                    self._remote_gpu_desc = r_gpu
                    cur_default = self._prefs.default_model
                    names = {m.name for m in r_models}
                    if r_models and (cur_default is None or cur_default not in names):
                        self._prefs.default_model = _select_best_installed_model(r_models)
                        self._store.save(self._prefs)
                r_status = EngineStatus(
                    state=ENGINE_STATE_READY,
                    installed=True,
                    binary_path=ssh_bin,
                    version=r_ver,
                    api_url=SSH_BRAIN_API_URL,
                    api_responding=True,
                    service_managed=True,
                    service_state="remote-ssh (DEV-BRAIN)",
                    installed_models=r_models,
                    running_models=r_running,
                    other_apps_using_engine=True,
                    error_message=None,
                    checked_at=now,
                )
                with self._lock:
                    self._cached_status = r_status
                return r_status
            except Exception as remote_exc:
                # If explicitly pinned to dev-brain, report DEV-BRAIN SSH status directly;
                # if set to 'auto', fall back cleanly to local Ollama when DEV-BRAIN is offline.
                if prefs.ai_backend == AI_BACKEND_DEV_BRAIN:
                    err_status = EngineStatus(
                        state=ENGINE_STATE_STOPPED,
                        installed=os.path.isfile(ssh_bin),
                        binary_path=ssh_bin if os.path.isfile(ssh_bin) else None,
                        version=None,
                        api_url=SSH_BRAIN_API_URL,
                        api_responding=False,
                        service_managed=True,
                        service_state="remote-ssh offline",
                        installed_models=(),
                        running_models=(),
                        other_apps_using_engine=False,
                        error_message=str(remote_exc),
                        checked_at=now,
                    )
                    with self._lock:
                        self._cached_status = err_status
                    return err_status

        api_url = validate_local_api_url(prefs.api_url)
        binary = self.find_ollama_binary()
        svc_managed, svc_state = self._check_systemd_service()
        cli_version = self._read_cli_version(binary) if binary else None

        api_responding = False
        api_version = None
        installed_models: tuple[InstalledModel, ...] = ()
        running_models: tuple[str, ...] = ()
        error_msg = None

        try:
            client = self._client_factory(api_url)
            api_version = client.get_version(timeout=2.5)
            api_responding = True
            installed_models = client.list_models(timeout=3.5)
            running_models = client.list_running_models(timeout=2.5)
        except OllamaConnectionError:
            api_responding = False
        except OllamaApiError as exc:
            error_msg = str(exc)
        except Exception as exc:
            error_msg = str(exc)

        installed = bool(binary or api_responding)
        version = api_version or cli_version

        if api_responding:
            state = ENGINE_STATE_READY
        elif error_msg is not None:
            state = ENGINE_STATE_ERROR
        elif installed:
            state = ENGINE_STATE_STOPPED
        else:
            state = ENGINE_STATE_NOT_INSTALLED

        other_apps = bool(running_models) or (
            api_responding and svc_managed and self._managed_serve_proc is None
        )

        if installed_models:
            local_vram = _detect_local_vram_bytes(self._subprocess_run)
            with self._lock:
                cur_default = self._prefs.default_model
                names = {m.name for m in installed_models}
                store_path = getattr(self._store, "path", None)
                if cur_default is None or cur_default not in names:
                    self._prefs.default_model = _select_best_installed_model(
                        installed_models,
                        max_vram_bytes=local_vram,
                    )
                    self._store.save(self._prefs)
                elif isinstance(store_path, Path) and not store_path.is_file():
                    self._store.save(self._prefs)

        status = EngineStatus(
            state=state,
            installed=installed,
            binary_path=binary,
            version=version,
            api_url=api_url,
            api_responding=api_responding,
            service_managed=svc_managed,
            service_state=svc_state,
            installed_models=installed_models,
            running_models=running_models,
            other_apps_using_engine=other_apps,
            error_message=error_msg,
            checked_at=now,
        )
        with self._lock:
            self._cached_status = status
        return status

    def assess_hardware(
        self,
        snapshot: Optional[SystemSnapshot] = None,
        status: Optional[EngineStatus] = None,
    ) -> HardwareAssessment:
        st = status if status is not None else self.detect_status(force=False)
        installed_names = tuple(m.name for m in st.installed_models)
        hw = assess_hardware(snapshot=snapshot, installed_models=installed_names)
        if st.api_url == SSH_BRAIN_API_URL:
            gpu_note = self._remote_gpu_desc or "NVIDIA GeForce RTX 5080 Laptop GPU"
            return HardwareAssessment(
                ram_total_gb=hw.ram_total_gb,
                ram_available_gb=hw.ram_available_gb,
                disk_free_gb=hw.disk_free_gb,
                cpu_arch=hw.cpu_arch,
                gpu_name=gpu_note,
                gpu_vendor="nvidia-remote-ssh",
                gpu_vram_gb=15.9,
                gpu_ollama_compatible=True,
                execution_mode="DEV-BRAIN GPU via SSH",
                recommended_tier="performance",
                recommended_models=hw.recommended_models,
                installed_models=hw.installed_models,
                warnings=hw.warnings,
                summary=f"Remote AI on DEV-BRAIN via SSH ({gpu_note}) · Local host telemetry ({hw.ram_total_gb:.1f} GiB RAM)",
            )
        return hw

    def _free_disk_gb(self, path: str = "/") -> float:
        try:
            target = path if os.path.exists(path) else "/"
            return round(self._disk_usage(target).free / (1024.0 ** 3), 2)
        except OSError:
            return 0.0

    def check_install_compatibility(
        self,
        *,
        os_name: Optional[str] = None,
        distro_ids: Optional[str] = None,
        arch: Optional[str] = None,
        disk_free_gb: Optional[float] = None,
    ) -> CompatibilityCheck:
        """Check Ubuntu/Kubuntu Linux compatibility and prepare a transparent install plan."""
        if os_name is None or distro_ids is None:
            detected_os, detected_ids = _read_os_release()
            os_name = os_name or detected_os
            distro_ids = distro_ids if distro_ids is not None else detected_ids

        arch_val = (arch or platform.machine() or "unknown").lower()
        free_gb = disk_free_gb if disk_free_gb is not None else self._free_disk_gb("/usr/local")

        has_curl = bool(self._which("curl"))
        has_tar = bool(self._which("tar"))
        has_zstd = bool(self._which("zstd") or self._which("unzstd"))
        has_pkexec = bool(self._which("pkexec"))
        has_systemctl = bool(self._which("systemctl"))
        download_url = OFFICIAL_DOWNLOAD_URLS.get(arch_val)

        reasons = []
        if platform.system().lower() != "linux" and "linux" not in os_name.lower() and "ubuntu" not in os_name.lower():
            reasons.append(f"Unsupported OS '{os_name}'. DEV UTILITIES supports Linux (Ubuntu/Kubuntu).")
        if download_url is None:
            reasons.append(f"Unsupported CPU architecture '{arch_val}'. Official builds require x86_64 or arm64.")
        if free_gb < MIN_INSTALL_DISK_GB:
            reasons.append(
                f"Insufficient disk space ({free_gb:.1f} GiB free; at least {MIN_INSTALL_DISK_GB:.1f} GiB required)."
            )
        if not has_curl:
            reasons.append("Required tool 'curl' is not installed.")
        if not has_tar:
            reasons.append("Required tool 'tar' is not installed.")
        if not has_zstd:
            reasons.append("Required tool 'zstd' is not installed (needed to extract official .tar.zst archive).")

        if distro_ids and not any(k in distro_ids for k in ("ubuntu", "debian", "kubuntu")):
            reasons.append(
                f"Primary tested target is Ubuntu/Kubuntu; detected '{os_name}'. Proceeding is best-effort."
            )

        install_mode = (
            "system-wide (/usr/local) via system Polkit prompt (pkexec)"
            if has_pkexec
            else "user-local (~/.local)"
        )
        plan = (
            f"1. Download official Ollama Linux archive from {download_url or 'ollama.com'} into a temporary directory.",
            "2. Verify archive integrity and reject unsafe paths before extraction (no remote shell script is executed).",
            f"3. Install verified Ollama binaries into {install_mode}.",
            "4. Start local Ollama service on 127.0.0.1:11434 and verify version & API response.",
        )

        hard_blockers = [
            r for r in reasons if not r.startswith("Primary tested target")
        ]
        supported = len(hard_blockers) == 0

        return CompatibilityCheck(
            supported=supported,
            os_name=os_name,
            architecture=arch_val,
            disk_free_gb=free_gb,
            has_curl=has_curl,
            has_tar=has_tar,
            has_zstd=has_zstd,
            has_pkexec=has_pkexec,
            has_systemctl=has_systemctl,
            download_url=download_url,
            reasons=tuple(reasons),
            install_plan_steps=plan,
        )

    def install_ollama(
        self,
        *,
        user_approved: bool,
        system_wide: bool = True,
        progress_cb: Optional[Callable[[DownloadProgress], None]] = None,
        cancel_event: Optional[threading.Event] = None,
        compat: Optional[CompatibilityCheck] = None,
    ) -> OperationResult:
        """Install official Ollama release archive after explicit user approval, then verify."""
        if not user_approved:
            return OperationResult(
                success=False,
                message="Installation requires explicit user approval.",
                cancelled=True,
            )

        check = compat if compat is not None else self.check_install_compatibility()
        if not check.supported or not check.download_url:
            return OperationResult(
                success=False,
                message="System failed Ollama installation compatibility check.",
                details=" ".join(check.reasons),
                recovery_hint="Install missing tools (curl, tar, zstd) or free disk space, then retry.",
            )

        def emit(
            status: str,
            pct: Optional[float] = None,
            done: bool = False,
            cancelled: bool = False,
            error: Optional[str] = None,
        ) -> None:
            if progress_cb:
                progress_cb(
                    DownloadProgress(
                        target="Ollama",
                        status=status,
                        percent=pct,
                        done=done,
                        cancelled=cancelled,
                        error=error,
                    )
                )

        if cancel_event is not None and cancel_event.is_set():
            emit("Installation cancelled", cancelled=True, done=True)
            return OperationResult(success=False, message="Installation cancelled by user.", cancelled=True)

        curl_bin = self._which("curl") or "curl"
        tar_bin = self._which("tar") or "tar"
        zstd_bin = self._which("unzstd") or self._which("zstd") or "zstd"

        with tempfile.TemporaryDirectory(prefix="dev_utilities_ollama_install_") as tmpdir:
            archive_path = os.path.join(tmpdir, "ollama-linux.tar.zst")
            stage_dir = os.path.join(tmpdir, "stage")
            os.makedirs(stage_dir, exist_ok=True)

            emit("Downloading official Ollama Linux release archive…", pct=15.0)
            try:
                proc = self._popen_cls(
                    [curl_bin, "-fL", "--retry", "2", "-o", archive_path, check.download_url],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                while proc.poll() is None:
                    if cancel_event is not None and cancel_event.is_set():
                        proc.terminate()
                        try:
                            proc.wait(timeout=3)
                        except Exception:
                            proc.kill()
                        emit("Installation cancelled", cancelled=True, done=True)
                        return OperationResult(
                            success=False,
                            message="Ollama download cancelled by user.",
                            cancelled=True,
                        )
                    time.sleep(0.1)
                _out, err = proc.communicate()
                if proc.returncode != 0:
                    emit("Download failed", error=err.strip() or f"curl exit {proc.returncode}", done=True)
                    return OperationResult(
                        success=False,
                        message="Failed to download official Ollama archive.",
                        details=(err or "").strip() or f"curl exited with code {proc.returncode}",
                        recovery_hint="Verify internet access to https://ollama.com and sufficient temporary disk space.",
                    )
            except OSError as exc:
                emit("Download error", error=str(exc), done=True)
                return OperationResult(
                    success=False,
                    message=f"Unable to run curl: {exc}",
                    recovery_hint="Ensure curl is installed and executable.",
                )

            if cancel_event is not None and cancel_event.is_set():
                emit("Installation cancelled", cancelled=True, done=True)
                return OperationResult(success=False, message="Installation cancelled by user.", cancelled=True)

            emit("Verifying archive integrity and safe paths…", pct=50.0)
            list_res = self._subprocess_run(
                [tar_bin, f"--use-compress-program={zstd_bin}", "-tf", archive_path],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if list_res.returncode != 0:
                return OperationResult(
                    success=False,
                    message="Downloaded Ollama archive failed integrity check.",
                    details=(list_res.stderr or "").strip(),
                    recovery_hint="Retry the download or verify zstd/tar are up to date.",
                )
            safe_ok, safe_err = _validate_archive_members(list_res.stdout or "")
            if not safe_ok:
                return OperationResult(
                    success=False,
                    message="Archive verification rejected unsafe contents.",
                    details=safe_err,
                )

            emit("Extracting verified Ollama binaries…", pct=65.0)
            ext_res = self._subprocess_run(
                [tar_bin, f"--use-compress-program={zstd_bin}", "-xf", archive_path, "-C", stage_dir],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            if ext_res.returncode != 0:
                return OperationResult(
                    success=False,
                    message="Failed to extract Ollama archive.",
                    details=(ext_res.stderr or "").strip(),
                    recovery_hint="Check available disk space and try again.",
                )

            if cancel_event is not None and cancel_event.is_set():
                emit("Installation cancelled", cancelled=True, done=True)
                return OperationResult(success=False, message="Installation cancelled by user.", cancelled=True)

            if system_wide and check.has_pkexec:
                emit("Requesting system authorization to install to /usr/local…", pct=80.0)
                pkexec = self._which("pkexec") or "pkexec"
                cp_bin = self._which("cp") or "/bin/cp"
                src_bin = os.path.join(stage_dir, "bin")
                src_lib = os.path.join(stage_dir, "lib")
                install_targets = []
                if os.path.isdir(src_bin):
                    install_targets.append((src_bin, "/usr/local"))
                if os.path.isdir(src_lib):
                    install_targets.append((src_lib, "/usr/local"))
                if not install_targets:
                    return OperationResult(
                        success=False,
                        message="Extracted archive had unexpected layout (missing bin/ directory).",
                    )
                for src, dst in install_targets:
                    res = self._subprocess_run(
                        [pkexec, cp_bin, "-a", src, dst],
                        capture_output=True,
                        text=True,
                        timeout=120,
                        check=False,
                    )
                    if res.returncode in (126, 127):
                        emit("Authorization cancelled", cancelled=True, done=True)
                        return OperationResult(
                            success=False,
                            message="Administrator authorization was cancelled or denied.",
                            details=(res.stderr or "").strip() or "Polkit dialog dismissed.",
                            recovery_hint="Re-click Install Ollama and approve the system prompt, or install to user directory (~/.local).",
                            cancelled=True,
                        )
                    if res.returncode != 0:
                        return OperationResult(
                            success=False,
                            message="Failed to install Ollama files into /usr/local.",
                            details=(res.stderr or "").strip() or f"exit code {res.returncode}",
                            recovery_hint="Ensure /usr/local is writable with admin privileges and retry.",
                        )
            else:
                emit("Installing Ollama into user directory (~/.local)…", pct=80.0)
                user_prefix = os.path.expanduser("~/.local")
                try:
                    for sub in ("bin", "lib"):
                        s_sub = os.path.join(stage_dir, sub)
                        if os.path.isdir(s_sub):
                            shutil.copytree(s_sub, os.path.join(user_prefix, sub), dirs_exist_ok=True)
                except OSError as exc:
                    return OperationResult(
                        success=False,
                        message=f"Failed to copy Ollama binaries to ~/.local: {exc}",
                        recovery_hint="Check write permissions on ~/.local and available disk space.",
                    )

        emit("Starting and verifying local Ollama installation…", pct=92.0)
        self.invalidate_cache()
        post_status = self.detect_status(force=True)
        if post_status.state == ENGINE_STATE_STOPPED:
            self.start_service()
            time.sleep(0.6)
            post_status = self.detect_status(force=True)

        if not post_status.installed:
            emit("Verification failed", error="Binary not found after install", done=True)
            return OperationResult(
                success=False,
                message="Installation completed, but Ollama could not be verified on PATH.",
                recovery_hint="Confirm /usr/local/bin or ~/.local/bin is on PATH and click Recheck.",
            )

        if post_status.state == ENGINE_STATE_READY:
            emit(f"Ollama {post_status.version or ''} verified and ready", pct=100.0, done=True)
            return OperationResult(
                success=True,
                message=f"Ollama {post_status.version or ''} installed and verified at {post_status.binary_path}.",
            )

        emit("Installed (service stopped)", pct=100.0, done=True)
        return OperationResult(
            success=True,
            message=f"Ollama binary verified at {post_status.binary_path}, but service is not yet responding.",
            recovery_hint="Click 'Start Ollama' in AI Engine Manager to start the local service.",
        )

    def start_service(self) -> OperationResult:
        """Start local Ollama via systemd (Polkit) or user-managed `ollama serve`."""
        if self.effective_backend() == AI_BACKEND_DEV_BRAIN and not is_brain_host():
            return OperationResult(
                False,
                "DEV-BRAIN's Ollama service is managed directly on DEV-BRAIN.",
                recovery_hint="Click Recheck to verify SSH connectivity, or switch AI Host to 'This Machine'.",
            )
        status = self.detect_status(force=True)
        if status.state == ENGINE_STATE_READY:
            return OperationResult(success=True, message="Ollama is already running and ready.")
        if not status.installed or not status.binary_path:
            return OperationResult(
                success=False,
                message="Ollama is not installed.",
                recovery_hint="Use 'Install Ollama' first.",
            )

        if status.service_managed:
            pkexec = self._which("pkexec")
            systemctl = self._which("systemctl")
            if pkexec and systemctl:
                res = self._subprocess_run(
                    [pkexec, systemctl, "start", "ollama"],
                    capture_output=True,
                    text=True,
                    timeout=60,
                    check=False,
                )
                if res.returncode in (126, 127):
                    return OperationResult(
                        success=False,
                        message="Starting systemd ollama.service was cancelled or denied.",
                        cancelled=True,
                    )
                if res.returncode != 0:
                    return OperationResult(
                        success=False,
                        message="Failed to start systemd ollama.service.",
                        details=(res.stderr or "").strip() or f"exit code {res.returncode}",
                        recovery_hint="Inspect `systemctl status ollama` or run Diagnostics.",
                    )
                self.invalidate_cache()
                return OperationResult(success=True, message="Started Ollama system service.")

        env = os.environ.copy()
        env["OLLAMA_HOST"] = "127.0.0.1:11434"
        try:
            self._managed_serve_proc = self._popen_cls(
                [status.binary_path, "serve"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                start_new_session=True,
            )
            self.invalidate_cache()
            return OperationResult(success=True, message="Started local Ollama background server.")
        except OSError as exc:
            return OperationResult(
                success=False,
                message=f"Unable to launch Ollama server: {exc}",
                recovery_hint="Verify executable permissions on the Ollama binary.",
            )

    def stop_service(self, *, approved_if_in_use: bool = False) -> OperationResult:
        """Stop Ollama safely; refuses to disrupt other apps unless explicitly approved."""
        if self.effective_backend() == AI_BACKEND_DEV_BRAIN and not is_brain_host():
            return OperationResult(
                False,
                "Refusing to stop DEV-BRAIN's Ollama service remotely.",
                recovery_hint="Switch AI Host to 'This Machine' if you want to manage local Ollama.",
            )
        status = self.detect_status(force=True)
        if status.state == ENGINE_STATE_NOT_INSTALLED:
            return OperationResult(success=False, message="Ollama is not installed.")
        if status.state == ENGINE_STATE_STOPPED:
            return OperationResult(success=True, message="Ollama is already stopped.")

        if status.other_apps_using_engine and not approved_if_in_use:
            return OperationResult(
                success=False,
                message="Ollama appears to be shared or actively serving models. Explicit user approval is required before stopping.",
                recovery_hint="Confirm stop only if no other local applications depend on Ollama right now.",
            )

        if self._managed_serve_proc is not None and self._managed_serve_proc.poll() is None:
            try:
                self._managed_serve_proc.terminate()
                self._managed_serve_proc.wait(timeout=4)
            except Exception:
                try:
                    self._managed_serve_proc.kill()
                except Exception:
                    pass
            self._managed_serve_proc = None
            self.invalidate_cache()
            return OperationResult(success=True, message="Stopped DEV UTILITIES-managed Ollama server.")

        if status.service_managed:
            pkexec = self._which("pkexec")
            systemctl = self._which("systemctl")
            if not pkexec or not systemctl:
                return OperationResult(
                    success=False,
                    message="Stopping systemd ollama.service requires pkexec and systemctl.",
                    recovery_hint="Stop the service from your terminal: sudo systemctl stop ollama",
                )
            res = self._subprocess_run(
                [pkexec, systemctl, "stop", "ollama"],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            if res.returncode in (126, 127):
                return OperationResult(
                    success=False,
                    message="Stopping ollama.service was cancelled or denied.",
                    cancelled=True,
                )
            if res.returncode != 0:
                return OperationResult(
                    success=False,
                    message="Failed to stop ollama.service.",
                    details=(res.stderr or "").strip() or f"exit code {res.returncode}",
                )
            self.invalidate_cache()
            return OperationResult(success=True, message="Stopped Ollama system service.")

        return OperationResult(
            success=False,
            message="Ollama is running outside DEV UTILITIES and not managed by systemd; refusing to kill an external process automatically.",
            recovery_hint="Stop the external `ollama serve` process manually where it was started.",
        )

    def restart_service(self, *, approved_if_in_use: bool = False) -> OperationResult:
        """Restart local Ollama cleanly."""
        if self.effective_backend() == AI_BACKEND_DEV_BRAIN and not is_brain_host():
            return OperationResult(
                False,
                "DEV-BRAIN's Ollama service is managed directly on DEV-BRAIN.",
                recovery_hint="Switch AI Host to 'This Machine' if you want to manage local Ollama.",
            )
        status = self.detect_status(force=True)
        if not status.installed:
            return OperationResult(success=False, message="Ollama is not installed.")
        if status.other_apps_using_engine and not approved_if_in_use:
            return OperationResult(
                success=False,
                message="Ollama may be in use by another application. Explicit user approval is required to restart.",
            )

        if status.service_managed:
            pkexec = self._which("pkexec")
            systemctl = self._which("systemctl")
            if pkexec and systemctl:
                res = self._subprocess_run(
                    [pkexec, systemctl, "restart", "ollama"],
                    capture_output=True,
                    text=True,
                    timeout=60,
                    check=False,
                )
                if res.returncode in (126, 127):
                    return OperationResult(
                        success=False,
                        message="Restarting ollama.service was cancelled or denied.",
                        cancelled=True,
                    )
                if res.returncode != 0:
                    return OperationResult(
                        success=False,
                        message="Failed to restart ollama.service.",
                        details=(res.stderr or "").strip(),
                    )
                self.invalidate_cache()
                return OperationResult(success=True, message="Restarted Ollama system service.")

        stop_res = self.stop_service(approved_if_in_use=approved_if_in_use)
        if not stop_res.success and status.state == ENGINE_STATE_READY:
            return stop_res
        return self.start_service()

    def download_model(
        self,
        model_name: str,
        *,
        user_approved: bool,
        progress_cb: Optional[Callable[[DownloadProgress], None]] = None,
        cancel_event: Optional[threading.Event] = None,
        disk_free_gb: Optional[float] = None,
    ) -> OperationResult:
        """Download an official Ollama model after user approval and disk-space check."""
        if not user_approved:
            return OperationResult(
                success=False,
                message="Model download requires explicit user approval.",
                cancelled=True,
            )

        valid = validate_model_name(model_name)
        if not valid:
            return OperationResult(success=False, message=f"Invalid model tag: '{model_name}'.")

        catalog_entry = next((m for m in RECOMMENDED_MODEL_CATALOG if m.name == valid), None)
        required_gb = catalog_entry.min_disk_gb if catalog_entry else 2.5
        free_gb = disk_free_gb if disk_free_gb is not None else self._free_disk_gb(os.path.expanduser("~"))
        if free_gb < required_gb:
            return OperationResult(
                success=False,
                message=f"Insufficient disk space to download '{valid}' ({free_gb:.1f} GiB free; need at least {required_gb:.1f} GiB).",
                recovery_hint="Free disk space or choose a smaller lightweight model.",
            )

        status = self.detect_status(force=False)
        if status.state != ENGINE_STATE_READY:
            return OperationResult(
                success=False,
                message="Ollama service is not ready. Start Ollama before downloading models.",
                recovery_hint="Click 'Start Ollama' and wait for status READY.",
            )

        res = self.get_client().pull_model(valid, progress_cb=progress_cb, cancel_event=cancel_event)
        self.invalidate_cache()
        if res.success:
            verified = self.verify_model_available(valid)
            if not verified:
                return OperationResult(
                    success=False,
                    message=f"Download completed for '{valid}', but model was not found in local Ollama registry.",
                    recovery_hint="Click Recheck and verify Ollama storage permissions.",
                )
        return res

    def remove_model(self, model_name: str, *, user_approved: bool) -> OperationResult:
        if not user_approved:
            return OperationResult(
                success=False,
                message="Model removal requires explicit confirmation.",
                cancelled=True,
            )
        valid = validate_model_name(model_name)
        if not valid:
            return OperationResult(success=False, message=f"Invalid model tag: '{model_name}'.")
        res = self.get_client().delete_model(valid)
        self.invalidate_cache()
        if res.success:
            with self._lock:
                if self._prefs.default_model == valid:
                    self._prefs.default_model = None
                    self._store.save(self._prefs)
        return res

    def verify_model_available(self, model_name: str) -> bool:
        valid = validate_model_name(model_name)
        if not valid:
            return False
        status = self.detect_status(force=True)
        want_low = valid.lower()
        want_base = want_low.split(":", 1)[0]
        for m in status.installed_models:
            m_low = m.name.lower()
            if m_low == want_low or m_low.split(":", 1)[0] == want_base:
                return True
        return False

    def recommend_for_task(
        self,
        task_description: str,
        snapshot: Optional[SystemSnapshot] = None,
    ) -> TaskRecommendationReport:
        st = self.detect_status(force=False)
        hw = self.assess_hardware(snapshot=snapshot, status=st)
        return recommend_models_for_task(
            task_description=task_description,
            snapshot=snapshot,
            status=st,
            hw=hw,
        )

    def search_huggingface(
        self,
        query: str,
        snapshot: Optional[SystemSnapshot] = None,
        limit: int = 12,
    ) -> tuple[HuggingFaceModelEntry, ...]:
        st = self.detect_status(force=False)
        hw = self.assess_hardware(snapshot=snapshot, status=st)
        return search_huggingface_gguf(query=query, hw=hw, limit=limit)

    def import_gguf_file(
        self,
        gguf_path: Path,
        model_name: Optional[str] = None,
        progress_cb: Optional[Callable[[DownloadProgress], None]] = None,
    ) -> OperationResult:
        """Import a downloaded .gguf file (e.g. from Hugging Face) directly into local Ollama."""
        target_file = Path(gguf_path).expanduser().resolve()
        if not target_file.is_file() or target_file.suffix.lower() != ".gguf":
            return OperationResult(False, f"GGUF file not found or invalid extension: {target_file}")
        status = self.detect_status(force=False)
        binary = status.binary_path or self.find_ollama_binary()
        if not binary:
            return OperationResult(
                False,
                "Ollama binary not found on this machine.",
                recovery_hint="Click 'Install Ollama' first, then import your .gguf model.",
            )
        if status.state != ENGINE_STATE_READY:
            self.start_service()
            time.sleep(0.5)

        stem = re.sub(r"[^a-zA-Z0-9._-]+", "-", target_file.stem).strip("-").lower()
        derived = f"hf-{stem[:48]}:latest" if stem else "hf-imported:latest"
        valid_tag = validate_model_name(model_name or derived) or "hf-imported:latest"

        if progress_cb:
            progress_cb(
                DownloadProgress(
                    target=valid_tag,
                    status=f"Importing {target_file.name} into local Ollama…",
                    percent=25.0,
                )
            )

        with tempfile.TemporaryDirectory(prefix="dev-utilities-gguf-") as tmpdir:
            modelfile = Path(tmpdir) / "Modelfile"
            escaped_path = str(target_file).replace("\\", "\\\\").replace('"', '\\"')
            modelfile.write_text(f'FROM "{escaped_path}"\n', encoding="utf-8")
            try:
                proc = self._subprocess_run(
                    [binary, "create", valid_tag, "-f", str(modelfile)],
                    capture_output=True,
                    text=True,
                    timeout=300,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                return OperationResult(False, f"Timed out while importing '{target_file.name}'.")
            except OSError as exc:
                return OperationResult(False, f"Failed to execute ollama create: {exc}")

        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            return OperationResult(
                False,
                f"Ollama rejected GGUF import for '{target_file.name}'.",
                details=detail[:320] if detail else f"exit code {proc.returncode}",
                recovery_hint="Ensure the .gguf download finished completely and is a supported llama.cpp architecture.",
            )

        self.invalidate_cache()
        if progress_cb:
            progress_cb(
                DownloadProgress(
                    target=valid_tag,
                    status="Imported into local Ollama",
                    percent=100.0,
                    done=True,
                )
            )
        return OperationResult(
            True,
            f"Imported '{target_file.name}' into local Ollama as '{valid_tag}'.",
        )

    def test_connection(self) -> OperationResult:
        status = self.detect_status(force=True)
        if status.state == ENGINE_STATE_READY:
            return OperationResult(
                success=True,
                message=f"Connected to local Ollama {status.version or ''} at {status.api_url} ({len(status.installed_models)} model(s)).",
            )
        if status.state == ENGINE_STATE_STOPPED:
            return OperationResult(
                success=False,
                message="Ollama is installed, but the local API is not responding.",
                recovery_hint="Click 'Start Ollama' to start the local service.",
            )
        if status.state == ENGINE_STATE_NOT_INSTALLED:
            return OperationResult(
                success=False,
                message="Ollama is not installed on this system.",
                recovery_hint="Click 'Install Ollama' to set up the official local engine.",
            )
        return OperationResult(
            success=False,
            message=f"Connection check failed: {status.error_message or 'Unknown error'}",
            recovery_hint="Run Diagnostics & Repair to troubleshoot.",
        )

    def test_model(self, model_name: Optional[str] = None) -> OperationResult:
        target = model_name or self.preferences.default_model
        if not target:
            return OperationResult(
                success=False,
                message="No default model is selected.",
                recovery_hint="Select an installed model or download a recommended model first.",
            )
        if not self.verify_model_available(target):
            return OperationResult(
                success=False,
                message=f"Model '{target}' is not installed locally.",
                recovery_hint="Download the model from the Model Library or select another installed model.",
            )
        return self.get_client().test_model(target)

    def run_diagnostics(self) -> DiagnosticReport:
        status = self.detect_status(force=True)
        prefs = self.preferences
        free_gb = self._free_disk_gb(os.path.expanduser("~"))

        if status.api_url == SSH_BRAIN_API_URL:
            checks = [
                ("SSH client binary", bool(status.binary_path), f"Found at {status.binary_path}" if status.binary_path else "Missing /usr/bin/ssh"),
                ("Private SSH endpoint", True, "ssh://dev-brain -> 127.0.0.1:11434 (loopback-only on DEV-BRAIN)"),
                ("DEV-BRAIN Ollama reachable", status.api_responding, f"Responding (v{status.version})" if status.api_responding else (status.error_message or "SSH/Ollama unreachable")),
                ("DEV-BRAIN models available", len(status.installed_models) > 0, f"{len(status.installed_models)} model(s) ready on DEV-BRAIN" if status.installed_models else "No models detected"),
            ]
            suggestions = []
            if not status.api_responding:
                suggestions.append("Verify `ssh dev-brain` connectivity or switch AI Host to 'This Machine'.")
            passed = sum(1 for _, ok, _ in checks if ok)
            return DiagnosticReport(
                checks=tuple(checks),
                summary=f"{passed}/{len(checks)} DEV-BRAIN SSH AI checks passed ({status.state.upper()}).",
                suggestions=tuple(suggestions),
            )

        checks = []
        suggestions = []

        checks.append(
            (
                "Ollama binary",
                bool(status.binary_path),
                f"Found at {status.binary_path}" if status.binary_path else "Not found in PATH or standard directories",
            )
        )
        if not status.binary_path:
            suggestions.append("Install official Ollama via the 'Install Ollama' button.")

        local_ok = is_local_api_url(prefs.api_url)
        checks.append(
            (
                "Localhost-only endpoint",
                local_ok,
                prefs.api_url if local_ok else f"Invalid non-local endpoint '{prefs.api_url}'",
            )
        )
        if not local_ok:
            suggestions.append("Click 'Repair Common Issues' to reset endpoint to http://127.0.0.1:11434.")

        checks.append(
            (
                "Ollama API reachable",
                status.api_responding,
                f"Responding (v{status.version})" if status.api_responding else "Connection refused / stopped",
            )
        )
        if status.installed and not status.api_responding:
            suggestions.append("Click 'Start Ollama' or check `systemctl status ollama`.")

        checks.append(
            (
                "Local models installed",
                len(status.installed_models) > 0,
                f"{len(status.installed_models)} model(s) ready" if status.installed_models else "No local models installed yet",
            )
        )
        if status.api_responding and not status.installed_models:
            suggestions.append("Download a hardware-compatible model from the Model Library.")

        disk_ok = free_gb >= 2.5
        checks.append(
            (
                "Available disk space",
                disk_ok,
                f"{free_gb:.1f} GiB free",
            )
        )
        if not disk_ok:
            suggestions.append("Free at least 2.5 GiB of disk space before downloading models.")

        passed = sum(1 for _, ok, _ in checks if ok)
        summary = f"{passed}/{len(checks)} diagnostic checks passed ({status.state.upper()})."
        return DiagnosticReport(checks=tuple(checks), summary=summary, suggestions=tuple(suggestions))

    def repair_common_issues(self) -> OperationResult:
        """Safely repair local endpoint config, ensure ~/.ollama exists, and re-verify."""
        actions = []
        with self._lock:
            if self._prefs.api_url != DEFAULT_LOCAL_OLLAMA_URL or not is_local_api_url(self._prefs.api_url):
                self._prefs.api_url = DEFAULT_LOCAL_OLLAMA_URL
                actions.append("Reset API endpoint to http://127.0.0.1:11434")
            self._store.save(self._prefs)

        ollama_dir = os.path.expanduser("~/.ollama")
        if not os.path.isdir(ollama_dir):
            try:
                os.makedirs(ollama_dir, exist_ok=True)
                actions.append(f"Created local directory {ollama_dir}")
            except OSError:
                pass

        self.invalidate_cache()
        status = self.detect_status(force=True)
        if status.state == ENGINE_STATE_STOPPED:
            start_res = self.start_service()
            if start_res.success:
                actions.append("Started Ollama service")
                time.sleep(0.4)
                status = self.detect_status(force=True)
            else:
                return OperationResult(
                    success=False,
                    message="Repair applied local config checks, but Ollama could not be started automatically.",
                    details=start_res.message,
                    recovery_hint=start_res.recovery_hint,
                )

        if not actions:
            actions.append("Refreshed engine detection cache and verified local configuration")

        return OperationResult(
            success=status.state == ENGINE_STATE_READY,
            message="; ".join(actions) + f". Current state: {status.state.upper()}.",
            recovery_hint=(
                None
                if status.state == ENGINE_STATE_READY
                else "Ensure Ollama is installed and running, then click Test Connection."
            ),
        )


# ---------------------------------------------------------------------------
# Grounded Local DEV UTILITIES AI Assistant
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = (
    "You are DEV UTILITIES' local Linux hardware and system intelligence assistant.\n"
    "STRICT RULES:\n"
    "1. Ground every factual statement strictly in the real telemetry provided below.\n"
    "2. Never invent, estimate, or fabricate any sensor reading, process, temperature, or hardware spec.\n"
    "3. If a metric is marked Unavailable, Unsupported, or Permission Restricted, state that honestly.\n"
    "4. Always clearly separate:\n"
    "   - Observed Measurements (exact figures from DEV UTILITIES telemetry)\n"
    "   - Hypotheses / Likely Causes (clearly labeled as hypotheses)\n"
    "   - Proposed Next Steps (advisory only; explicitly note user approval is required before any system change)\n"
    "5. Never claim to execute shell commands or modify the system.\n"
    "6. Be concise, precise, and technically helpful."
)


def build_telemetry_context(
    snapshot: Optional[SystemSnapshot],
    alerts: Iterable[AlertRecord] = (),
    processes: Iterable[ProcessInfo] = (),
    power_summary: Optional[str] = None,
) -> str:
    """Format a compact, privacy-safe summary of real DEV UTILITIES telemetry for the local model."""
    clean_power = str(power_summary).strip() if power_summary is not None and str(power_summary).strip() else None
    if snapshot is None:
        if clean_power:
            return f"TELEMETRY STATUS: No live snapshot collected yet.\nPower Profile / Turbo State: {clean_power}"
        return "TELEMETRY STATUS: No live snapshot collected yet."

    lines: list[str] = ["=== REAL DEV UTILITIES TELEMETRY SNAPSHOT ==="]
    sysinfo = snapshot.system
    lines.append(
        f"System: {sysinfo.os_name} | Kernel {sysinfo.kernel} | Arch {sysinfo.architecture} | Uptime "
        f"{format_uptime(sysinfo.uptime_seconds)}"
    )

    cpu = snapshot.cpu
    lines.append(
        f"CPU: {cpu.model_name or 'Unknown'} | Usage {format_percent(cpu.percent)} | Clock "
        f"{format_clock(cpu.freq_current_mhz)} (max {format_clock(cpu.freq_max_mhz)}) | Temp "
        f"{format_temp(cpu.temperature_c)} | Power "
        f"{format_power(cpu.power_watts) if cpu.power_watts is not None else (cpu.power_status or 'Unavailable')} | Throttling: "
        f"{cpu.throttle_status or 'Unavailable'}"
    )
    if cpu.load_avg is not None:
        lines.append(f"Load Average (1m/5m/15m): {cpu.load_avg[0]:.2f} / {cpu.load_avg[1]:.2f} / {cpu.load_avg[2]:.2f}")

    if clean_power:
        lines.append(f"Power Profile / Turbo State: {clean_power}")

    if snapshot.memory is not None:
        m = snapshot.memory
        lines.append(
            f"RAM: {format_bytes_gb(m.used_bytes)} / {format_bytes_gb(m.total_bytes)} ({m.percent:.1f}%), Available "
            f"{format_bytes_gb(m.available_bytes)}"
        )
    else:
        lines.append("RAM: Unavailable")

    if snapshot.swap is not None and snapshot.swap.available:
        sw = snapshot.swap
        lines.append(
            f"Swap: {format_bytes_gb(sw.used_bytes)} / {format_bytes_gb(sw.total_bytes)} ({format_percent(sw.percent)})"
        )
    else:
        lines.append("Swap: Unavailable")

    gpu = snapshot.gpu
    if gpu.available:
        ff = getattr(gpu, "form_factor", "Discrete GPU") or "Discrete GPU"
        sec = getattr(gpu, "secondary_gpus", ()) or ()
        sec_note = f" | Secondary GPUs: {', '.join(sec)}" if sec else ""
        lines.append(
            f"GPU ({ff}): {gpu.name or 'GPU'} | Util {format_percent(gpu.utilization_percent)} | VRAM "
            f"{format_mb_as_gb(gpu.memory_used_mb)} / {format_mb_as_gb(gpu.memory_total_mb)} ({format_percent(gpu.memory_percent)}) | Temp "
            f"{format_temp(gpu.temperature_c)} | Power {format_power(gpu.power_draw_watts, gpu.power_limit_watts)} | Clocks Core "
            f"{format_clock_mhz(gpu.clock_graphics_mhz)} / Mem {format_clock_mhz(gpu.clock_memory_mhz)} | Fan "
            f"{format_percent(gpu.fan_speed_percent, 0)}{sec_note}"
        )
    else:
        lines.append(f"GPU: Unavailable ({gpu.reason or 'not detected'})")

    if snapshot.disks:
        disk_parts = [
            f"{d.mountpoint} {d.percent:.1f}% ({format_bytes_gb(d.free_bytes)} free)"
            for d in snapshot.disks[:4]
        ]
        lines.append("Storage Volumes: " + " | ".join(disk_parts))

    if snapshot.drives:
        drv_parts = [
            f"{drv.model or drv.name} ({drv.transport}, SMART: {drv.smart_status}"
            + (f", {format_temp(drv.temperature_c)}" if drv.temperature_c is not None else "")
            + ")"
            for drv in snapshot.drives[:4]
        ]
        lines.append("Drive Health: " + " | ".join(drv_parts))

    if snapshot.nvme_temperatures:
        nv_parts = [f"{t.label} {format_temp(t.current_c)}" for t in snapshot.nvme_temperatures[:4]]
        lines.append("NVMe Temperatures: " + ", ".join(nv_parts))

    if snapshot.fans:
        fan_parts = [f"{f.label}: {f.rpm} RPM" for f in snapshot.fans[:4]]
        lines.append("Fans: " + ", ".join(fan_parts))
    else:
        lines.append("Fans: Unavailable")

    if snapshot.battery.available:
        b = snapshot.battery
        lines.append(
            f"Battery: {format_percent(b.percent, 0)} ({b.status or 'Unknown'}), Health "
            f"{format_percent(b.health_percent, 1)}"
        )

    if snapshot.network is not None:
        n = snapshot.network
        lines.append(
            f"Network: Down {format_rate(n.download_bytes_per_sec)} | Up {format_rate(n.upload_bytes_per_sec)} | Active Connections "
            f"{len(n.connections)}"
        )

    alert_list = list(alerts)
    if alert_list:
        lines.append("Active Alerts:")
        for a in alert_list[:6]:
            lines.append(f"  - [{a.severity}] {a.title}: {a.message}")
    else:
        lines.append("Active Alerts: None (all metrics within thresholds)")

    proc_list = sorted(processes, key=lambda p: (-p.cpu_percent, -p.memory_percent))[:8]
    if proc_list:
        lines.append("Top Processes (name, CPU%, MEM%, RSS, status):")
        for p in proc_list:
            flags = []
            if p.high_resource:
                flags.append("HIGH_LOAD")
            if p.unresponsive:
                flags.append("UNRESPONSIVE")
            f_str = f" [{' '.join(flags)}]" if flags else ""
            lines.append(
                f"  - {p.name} (PID {p.pid}): CPU {p.cpu_percent:.1f}%, MEM {p.memory_percent:.1f}%, RSS "
                f"{format_bytes(p.memory_rss_bytes)}, {p.status}{f_str}"
            )

    return "\n".join(lines)


class LocalAiAssistant:
    """Answers user questions about real DEV UTILITIES telemetry via the local Ollama engine."""

    def __init__(
        self,
        manager: AiEngineManager,
        power_summary_provider: Optional[Callable[[], Optional[str]]] = None,
    ) -> None:
        self._manager = manager
        self._power_summary_provider = power_summary_provider

    def ask(
        self,
        question: str,
        *,
        snapshot: Optional[SystemSnapshot],
        alerts: Iterable[AlertRecord] = (),
        processes: Iterable[ProcessInfo] = (),
        model_name: Optional[str] = None,
        power_summary: Optional[str] = None,
    ) -> OperationResult:
        cleaned_q = (question or "").strip()
        if not cleaned_q:
            return OperationResult(success=False, message="Please enter a question for DEV UTILITIES AI.")
        if len(cleaned_q) > 2000:
            cleaned_q = cleaned_q[:2000]

        status = self._manager.detect_status(force=False)
        if status.state != ENGINE_STATE_READY:
            return OperationResult(
                success=False,
                message="Ollama AI Engine is not ready.",
                details=status.error_message,
                recovery_hint="Open the Local AI tab to check local Ollama or DEV-BRAIN SSH connectivity.",
            )

        target_model = model_name or self._manager.preferences.default_model
        if not target_model:
            return OperationResult(
                success=False,
                message="No AI model is selected.",
                recovery_hint="Select an available model in the Local AI tab.",
            )

        if not any(m.name == target_model for m in status.installed_models):
            return OperationResult(
                success=False,
                message=f"Selected model '{target_model}' is not available on {status.api_url}.",
                recovery_hint="Select one of the listed models in the Local AI tab.",
            )

        effective_power = power_summary
        if effective_power is None and self._power_summary_provider is not None:
            try:
                effective_power = self._power_summary_provider()
            except Exception:
                effective_power = None

        context = build_telemetry_context(
            snapshot,
            alerts=alerts,
            processes=processes,
            power_summary=effective_power,
        )
        messages = [
            {"role": "system", "content": f"{SYSTEM_PROMPT}\n\n{context}"},
            {"role": "user", "content": cleaned_q},
        ]
        client = (
            SshBrainOllamaClient(subprocess_run=self._manager._subprocess_run)
            if status.api_url == SSH_BRAIN_API_URL
            else self._manager._client_factory(validate_local_api_url(status.api_url))
        )
        return client.chat(target_model, messages)


# ---------------------------------------------------------------------------
# Task-Driven System Scan, LLM Matchmaker & Hugging Face GGUF Integration
# ---------------------------------------------------------------------------

TASK_PRESETS: tuple[tuple[str, str, str], ...] = (
    (
        "diagnostics",
        "Hardware Diagnostics & Thermals",
        "Diagnose my CPU/GPU temperatures, throttling, fan speeds, RAM/swap pressure, and NVMe SMART drive health.",
    ),
    (
        "coding",
        "Coding, Python & Linux Scripts",
        "Write and debug Linux bash commands, Python automation scripts, systemd units, and configuration files.",
    ),
    (
        "reasoning",
        "Deep Root-Cause Reasoning",
        "Perform step-by-step root-cause analysis, complex troubleshooting, and technical architecture reasoning.",
    ),
    (
        "security_logs",
        "Process, Network & Security Audit",
        "Inspect active network sockets, unfamiliar processes, high I/O workloads, and system logs.",
    ),
    (
        "fast_light",
        "Fast Low-Resource Background Chat",
        "Respond quickly using minimal VRAM and RAM while other heavy apps or games are running.",
    ),
    (
        "general",
        "General Assistant & Summarization",
        "General Q&A, concise summaries, documentation explanations, and everyday productivity.",
    ),
)

# Curated Ollama + Hugging Face GGUF candidates tagged by task affinity
_TASK_MODEL_POOL: tuple[dict[str, object], ...] = (
    {
        "tag": "gemma4:12b",
        "name": "Gemma 4 (12B)",
        "source": "Ollama Library",
        "size_gb": 8.1,
        "min_vram_gb": 10.0,
        "min_ram_gb": 16.0,
        "tasks": ("diagnostics", "reasoning", "security_logs", "general"),
        "why": "High-accuracy 12B technical analyst ideal for 12+ GiB VRAM GPUs.",
    },
    {
        "tag": "qwen2.5-coder:14b",
        "name": "Qwen 2.5 Coder (14B)",
        "source": "Ollama Library",
        "size_gb": 9.0,
        "min_vram_gb": 11.0,
        "min_ram_gb": 20.0,
        "tasks": ("coding", "security_logs", "diagnostics"),
        "why": "Workstation-grade Linux, Python, Bash, and systems engineering specialist.",
    },
    {
        "tag": "qwen3:8b",
        "name": "Qwen 3 (8B)",
        "source": "Ollama Library",
        "size_gb": 5.2,
        "min_vram_gb": 6.5,
        "min_ram_gb": 12.0,
        "tasks": ("diagnostics", "reasoning", "general", "security_logs"),
        "why": "Strong reasoning & hardware diagnostics that fit comfortably inside 8 GiB VRAM (RTX 3070 / RX 7600).",
    },
    {
        "tag": "qwen2.5-coder:7b",
        "name": "Qwen 2.5 Coder (7B)",
        "source": "Ollama Library",
        "size_gb": 4.7,
        "min_vram_gb": 5.8,
        "min_ram_gb": 10.0,
        "tasks": ("coding", "diagnostics", "security_logs"),
        "why": "Top 7B code & Linux CLI diagnostician fitting 6–8 GiB GPUs (RTX 3060 / 3070).",
    },
    {
        "tag": "hf.co/Qwen/Qwen2.5-Coder-7B-Instruct-GGUF",
        "name": "Qwen 2.5 Coder 7B GGUF",
        "source": "Hugging Face GGUF",
        "size_gb": 4.7,
        "min_vram_gb": 5.8,
        "min_ram_gb": 10.0,
        "tasks": ("coding", "security_logs"),
        "why": "Direct Hugging Face GGUF pull for Linux scripting, Python, and log parsing.",
    },
    {
        "tag": "hf.co/bartowski/DeepSeek-R1-Distill-Qwen-7B-GGUF:Q4_K_M",
        "name": "DeepSeek-R1 Distill Qwen 7B (Q4_K_M)",
        "source": "Hugging Face GGUF",
        "size_gb": 4.7,
        "min_vram_gb": 6.0,
        "min_ram_gb": 12.0,
        "tasks": ("reasoning", "diagnostics"),
        "why": "Distilled chain-of-thought reasoning GGUF from Hugging Face for deep fault analysis.",
    },
    {
        "tag": "gemma3:4b",
        "name": "Gemma 3 (4B)",
        "source": "Ollama Library",
        "size_gb": 3.3,
        "min_ram_gb": 8.0,
        "min_vram_gb": 4.2,
        "tasks": ("diagnostics", "general", "fast_light"),
        "why": "Sweet-spot 4B model for 6 GiB+ GPUs (RTX 3060) or fast CPU+RAM systems.",
    },
    {
        "tag": "hf.co/unsloth/gemma-3-4b-it-GGUF:Q4_K_M",
        "name": "Gemma 3 4B Instruct (Q4_K_M)",
        "source": "Hugging Face GGUF",
        "size_gb": 2.6,
        "min_ram_gb": 8.0,
        "min_vram_gb": 3.6,
        "tasks": ("diagnostics", "general", "fast_light"),
        "why": "Compact Q4_K_M Hugging Face GGUF build with low VRAM footprint.",
    },
    {
        "tag": "phi4-mini:3.8b",
        "name": "Phi-4 Mini (3.8B)",
        "source": "Ollama Library",
        "size_gb": 2.5,
        "min_ram_gb": 8.0,
        "min_vram_gb": 3.5,
        "tasks": ("reasoning", "diagnostics", "security_logs"),
        "why": "High technical density per gigabyte for structured diagnostics on 4–8 GiB GPUs or CPU.",
    },
    {
        "tag": "llama3.2:3b",
        "name": "Llama 3.2 (3B)",
        "source": "Ollama Library",
        "size_gb": 2.0,
        "min_ram_gb": 6.0,
        "min_vram_gb": 2.8,
        "tasks": ("fast_light", "general", "diagnostics"),
        "why": "Fast, responsive 3B assistant that runs smoothly on any iGPU, CPU, or entry dGPU.",
    },
    {
        "tag": "hf.co/Qwen/Qwen2.5-Coder-3B-Instruct-GGUF",
        "name": "Qwen 2.5 Coder 3B GGUF",
        "source": "Hugging Face GGUF",
        "size_gb": 2.1,
        "min_ram_gb": 6.0,
        "min_vram_gb": 2.8,
        "tasks": ("coding", "fast_light"),
        "why": "Lightweight coding & shell assistant from Hugging Face for modest VRAM/RAM.",
    },
    {
        "tag": "qwen2.5:1.5b",
        "name": "Qwen 2.5 (1.5B)",
        "source": "Ollama Library",
        "size_gb": 1.0,
        "min_ram_gb": 4.0,
        "min_vram_gb": 1.6,
        "tasks": ("fast_light", "diagnostics", "general"),
        "why": "Ultra-low-resource 1.5B model for instant answers on CPU-only or background HUD sessions.",
    },
)


def classify_task_intent(task_description: str) -> tuple[str, str]:
    """Classify a user's natural-language job description into a task profile key and title."""
    txt = (task_description or "").strip().lower()
    for key, title, _desc in TASK_PRESETS:
        if txt == key:
            return (key, title)
    if any(w in txt for w in ("code", "coding", "python", "bash", "script", "shell", "programming", "regex", "git", "compile")):
        return ("coding", "Coding, Python & Linux Scripts")
    if any(w in txt for w in ("socket", "network", "port", "security", "audit", "process", "zombie", "log", "firewall")):
        return ("security_logs", "Process, Network & Security Audit")
    if any(w in txt for w in ("fast", "light", "low ram", "low vram", "minimal", "quick", "background", "battery", "small")):
        return ("fast_light", "Fast Low-Resource Background Chat")
    if any(w in txt for w in ("reason", "math", "deep", "complex", "architect", "plan", "root cause", "think")):
        return ("reasoning", "Deep Root-Cause Reasoning")
    if any(w in txt for w in ("diagnos", "hardware", "temp", "thermal", "throttl", "gpu", "cpu", "smart", "nvme", "fan", "slow")):
        return ("diagnostics", "Hardware Diagnostics & Thermals")
    if not txt:
        return ("diagnostics", "Hardware Diagnostics & Thermals")
    return ("general", "General Assistant & Summarization")


def _hardware_fit_for_size(
    size_gb: float,
    min_vram_gb: float,
    min_ram_gb: float,
    hw: HardwareAssessment,
) -> tuple[bool, str, int]:
    """Return (fits_machine, fit_label, fit_score) for a model against scanned hardware."""
    if hw.disk_free_gb > 0 and hw.disk_free_gb < (size_gb + 1.0):
        return (False, f"Needs {size_gb + 1.0:.1f} GiB free disk", -50)
    vram = hw.gpu_vram_gb or 0.0
    if hw.gpu_ollama_compatible and vram > 0:
        # 88% usable VRAM budget leaves headroom for KV cache + display/CUDA context
        if size_gb <= vram * 0.88 or (min_vram_gb > 0 and vram >= min_vram_gb):
            return (True, f"Fits 100% in GPU VRAM ({vram:.1f} GiB)", 30)
        if hw.ram_total_gb >= max(min_ram_gb, size_gb * 1.8):
            return (True, "Hybrid GPU + System RAM offload", 12)
        return (False, f"Exceeds {vram:.1f} GiB VRAM", -20)
    if hw.ram_total_gb >= max(min_ram_gb, size_gb * 2.0) and size_gb <= 6.0:
        return (True, f"CPU + System RAM ({hw.ram_total_gb:.0f} GiB)", 18)
    return (False, "Requires more GPU VRAM or RAM", -25)


def recommend_models_for_task(
    task_description: str,
    snapshot: Optional[SystemSnapshot] = None,
    status: Optional[EngineStatus] = None,
    hw: Optional[HardwareAssessment] = None,
) -> TaskRecommendationReport:
    """Scan live system hardware + installed models and recommend the best LLMs for a described task."""
    installed_models = status.installed_models if status is not None else ()
    installed_names = tuple(m.name for m in installed_models)
    assessment = hw if hw is not None else assess_hardware(snapshot=snapshot, installed_models=installed_names)
    task_key, task_label = classify_task_intent(task_description)

    suggestions: list[tuple[int, TaskModelSuggestion]] = []
    best_local_name: Optional[str] = None
    best_local_why: Optional[str] = None
    best_local_score = -999

    # 1. Score ALREADY-INSTALLED local models FIRST so the user never downloads unnecessarily
    for inst in installed_models:
        low = inst.name.lower()
        sz_gb = round(inst.size_bytes / (1024.0 ** 3), 2) if inst.size_bytes > 0 else 3.0
        fits, fit_lbl, fit_pts = _hardware_fit_for_size(sz_gb, sz_gb * 1.15, max(4.0, sz_gb * 1.8), assessment)
        if not fits and assessment.gpu_vendor != "nvidia-remote-ssh":
            continue
        score = 50 + max(0, fit_pts)
        if task_key == "coding" and ("coder" in low or "code" in low):
            score += 35
        elif task_key in ("diagnostics", "security_logs") and any(k in low for k in ("gemma4", "qwen3", "coder", "gemma3", "phi4", "qwen2.5")):
            score += 28
        elif task_key == "reasoning" and any(k in low for k in ("gemma4", "qwen3", "deepseek", "qwq", "phi4")):
            score += 32
        elif task_key == "fast_light" and sz_gb <= 3.6:
            score += 34
        elif task_key != "fast_light" and 3.0 <= sz_gb <= 9.5:
            score += 14

        local_fit = (
            "Ready on DEV-BRAIN GPU (0 GB download)"
            if assessment.gpu_vendor == "nvidia-remote-ssh"
            else f"Ready Locally · {fit_lbl}"
        )
        why = f"Already installed on your system ({sz_gb:.1f} GiB) — best immediate local match for {task_label}."
        if score > best_local_score:
            best_local_score = score
            best_local_name = inst.name
            best_local_why = why
        suggestions.append(
            (
                score + 100,
                TaskModelSuggestion(
                    tag=inst.name,
                    display_name=f"{inst.name} (Installed)",
                    source="Installed Locally",
                    size_gb=sz_gb,
                    fit_label=local_fit,
                    reason=why,
                    already_installed=True,
                ),
            )
        )

    installed_low_bases = {m.name.lower().split(":", 1)[0] for m in installed_models} | {
        m.name.lower() for m in installed_models
    }

    # 2. Rank downloadable Ollama Library + Hugging Face GGUF models tailored to hardware & task
    for entry in _TASK_MODEL_POOL:
        tag = str(entry["tag"])
        tag_low = tag.lower()
        if tag_low in installed_low_bases or tag_low.split(":", 1)[0] in installed_low_bases:
            continue
        sz_gb = float(entry["size_gb"])  # type: ignore[arg-type]
        min_vram = float(entry["min_vram_gb"])  # type: ignore[arg-type]
        min_ram = float(entry["min_ram_gb"])  # type: ignore[arg-type]
        tasks = tuple(entry["tasks"])  # type: ignore[arg-type]
        fits, fit_lbl, fit_pts = _hardware_fit_for_size(sz_gb, min_vram, min_ram, assessment)
        if not fits:
            continue
        task_pts = 45 if (tasks and tasks[0] == task_key) else (30 if task_key in tasks else 8)
        size_pref = -int(sz_gb * 3) if task_key == "fast_light" else int(min(15.0, sz_gb * 1.5))
        total_score = task_pts + fit_pts + size_pref
        suggestions.append(
            (
                total_score,
                TaskModelSuggestion(
                    tag=tag,
                    display_name=str(entry["name"]),
                    source=str(entry["source"]),
                    size_gb=sz_gb,
                    fit_label=fit_lbl,
                    reason=str(entry["why"]),
                    already_installed=False,
                ),
            )
        )

    suggestions.sort(key=lambda pair: pair[0], reverse=True)
    top_suggestions = tuple(item for _sc, item in suggestions[:8])

    return TaskRecommendationReport(
        task_key=task_key,
        task_label=task_label,
        hardware_summary=assessment.summary,
        best_local_model=best_local_name,
        best_local_reason=best_local_why,
        suggestions=top_suggestions,
    )


_PARAM_B_RE = re.compile(r"(?:^|[-_/\.])([0-9]+(?:\.[0-9]+)?)\s*[bB](?:$|[-_/\.])")


def _estimate_gguf_q4_gb(repo_id: str, tags: Iterable[str] = ()) -> Optional[float]:
    blob = " ".join([repo_id, *tags])
    m = _PARAM_B_RE.search(blob)
    if not m:
        return None
    try:
        params_b = float(m.group(1))
    except ValueError:
        return None
    if params_b <= 0 or params_b > 500:
        return None
    return round(params_b * 0.66 + 0.35, 1)


def search_huggingface_gguf(
    query: str,
    hw: Optional[HardwareAssessment] = None,
    limit: int = 12,
    urlopen_fn: Optional[Callable] = None,
) -> tuple[HuggingFaceModelEntry, ...]:
    """Search public GGUF models on Hugging Face Hub and evaluate hardware fit for local Ollama."""
    opener = urlopen_fn if urlopen_fn is not None else urllib.request.urlopen
    cleaned = (query or "").strip()
    q_param = f"search={quote_plus(cleaned)}&" if cleaned else ""
    lim = max(1, min(25, int(limit)))
    url = f"https://huggingface.co/api/models?{q_param}filter=gguf&sort=downloads&limit={lim}"
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "DEV-UTILITIES/1.1"},
        method="GET",
    )
    with opener(req, timeout=7.0) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    parsed = json.loads(raw)
    if not isinstance(parsed, list):
        return ()

    assessment = hw if hw is not None else assess_hardware()
    entries: list[HuggingFaceModelEntry] = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        repo_id = str(item.get("id") or item.get("modelId") or "").strip()
        if not repo_id or "/" not in repo_id:
            continue
        ollama_tag = f"hf.co/{repo_id}"
        if not validate_model_name(ollama_tag):
            continue
        tags = [str(t) for t in (item.get("tags") or ()) if isinstance(t, str)]
        est_gb = _estimate_gguf_q4_gb(repo_id, tags)
        if est_gb is not None:
            _fits, fit_lbl, _pts = _hardware_fit_for_size(est_gb, est_gb * 1.2, max(4.0, est_gb * 1.9), assessment)
        else:
            fit_lbl = "Check quantization size"
        entries.append(
            HuggingFaceModelEntry(
                repo_id=repo_id,
                ollama_tag=ollama_tag,
                downloads=int(item.get("downloads") or 0),
                likes=int(item.get("likes") or 0),
                estimated_gb=est_gb,
                fit_label=fit_lbl,
                web_url=f"https://huggingface.co/{repo_id}",
            )
        )
    return tuple(entries)


def scan_downloads_for_gguf(downloads_dir: Optional[Path] = None) -> tuple[Path, ...]:
    """Scan ~/Downloads for completed .gguf LLM files so DEV UTILITIES can catch and install them."""
    folder = Path(downloads_dir) if downloads_dir is not None else (Path.home() / "Downloads")
    if not folder.is_dir():
        return ()
    found: list[tuple[float, Path]] = []
    try:
        for entry in folder.iterdir():
            if not entry.is_file() or entry.is_symlink():
                continue
            name_low = entry.name.lower()
            if not name_low.endswith(".gguf"):
                continue
            if (folder / (entry.name + ".part")).exists() or (folder / (entry.name + ".crdownload")).exists():
                continue
            st = entry.stat()
            if st.st_size >= 16 * 1024 * 1024:
                found.append((st.st_mtime, entry))
    except OSError:
        return ()
    found.sort(key=lambda pair: pair[0], reverse=True)
    return tuple(p for _mt, p in found[:10])


__all__ = [
    "ENGINE_STATE_NOT_INSTALLED",
    "ENGINE_STATE_STOPPED",
    "ENGINE_STATE_READY",
    "ENGINE_STATE_ERROR",
    "InstalledModel",
    "RecommendedModel",
    "HardwareAssessment",
    "EngineStatus",
    "CompatibilityCheck",
    "OperationResult",
    "DownloadProgress",
    "DiagnosticReport",
    "DEFAULT_AI_PREFS_PATH",
    "DEFAULT_LOCAL_OLLAMA_URL",
    "AiPreferences",
    "AiPreferencesStore",
    "validate_local_api_url",
    "is_local_api_url",
    "_advisory_gpu_lock",
    "OllamaClient",
    "OllamaConnectionError",
    "OllamaApiError",
    "validate_model_name",
    "RECOMMENDED_MODEL_CATALOG",
    "assess_hardware",
    "OFFICIAL_DOWNLOAD_URLS",
    "PREFERRED_LOCAL_MODEL_ORDER",
    "AiEngineManager",
    "SYSTEM_PROMPT",
    "build_telemetry_context",
    "LocalAiAssistant",
    "TaskModelSuggestion",
    "TaskRecommendationReport",
    "HuggingFaceModelEntry",
    "TASK_PRESETS",
    "classify_task_intent",
    "recommend_models_for_task",
    "search_huggingface_gguf",
    "scan_downloads_for_gguf",
]
