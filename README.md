# DEV UTILITIES (v1.1.0)

Universal Linux Hardware Telemetry, Diagnostics, Always-On-Top Translucent HUD & 100% Local Ollama / Hugging Face AI — built natively in the flicker-free **DEV APPS** Dark & Light theme.

## Highlights

1. **Universal Internal & External Multi-GPU Engine** — Automatically detects and monitors **NVIDIA** (RTX / GTX / Workstation via CUDA/NVML), **AMD Radeon** (`amdgpu` / `radeon` DRM & hwmon sysfs), **Intel Arc & Integrated** (`i915` & `xe` RC6 residency counters), and hot-plug **External eGPUs** (`Thunderbolt`, `USB4`, `OCuLink`).
2. **Overview & Power Modes** — Flicker-free in-place `QPainter` sparklines for CPU, GPU, and RAM, thermal slowdown flags, Linux `Eco` / `Balanced` / `Performance` switching, and optional watchdog-guarded **Turbo** user-app pause sessions that restore automatically on window close or expiry.
3. **System & Per-Core CPU** — Host/OS/kernel summary, RAM page-cache/swap breakdown, Intel/AMD RAPL package wattage, package/core thermal throttle counters, and live per-core utilization & GHz bars.
4. **GPU & Cooling** — Multi-GPU load/VRAM bars, SM/memory/video clocks, encoder/decoder utilization, active GPU client PIDs, categorized thermal sensors (`CPU`, `GPU`, `Storage`, `Motherboard`, `Network`, `Power`), fan RPMs, and battery Wh health.
5. **Storage & SMART Health** — Live disk read/write throughput graph, physical NVMe/SATA drive enumeration, SMART `PASSED`/`FAILED` status, SSD wear %, available spare %, power-on hours, and mounted volumes.
6. **Network & Gateway Latency** — Real-time download/upload rates, active NIC link speeds & IPv4/IPv6 addresses, default gateway ICMP RTT latency, per-process socket counts, and searchable TCP/UDP connection table.
7. **Processes** — Flicker-free parent/child process tree or flat table, search & anomaly filters (`High Load`, `Unresponsive`, `With Network`), per-PID rolling CPU/RAM sparklines, and confirmation-guarded `SIGTERM` / `SIGKILL`.
8. **Alerts & 8-Point Diagnostics** — Grounded 8-subsystem health audit with plain-text `.txt` export, plus configurable `WARN`/`CRIT` thresholds, cooldowns, alert history, and desktop notifications.
9. **Draggable Translucent HUD & Adaptive Eco Polling** (`HUD` / `HUD Only` / `Ctrl+H` / `--overlay`) — Frameless per-pixel `rgba` glass HUD (`35%–100%` real-time opacity) draggable from anywhere on the panel, remembering its exact `(x, y)` screen location across restarts. Automatically drops to lightweight **`3.5s Eco`** polling in HUD-Only mode and speeds up to **`1.0s Live`** when the main window or Full-Screen HUD (`⛶`) is open, with manual interval presets (`Auto`, `1.0s`, `2.0s`, `4.0s`, `8.0s`).
10. **Local Ollama AI + Smart Task Recommender & Hugging Face GGUF Hub** — Strictly loopback-guarded (`http://127.0.0.1:11434`) telemetry troubleshooting assistant, 1-click official Ollama installer, **Task-Driven System Scan Recommender** (recommends an already-installed local model first, then ranks downloadable Ollama & Hugging Face models fitted to your CPU/RAM/VRAM), in-app **Hugging Face GGUF** search & 1-click `hf.co/<owner>/<repo>` pull, plus automatic `~/Downloads/*.gguf` file detection & 1-click import!

## Installation Options

### Option 1 — Universal Linux `x86_64` AppImage (All Distros, Zero Dependencies)
Bundles portable `glibc 2.28` Python 3.12 + PyQt6 + `psutil`. Runs on Ubuntu 20.04–26.04+, Debian 11+, Linux Mint, Pop!_OS, Fedora, Arch, Nobara, and Bazzite:

```bash
chmod +x DEV-UTILITIES-1.1.0-x86_64.AppImage
./DEV-UTILITIES-1.1.0-x86_64.AppImage
```

### Option 2 — Debian / Ubuntu `.deb` Package (Double-Click GUI or Terminal APT)
- **Double-Click Install**: Download `dev-utilities_1.1.0_amd64.deb`, double-click it in your file manager to open App Center / Discover / GDebi, click **Install**, and launch **DEV UTILITIES** from your Applications menu.
- **Terminal Copy & Paste Install**:

```bash
sudo apt install -y ./dev-utilities_1.1.0_amd64.deb
dev-utilities
```

*(Automatically configures read-only Intel RAPL CPU package wattage permissions and desktop menu integration.)*

## CLI Commands

```bash
dev-utilities                         # Launch full 10-tab desktop GUI
dev-utilities --overlay               # Launch standalone translucent HUD overlay
dev-utilities --diagnostics --text    # Run 8-subsystem hardware & SMART diagnostic report
dev-utilities --telemetry --pretty    # Emit complete JSON hardware & GPU telemetry snapshot
dev-utilities --processes             # Emit top processes JSON
dev-utilities --alerts                # Emit active & historical threshold alerts JSON
dev-utilities --ai-status             # Inspect local Ollama engine & GPU VRAM tier advisor
dev-utilities --ask "Why are fans high?"  # Ask local LLM grounded in live telemetry
```

*(When using the AppImage, replace `dev-utilities` with `./DEV-UTILITIES-1.1.0-x86_64.AppImage`.)*

## License

MIT License. 100% local execution — zero cloud telemetry or external data collection.
