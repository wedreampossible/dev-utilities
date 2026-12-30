# DEV UTILITIES (v1.2.0)

Universal Linux Hardware Telemetry, Deep Failure-Risk Diagnostics, App/Service Freeze Profiles (`Studio` · `Gamer` · `Developer`), Always-On-Top Translucent HUD & 100% Local Ollama / Hugging Face AI — built natively in the flicker-free **DEV APPS** Dark & Light theme.

## Highlights

1. **Universal Internal & External Multi-GPU Engine** — Automatically detects and monitors **NVIDIA** (RTX / GTX / Workstation via CUDA/NVML), **AMD Radeon** (`amdgpu` / `radeon` DRM & hwmon sysfs), **Intel Arc & Integrated** (`i915` & `xe` RC6 residency counters), and hot-plug **External eGPUs** (`Thunderbolt`, `USB4`, `OCuLink`).
2. **Sortable Process Tree, Right-Click Context Menu & Fitted Viewport** — Click any category header (`PID`, `Process`, `User`, `State`, `CPU %`, `RAM %`, `RSS`, `Read/s`, `Write/s`, `Sockets`) to sort **Highest-to-Lowest** (`▼`) and click again for **Lowest-to-Highest** (`▲`). Right-click any process to terminate (`SIGTERM` / `SIGKILL`), freeze/resume (`SIGSTOP` / `SIGCONT`), or add it directly to a Freeze Profile.
3. **Studio · Gamer · Developer & Custom App/Service Freeze Profiles** — Switch profiles in 1 click to freeze selected background apps, running processes, and `systemd --user` services (`0%` CPU while retaining memory) and automatically thaw everything on profile switch, restore, or app exit — protected by a strict OS/compositor/audio/SSH safety denylist.
4. **Full-System & Utility Failure-Risk / Improvement Analyzer** — Deep diagnostic engine in **Alerts & Diagnostics** scoring `0–100` across `systemd` system/user failed services, zombie & stuck disk-sleep processes, stalled or dust-strained cooling fans, CPU/GPU/NVMe thermal paste & headroom, SMART SSD/NVMe flash wear & media integrity errors, battery cell degradation, and `DEV UTILITIES` runtime health.
5. **Draggable Translucent HUD & Adaptive Eco Polling** (`HUD` / `HUD Only` / `Ctrl+H` / `--overlay`) — Frameless per-pixel `rgba` glass HUD (`35%–100%` real-time opacity) draggable from anywhere on the panel, remembering its exact `(x, y)` screen location across restarts. Automatically drops to **`3.5s Eco`** polling in HUD-Only mode and accelerates to **`1.0s Live`** when the main window or Full-Screen HUD (`⛶`) is open.
6. **Local Ollama AI + Smart Task Recommender & Hugging Face GGUF Hub** — Strictly loopback-guarded (`http://127.0.0.1:11434`) telemetry assistant, **Task-Driven System Scan Recommender** (recommends an already-installed local model first), in-app **Hugging Face GGUF** search & 1-click `hf.co/<owner>/<repo>` pull, plus automatic `~/Downloads/*.gguf` file detection & 1-click import!

## Installation Options

### Option 1 — Universal Linux `x86_64` AppImage (All Distros, Zero Dependencies)
Bundles portable `glibc 2.28` Python 3.12 + PyQt6 + `psutil`. Runs on Ubuntu 20.04–26.04+, Debian 11+, Linux Mint, Pop!_OS, Fedora, Arch, Nobara, and Bazzite:

```bash
chmod +x DEV-UTILITIES-1.2.0-x86_64.AppImage
./DEV-UTILITIES-1.2.0-x86_64.AppImage
```

### Option 2 — Debian / Ubuntu `.deb` Package (Double-Click GUI or Terminal APT)
- **Double-Click Install**: Download `dev-utilities_1.2.0_amd64.deb`, double-click it in your file manager to open App Center / Discover / GDebi, click **Install**, and launch **DEV UTILITIES** from your Applications menu.
- **Terminal Copy & Paste Install**:

```bash
sudo apt install -y ./dev-utilities_1.2.0_amd64.deb
dev-utilities
```

*(Automatically configures read-only Intel RAPL CPU package wattage permissions and desktop menu integration.)*

## CLI Commands

```bash
dev-utilities                         # Launch full 10-tab desktop GUI
dev-utilities --overlay               # Launch standalone translucent HUD overlay
dev-utilities --diagnostics --text    # Run 8-subsystem + deep failure/improvement diagnostic report
dev-utilities --telemetry --pretty    # Emit complete JSON hardware & GPU telemetry snapshot
dev-utilities --processes             # Emit top processes JSON
dev-utilities --alerts                # Emit active & historical threshold alerts JSON
dev-utilities --ai-status             # Inspect local Ollama engine & GPU VRAM tier advisor
dev-utilities --ask "Why are fans high?"  # Ask local LLM grounded in live telemetry
```

*(When using the AppImage, replace `dev-utilities` with `./DEV-UTILITIES-1.2.0-x86_64.AppImage`.)*

## License

MIT License. 100% local execution — zero cloud telemetry or external data collection.
