'use strict';

/*
 * DEV UTILITIES v1.2.0 — Complete Interactive Web Simulator & 8-Step Guided Walkthrough
 * 100% synthetic/pretend telemetry and pretend local Ollama / Hugging Face GGUF models.
 */
(function () {
  const RIGS = {
    rtx3070: {
      host: 'SIM-WORKSTATION · AC',
      os: 'Ubuntu 24.04.2 LTS · Kernel 6.11-generic',
      cpuModel: 'AMD Ryzen 7 7800X3D (8C / 16T)',
      cores: 8,
      ramTotalGb: 32.0,
      baseRamGb: 11.4,
      baseCpu: 24,
      baseCpuTemp: 56,
      baseCpuWatts: 48,
      gpuName: 'NVIDIA GeForce RTX 3070 [Discrete GPU]',
      gpuVendor: 'CUDA / NVML · Driver 570.86',
      secondaryGpu: 'AMD Radeon Graphics (Integrated GPU)',
      vramTotalGb: 8.0,
      baseGpu: 31,
      baseGpuTemp: 58,
      baseGpuWatts: 94,
      gpuPowerCap: 220,
      fans: [
        { group: 'nct6798', label: 'CPU Cooler Fan', rpm: 1420 },
        { group: 'nct6798', label: 'Front Intake 1', rpm: 1180 },
        { group: 'nvidia', label: 'RTX 3070 Dual Fan', rpm: 1650 }
      ],
      faultMode: false
    },
    egpu: {
      host: 'SIM-CREATOR-BOOK · AC',
      os: 'Fedora Workstation 41 · Kernel 6.12',
      cpuModel: 'Intel Core Ultra 7 155H (16T)',
      cores: 8,
      ramTotalGb: 64.0,
      baseRamGb: 18.6,
      baseCpu: 19,
      baseCpuTemp: 52,
      baseCpuWatts: 28,
      gpuName: 'AMD Radeon RX 7800 XT [External eGPU · USB4/TB4]',
      gpuVendor: 'amdgpu DRM / ROCm · Mesa 25.0',
      secondaryGpu: 'Intel Arc Graphics [i915/xe] (Integrated GPU)',
      vramTotalGb: 16.0,
      baseGpu: 42,
      baseGpuTemp: 54,
      baseGpuWatts: 132,
      gpuPowerCap: 263,
      fans: [
        { group: 'thinkpad', label: 'Laptop Blower A', rpm: 2300 },
        { group: 'thinkpad', label: 'Laptop Blower B', rpm: 2280 },
        { group: 'amdgpu', label: 'eGPU Enclosure Fan', rpm: 1510 }
      ],
      faultMode: false
    },
    faultdemo: {
      host: 'SIM-DIAG-RIG · AC',
      os: 'Debian 12 Bookworm · Kernel 6.10',
      cpuModel: 'Intel Core i7-13700K (16C / 24T)',
      cores: 8,
      ramTotalGb: 32.0,
      baseRamGb: 26.8,
      baseCpu: 14,
      baseCpuTemp: 84,
      baseCpuWatts: 62,
      gpuName: 'NVIDIA GeForce RTX 3060 [Discrete GPU]',
      gpuVendor: 'CUDA / NVML · Driver 565.77',
      secondaryGpu: 'Intel UHD Graphics 770 (Integrated GPU)',
      vramTotalGb: 12.0,
      baseGpu: 22,
      baseGpuTemp: 76,
      baseGpuWatts: 88,
      gpuPowerCap: 170,
      fans: [
        { group: 'asus_ec', label: 'CPU Heatsink Fan', rpm: 0 },
        { group: 'asus_ec', label: 'Rear Exhaust Fan', rpm: 4950 }
      ],
      faultMode: true
    }
  };

  const TOUR_STEPS = [
    {
      tab: 'overview',
      title: '1. Live Flicker-Free Overview & Power Modes',
      hint: 'Watch real-time CPU, GPU, and RAM sparklines update in-place. Click Eco, Balanced, Performance, or Turbo — or switch the Simulated Rig dropdown at top right!'
    },
    {
      tab: 'overview',
      openHud: true,
      title: '2. Draggable Position-Memory Glass HUD & Eco Polling',
      hint: 'Drag the floating translucent HUD anywhere! Adjust the Opacity slider (35%–100%), toggle Compact/Expanded/Full-Screen (⛶), or click "HUD Only" to see polling drop automatically to 3.5s Eco.'
    },
    {
      tab: 'gpu',
      title: '3. Universal Multi-Vendor Internal & External GPUs',
      hint: 'Monitors NVIDIA (CUDA/NVML), AMD Radeon (amdgpu sysfs), Intel Arc/Iris (i915/xe), and hot-plug Thunderbolt/USB4/OCuLink External eGPUs + categorized cooling fans.'
    },
    {
      tab: 'storage',
      title: '4. NVMe / SATA SMART Health & Network Latency',
      hint: 'Inspect physical SSD/NVMe SMART PASSED status, flash wear %, spare %, live read/write throughput, plus Network gateway RTT latency (tab 5).'
    },
    {
      tab: 'processes',
      title: '5. Clickable Sortable Processes & Right-Click Menu',
      hint: 'Click ANY column header (CPU %, RAM %, RSS, Read/s, Write/s, Sockets) to sort Highest→Lowest and click again for Lowest→Highest! Right-click any process row to Terminate, Freeze, or Add to a Profile.'
    },
    {
      tab: 'profiles',
      title: '6. Studio · Gamer · Developer App & Service Freeze Profiles',
      hint: 'Switch between Studio, Gamer, and Developer profiles, add/remove apps or systemd --user services, and click "Activate & Freeze Profile" to drop background apps to 0% CPU.'
    },
    {
      tab: 'diagnostics',
      title: '7. Full-System & Utility Failure-Risk / Improvement Analyzer',
      hint: 'Audits failed services, zombie processes, stalled 0-RPM fans, high idle thermals, and SSD SMART wear. Click "Simulate Hardware/Fan Faults" inside Diagnostics to see it catch failure risks live!'
    },
    {
      tab: 'ai',
      title: '8. Smart Hardware-Scan LLM Recommender & Hugging Face GGUF Hub',
      hint: 'Describe your task to scan pretend GPU VRAM — recommends installed local models FIRST (0 GB download), pulls pretend Hugging Face GGUF models in 1 click, and answers telemetry questions!'
    }
  ];

  const INITIAL_PROCESSES = [
    { pid: 4120, name: 'blender', user: 'studio', status: 'running', cpu: 38.4, ramPct: 14.2, rssMb: 4540, readKbs: 1840, writeKbs: 620, sockets: 2, cmd: '/usr/bin/blender --threads 16 scene_v4.blend', protected: false },
    { pid: 2910, name: 'steam', user: 'studio', status: 'sleeping', cpu: 9.6, ramPct: 4.8, rssMb: 1536, readKbs: 210, writeKbs: 85, sockets: 14, cmd: '/usr/games/steam -silent', protected: false },
    { pid: 3188, name: 'discord', user: 'studio', status: 'sleeping', cpu: 6.2, ramPct: 3.5, rssMb: 1120, readKbs: 45, writeKbs: 30, sockets: 9, cmd: '/opt/discord/Discord --enable-features=WaylandWindowDecorations', protected: false },
    { pid: 5540, name: 'code', user: 'studio', status: 'sleeping', cpu: 7.8, ramPct: 5.4, rssMb: 1728, readKbs: 320, writeKbs: 140, sockets: 6, cmd: '/usr/share/code/code --unity-launch ~/workspace', protected: false },
    { pid: 6102, name: 'chromium', user: 'studio', status: 'running', cpu: 12.5, ramPct: 8.1, rssMb: 2592, readKbs: 540, writeKbs: 410, sockets: 28, cmd: '/usr/lib/chromium/chromium --ozone-platform-hint=auto', protected: false },
    { pid: 4890, name: 'vlc', user: 'studio', status: 'sleeping', cpu: 3.1, ramPct: 1.4, rssMb: 448, readKbs: 1250, writeKbs: 0, sockets: 0, cmd: '/usr/bin/vlc ~/Videos/demo_reel.mkv', protected: false },
    { pid: 1842, name: 'ollama', user: 'studio', status: 'sleeping', cpu: 1.2, ramPct: 2.6, rssMb: 832, readKbs: 0, writeKbs: 0, sockets: 3, cmd: '/usr/local/bin/ollama serve (127.0.0.1:11434)', protected: true },
    { pid: 1204, name: 'kwin_wayland', user: 'studio', status: 'running', cpu: 2.4, ramPct: 1.5, rssMb: 480, readKbs: 0, writeKbs: 0, sockets: 1, cmd: '/usr/bin/kwin_wayland --wayland-fd 7', protected: true },
    { pid: 1140, name: 'pipewire', user: 'studio', status: 'sleeping', cpu: 0.6, ramPct: 0.3, rssMb: 96, readKbs: 0, writeKbs: 0, sockets: 0, cmd: '/usr/bin/pipewire', protected: true },
    { pid: 9841, name: 'legacy-helper', user: 'studio', status: 'zombie', cpu: 0.0, ramPct: 0.0, rssMb: 0, readKbs: 0, writeKbs: 0, sockets: 0, cmd: '[legacy-helper] <defunct>', protected: false }
  ];

  const PRETEND_HF_CATALOG = [
    { repo: 'unsloth/gemma-3-4b-it-GGUF', tag: 'hf.co/unsloth/gemma-3-4b-it-GGUF', gb: 3.1, minVram: 4.0, downloads: '618,420', why: 'Fast hardware & thermal troubleshooting vision/text GGUF' },
    { repo: 'Qwen/Qwen2.5-Coder-7B-Instruct-GGUF', tag: 'hf.co/Qwen/Qwen2.5-Coder-7B-Instruct-GGUF', gb: 4.7, minVram: 6.0, downloads: '1,142,900', why: 'Top Linux bash, systemd & Python debugging GGUF' },
    { repo: 'bartowski/DeepSeek-R1-Distill-Qwen-7B-GGUF', tag: 'hf.co/bartowski/DeepSeek-R1-Distill-Qwen-7B-GGUF', gb: 4.9, minVram: 6.0, downloads: '894,110', why: 'Step-by-step root-cause reasoning for kernel & SMART logs' },
    { repo: 'bartowski/Qwen2.5-14B-Instruct-GGUF', tag: 'hf.co/bartowski/Qwen2.5-14B-Instruct-GGUF', gb: 9.0, minVram: 12.0, downloads: '412,300', why: 'High-capacity 14B assistant for 12–16+ GB VRAM GPUs & eGPUs' }
  ];

  const state = {
    open: false,
    rigKey: 'rtx3070',
    tab: 'overview',
    tourIdx: 0,
    powerMode: 'performance',
    refreshMode: 'auto',
    hudOpen: false,
    hudOnly: false,
    hudCompact: false,
    hudFullscreen: false,
    hudOpacity: 92,
    hudX: null,
    hudY: 58,
    sortCol: 'cpu',
    sortDesc: true,
    procSearch: '',
    procFilter: 'all',
    selectedPid: 4120,
    processes: JSON.parse(JSON.stringify(INITIAL_PROCESSES)),
    profiles: {
      Studio: {
        desc: 'Audio, Video & 3D Production — freezes game launchers, chat distractions & file indexers.',
        power: 'performance',
        targets: [
          { kind: 'process', id: 'steam', label: 'Steam Client' },
          { kind: 'process', id: 'discord', label: 'Discord' },
          { kind: 'service', id: 'tracker-miner-fs-3.service', label: 'GNOME File Indexer' }
        ]
      },
      Gamer: {
        desc: 'Low-Latency Gaming — freezes heavy browsers, IDEs & background indexers for smooth frame pacing.',
        power: 'performance',
        targets: [
          { kind: 'process', id: 'code', label: 'VS Code' },
          { kind: 'process', id: 'blender', label: 'Blender 3D' },
          { kind: 'process', id: 'chromium', label: 'Chromium Browser' },
          { kind: 'service', id: 'tracker-miner-fs-3.service', label: 'GNOME File Indexer' }
        ]
      },
      Developer: {
        desc: 'Code, Containers & Local LLM — freezes game clients, media players & chat apps during builds.',
        power: 'performance',
        targets: [
          { kind: 'process', id: 'steam', label: 'Steam Client' },
          { kind: 'process', id: 'vlc', label: 'VLC Media Player' },
          { kind: 'process', id: 'discord', label: 'Discord' }
        ]
      }
    },
    selectedProfile: 'Studio',
    activeFreezeProfile: null,
    frozenServices: [],
    faultInjected: false,
    diagFilter: 'all',
    installedModels: [
      { name: 'qwen2.5-coder:7b', gb: 4.7, params: '7.6B', quant: 'Q4_K_M' },
      { name: 'llama3.2:3b', gb: 2.0, params: '3.2B', quant: 'Q4_K_M' }
    ],
    activeModel: 'qwen2.5-coder:7b',
    taskQuery: 'Diagnose hardware temperatures, fan RPMs, and failed services',
    hfQuery: '',
    caughtGguf: null,
    pullProgress: 0,
    pullLabel: '',
    aiLog: '[Simulated Local Ollama · 127.0.0.1:11434]\nReady! Click a quick telemetry prompt, scan hardware for LLM recommendations, or pull a pretend Hugging Face GGUF model.',
    histCpu: [22, 25, 24, 28, 26, 23, 27, 25, 24, 26, 29, 25, 24, 23, 26, 24, 25, 27, 24, 25],
    histGpu: [28, 30, 34, 31, 29, 33, 35, 32, 30, 31, 36, 34, 31, 29, 32, 33, 30, 31, 34, 32],
    histRam: [36, 36, 36, 37, 36, 36, 36, 37, 37, 36, 36, 36, 37, 36, 36, 36, 37, 36, 36, 36],
    histDiskR: [1.2, 2.4, 3.1, 1.8, 0.9, 4.2, 3.6, 2.1, 1.5, 2.8, 3.4, 2.0, 1.7, 2.9, 3.2],
    histNetD: [0.8, 1.4, 2.2, 1.9, 1.1, 0.7, 2.6, 3.1, 1.8, 1.2, 1.5, 2.0, 1.6, 1.3, 1.9],
    statusMsg: 'Interactive Simulation Ready — Click any tab, column header, power mode, or right-click a process row.'
  };

  const TABS = [
    { id: 'overview', label: 'Overview' },
    { id: 'pause', label: 'Pause list' },
    { id: 'profiles', label: 'Profiles' },
    { id: 'cpu', label: 'System & CPU' },
    { id: 'gpu', label: 'GPU & Cooling' },
    { id: 'storage', label: 'Storage' },
    { id: 'network', label: 'Network' },
    { id: 'processes', label: 'Processes' },
    { id: 'diagnostics', label: 'Alerts & Diag' },
    { id: 'ai', label: 'Local AI' }
  ];

  let modalEl = null;
  let ctxMenuEl = null;
  let tickTimer = null;

  function rig() {
    return RIGS[state.rigKey] || RIGS.rtx3070;
  }

  function effectiveIntervalLabel() {
    if (state.refreshMode !== 'auto') return state.refreshMode + 's Manual';
    if (state.hudOnly && !state.hudFullscreen) return '3.5s Eco';
    return '1.0s Live';
  }

  function currentMetrics() {
    const r = rig();
    const frozenSavingsCpu = state.processes
      .filter(function (p) { return p.status === 'stopped'; })
      .reduce(function (acc, p) { return acc + (p._origCpu || 6); }, 0);
    const modeMult = state.powerMode === 'power-saver' ? 0.78 : (state.powerMode === 'performance' || state.powerMode === 'turbo' ? 1.08 : 0.94);
    const lastCpu = state.histCpu[state.histCpu.length - 1] || r.baseCpu;
    const lastGpu = state.histGpu[state.histGpu.length - 1] || r.baseGpu;
    const lastRam = state.histRam[state.histRam.length - 1] || Math.round((r.baseRamGb / r.ramTotalGb) * 100);
    const fault = r.faultMode || state.faultInjected;
    const cpuTemp = fault ? 86 : Math.round(r.baseCpuTemp * modeMult + (lastCpu - r.baseCpu) * 0.25);
    const gpuTemp = fault ? 79 : Math.round(r.baseGpuTemp + (lastGpu - r.baseGpu) * 0.22);
    const cpuWatts = (r.baseCpuWatts * modeMult + Math.max(0, lastCpu - frozenSavingsCpu) * 0.35).toFixed(1);
    const gpuWatts = Math.min(r.gpuPowerCap, Math.round(r.baseGpuWatts + lastGpu * 0.9));
    const ramUsedGb = ((lastRam / 100) * r.ramTotalGb).toFixed(1);
    const vramUsedGb = Math.min(r.vramTotalGb, (1.4 + (lastGpu / 100) * (r.vramTotalGb * 0.48)).toFixed(1));
    return {
      cpuPct: lastCpu,
      gpuPct: lastGpu,
      ramPct: lastRam,
      cpuTemp: cpuTemp,
      gpuTemp: gpuTemp,
      cpuWatts: cpuWatts,
      gpuWatts: gpuWatts,
      ramUsedGb: ramUsedGb,
      vramUsedGb: vramUsedGb,
      cpuMhz: Math.round((state.powerMode === 'power-saver' ? 2850 : 4650) + (lastCpu * 6)),
      fault: fault
    };
  }

  function stepTelemetry() {
    if (!state.open) return;
    const r = rig();
    const activeProcs = state.processes.filter(function (p) { return p.status !== 'stopped' && p.status !== 'zombie'; });
    activeProcs.forEach(function (p) {
      if (p.cpu > 0.4) {
        const jitter = (Math.random() - 0.48) * 2.2;
        p.cpu = Math.max(0.2, Math.min(92, +(p.cpu + jitter).toFixed(1)));
      }
    });
    const procCpuSum = activeProcs.reduce(function (s, p) { return s + p.cpu; }, 0);
    const nextCpu = Math.max(3, Math.min(98, Math.round(procCpuSum * 0.36 + (Math.random() - 0.5) * 4)));
    const nextGpu = Math.max(2, Math.min(96, Math.round(r.baseGpu + (Math.random() - 0.48) * 9)));
    const ramPct = Math.max(12, Math.min(94, Math.round((r.baseRamGb / r.ramTotalGb) * 100)));

    state.histCpu.push(nextCpu);
    if (state.histCpu.length > 28) state.histCpu.shift();
    state.histGpu.push(nextGpu);
    if (state.histGpu.length > 28) state.histGpu.shift();
    state.histRam.push(ramPct);
    if (state.histRam.length > 28) state.histRam.shift();
    state.histDiskR.push(+(0.6 + Math.random() * 4.5).toFixed(1));
    if (state.histDiskR.length > 20) state.histDiskR.shift();
    state.histNetD.push(+(0.4 + Math.random() * 3.4).toFixed(1));
    if (state.histNetD.length > 20) state.histNetD.shift();

    updateLiveBindings();
  }

  function drawSparkline(canvas, series, colorHex, maxVal) {
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth || 260;
    const h = canvas.clientHeight || 76;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    ctx.save();
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, w, h);

    // Subtle grid lines
    ctx.strokeStyle = 'rgba(150, 175, 205, 0.14)';
    ctx.lineWidth = 1;
    [0.25, 0.5, 0.75].forEach(function (frac) {
      ctx.beginPath();
      ctx.moveTo(0, h * frac);
      ctx.lineTo(w, h * frac);
      ctx.stroke();
    });

    if (!series || !series.length) {
      ctx.restore();
      return;
    }
    const ceil = maxVal || Math.max(10, Math.max.apply(null, series) * 1.2);
    const pad = 6;
    const plotW = Math.max(10, w - pad * 2);
    const plotH = Math.max(10, h - pad * 2);

    const pts = series.map(function (v, idx) {
      const x = pad + plotW * (series.length > 1 ? idx / (series.length - 1) : 1);
      const y = pad + plotH * (1 - Math.min(1, Math.max(0, v / ceil)));
      return [x, y];
    });

    const grad = ctx.createLinearGradient(0, pad, 0, h);
    grad.addColorStop(0, colorHex + '55');
    grad.addColorStop(1, colorHex + '05');

    ctx.beginPath();
    ctx.moveTo(pts[0][0], h - pad);
    pts.forEach(function (pt) { ctx.lineTo(pt[0], pt[1]); });
    ctx.lineTo(pts[pts.length - 1][0], h - pad);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();

    ctx.beginPath();
    pts.forEach(function (pt, i) {
      if (i === 0) ctx.moveTo(pt[0], pt[1]);
      else ctx.lineTo(pt[0], pt[1]);
    });
    ctx.strokeStyle = colorHex;
    ctx.lineWidth = 2.1;
    ctx.stroke();

    const last = pts[pts.length - 1];
    ctx.beginPath();
    ctx.arc(last[0], last[1], 3, 0, Math.PI * 2);
    ctx.fillStyle = colorHex;
    ctx.fill();
    ctx.restore();
  }

  function themeColor(varName, fallback) {
    const val = getComputedStyle(document.documentElement).getPropertyValue(varName).trim();
    return val || fallback;
  }

  function buildDeepFindings() {
    const r = rig();
    const m = currentMetrics();
    const findings = [];
    const zombies = state.processes.filter(function (p) { return p.status === 'zombie'; });

    if (m.fault) {
      findings.push({
        sev: 'FAIL_RISK',
        area: 'Cooling & Fans',
        comp: 'CPU Heatsink Fan',
        obs: 'Reports 0 RPM while CPU package temperature is ' + m.cpuTemp + ' °C (Rear Exhaust at 4,950 RPM).',
        fix: 'Inspect CPU fan header, PWM cable, or seized fan bearing immediately.'
      });
      findings.push({
        sev: 'FAIL_RISK',
        area: 'Services & Processes',
        comp: 'systemd System Services (2 failed)',
        obs: 'Failed units: backup-sync.service, thermald-override.service',
        fix: "Run 'journalctl -u backup-sync.service -n 40' and restart or disable broken unit."
      });
      findings.push({
        sev: 'FAIL_RISK',
        area: 'Thermals',
        comp: 'Elevated Idle CPU Temp & Throttling',
        obs: 'CPU at ' + m.cpuTemp + ' °C with ' + m.cpuPct + '% load — active package thermal throttling detected.',
        fix: 'Clean heatsink dust buildup, check cooler mounting pressure, and re-apply thermal paste.'
      });
      findings.push({
        sev: 'IMPROVE',
        area: 'Storage & SMART',
        comp: 'nvme0n1 Flash Wear & Capacity',
        obs: 'NVMe lifetime wear is 78% and root volume / is 86% full.',
        fix: 'Keep >=15–20% free SSD capacity so TRIM & wear-leveling prevent write amplification.'
      });
    } else {
      const fansRpm = r.fans.map(function (f) { return f.rpm; });
      findings.push({
        sev: 'HEALTHY',
        area: 'Cooling & Fans',
        comp: r.fans.length + ' Hardware Fan(s)',
        obs: 'Active cooling nominal (' + Math.min.apply(null, fansRpm) + '–' + Math.max.apply(null, fansRpm) + ' RPM).',
        fix: 'Fan curves and airflow response look healthy.'
      });
      findings.push({
        sev: 'HEALTHY',
        area: 'Thermals',
        comp: 'CPU & GPU Thermal Headroom',
        obs: 'CPU ' + m.cpuTemp + ' °C (' + m.cpuWatts + ' W) · GPU ' + m.gpuTemp + ' °C (' + m.gpuWatts + ' W) · 0 thermal slowdown.',
        fix: 'Thermal paste and cooler contact are operating within optimal margin.'
      });
      findings.push({
        sev: 'HEALTHY',
        area: 'Storage & SMART',
        comp: '2 NVMe Drives (SMART PASSED)',
        obs: '0 media integrity errors, 4% wear, 100% available spare, controller 41 °C.',
        fix: 'No storage maintenance required.'
      });
    }

    if (zombies.length) {
      findings.push({
        sev: 'IMPROVE',
        area: 'Services & Processes',
        comp: 'Zombie Process Table (' + zombies.length + ' defunct)',
        obs: "Exited process '" + zombies[0].name + "' (PID " + zombies[0].pid + ') waiting on parent to reap.',
        fix: 'Uses 0% CPU / 0 B RAM; clears automatically when parent process restarts.'
      });
    } else if (!m.fault) {
      findings.push({
        sev: 'HEALTHY',
        area: 'Services & Processes',
        comp: 'Systemd & Process Table',
        obs: '0 failed systemd services, 0 zombie entries, ' + state.processes.length + ' processes healthy.',
        fix: 'No service intervention needed.'
      });
    }

    findings.push({
      sev: 'HEALTHY',
      area: 'DEV UTILITIES',
      comp: 'Utility Engine & Freeze Profiles',
      obs: 'RAPL wattage, SMART, Multi-GPU, Freeze Profiles (' + (state.activeFreezeProfile || 'Ready') + ') & Local Ollama (' + state.activeModel + ') online.',
      fix: 'DEV UTILITIES is operating at 100% capability.'
    });

    const failCnt = findings.filter(function (f) { return f.sev === 'FAIL_RISK'; }).length;
    const impCnt = findings.filter(function (f) { return f.sev === 'IMPROVE'; }).length;
    const score = Math.max(18, 100 - failCnt * 24 - impCnt * 8);
    const verdict = failCnt > 0 ? 'FAILURE RISK DETECTED' : (impCnt > 0 ? 'IMPROVEMENT SUGGESTED' : 'OPTIMAL');
    return { score: score, verdict: verdict, findings: findings };
  }

  function sortedFilteredProcesses() {
    const q = state.procSearch.trim().toLowerCase();
    const list = state.processes.filter(function (p) {
      if (state.procFilter === 'high' && p.cpu < 10 && p.ramPct < 6) return false;
      if (state.procFilter === 'unresponsive' && p.status !== 'zombie' && p.status !== 'stopped') return false;
      if (state.procFilter === 'network' && p.sockets <= 0) return false;
      if (q && (p.pid + ' ' + p.name + ' ' + p.user + ' ' + p.status + ' ' + p.cmd).toLowerCase().indexOf(q) === -1) {
        return false;
      }
      return true;
    });
    const col = state.sortCol;
    const dir = state.sortDesc ? -1 : 1;
    list.sort(function (a, b) {
      const va = a[col];
      const vb = b[col];
      if (typeof va === 'string') {
        return va.localeCompare(vb) * dir;
      }
      return ((va || 0) - (vb || 0)) * dir;
    });
    return list;
  }

  function activateFreezeProfile(profName) {
    // Thaw previous first
    state.processes.forEach(function (p) {
      if (p.status === 'stopped') {
        p.status = 'sleeping';
        p.cpu = p._origCpu || 4.5;
      }
    });
    state.frozenServices = [];
    const prof = state.profiles[profName];
    if (!prof) return;
    let frozenProcs = 0;
    prof.targets.forEach(function (t) {
      if (t.kind === 'service') {
        state.frozenServices.push(t.id);
      } else {
        state.processes.forEach(function (p) {
          if (!p.protected && p.status !== 'zombie' && p.name.toLowerCase() === t.id.toLowerCase()) {
            p._origCpu = p.cpu || 5.0;
            p.cpu = 0.0;
            p.status = 'stopped';
            frozenProcs += 1;
          }
        });
      }
    });
    state.activeFreezeProfile = profName;
    if (prof.power && prof.power !== 'keep') {
      state.powerMode = prof.power;
    }
    state.statusMsg =
      "Activated Freeze Profile '" + profName + "' — froze " + frozenProcs +
      ' running app(s) and ' + state.frozenServices.length + ' user service(s) to 0% CPU. Auto-thaws on restore.';
    renderViewport();
  }

  function thawAllProfiles() {
    let count = 0;
    state.processes.forEach(function (p) {
      if (p.status === 'stopped') {
        p.status = 'sleeping';
        p.cpu = p._origCpu || 4.5;
        count += 1;
      }
    });
    const svcCount = state.frozenServices.length;
    const prev = state.activeFreezeProfile || 'Freeze session';
    state.activeFreezeProfile = null;
    state.frozenServices = [];
    state.statusMsg = 'Thawed ' + prev + ' — resumed ' + count + ' app(s) and ' + svcCount + ' user service(s).';
    renderViewport();
  }

  function closeContextMenu() {
    if (ctxMenuEl && ctxMenuEl.parentNode) {
      ctxMenuEl.parentNode.removeChild(ctxMenuEl);
    }
    ctxMenuEl = null;
  }

  function openProcessContextMenu(proc, clientX, clientY) {
    closeContextMenu();
    const menu = document.createElement('div');
    menu.className = 'sim-ctx-menu';

    const hdr = document.createElement('div');
    hdr.className = 'sim-ctx-hdr';
    hdr.textContent = proc.name + ' (PID ' + proc.pid + ' · ' + proc.cpu.toFixed(1) + '% CPU)';
    menu.appendChild(hdr);

    function addItem(label, cls, fn) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'sim-ctx-item' + (cls ? ' ' + cls : '');
      btn.textContent = label;
      btn.addEventListener('click', function (ev) {
        ev.stopPropagation();
        closeContextMenu();
        fn();
      });
      menu.appendChild(btn);
    }

    if (proc.status === 'zombie') {
      addItem('Explain Zombie / Defunct Entry', '', function () {
        state.statusMsg = "'" + proc.name + "' (PID " + proc.pid + ') already exited (0% CPU / 0 B RAM); waiting on parent PID to reap.';
        renderViewport();
      });
    } else if (proc.protected) {
      addItem('Protected Core Desktop / OS Service', '', function () {
        state.statusMsg = "Safety Guard: '" + proc.name + "' is protected desktop/audio/AI infrastructure and stays active.";
        renderViewport();
      });
    } else {
      addItem(proc.status === 'stopped' ? 'Resume Frozen Process (SIGCONT)' : 'Freeze Process Now (SIGSTOP)', '', function () {
        if (proc.status === 'stopped') {
          proc.status = 'sleeping';
          proc.cpu = proc._origCpu || 4.0;
          state.statusMsg = "Resumed '" + proc.name + "' (PID " + proc.pid + ') via SIGCONT.';
        } else {
          proc._origCpu = proc.cpu || 4.0;
          proc.cpu = 0.0;
          proc.status = 'stopped';
          state.statusMsg = "Frozen '" + proc.name + "' (PID " + proc.pid + ') to 0% CPU via SIGSTOP.';
        }
        renderViewport();
      });
      addItem('Terminate Process (SIGTERM)', 'danger', function () {
        state.processes = state.processes.filter(function (p) { return p.pid !== proc.pid; });
        state.statusMsg = "Terminated simulated process '" + proc.name + "' (PID " + proc.pid + ') cleanly (SIGTERM).';
        renderViewport();
      });
      addItem('Force Kill Process (SIGKILL)', 'danger', function () {
        state.processes = state.processes.filter(function (p) { return p.pid !== proc.pid; });
        state.statusMsg = "Force-killed simulated process '" + proc.name + "' (PID " + proc.pid + ') (SIGKILL).';
        renderViewport();
      });

      const sep = document.createElement('div');
      sep.className = 'sim-ctx-sep';
      menu.appendChild(sep);

      Object.keys(state.profiles).forEach(function (pName) {
        const prof = state.profiles[pName];
        const exists = prof.targets.some(function (t) { return t.kind === 'process' && t.id.toLowerCase() === proc.name.toLowerCase(); });
        addItem((exists ? '✓ Remove from ' : '+ Add to ') + pName + ' Profile', '', function () {
          if (exists) {
            prof.targets = prof.targets.filter(function (t) { return !(t.kind === 'process' && t.id.toLowerCase() === proc.name.toLowerCase()); });
            state.statusMsg = "Removed '" + proc.name + "' from '" + pName + "' Freeze Profile.";
          } else {
            prof.targets.push({ kind: 'process', id: proc.name, label: proc.name });
            state.statusMsg = "Added '" + proc.name + "' to '" + pName + "' Freeze Profile! Open Profiles tab to activate.";
          }
          renderViewport();
        });
      });

      addItem('+ Create New Profile with "' + proc.name + '"…', '', function () {
        const newName = window.prompt('Name your new Freeze Profile (e.g. Streaming, Render, Focus):', 'Streaming');
        if (newName && newName.trim()) {
          const clean = newName.trim().slice(0, 32);
          state.profiles[clean] = {
            desc: 'Custom user Freeze Profile (' + clean + ').',
            power: 'performance',
            targets: [{ kind: 'process', id: proc.name, label: proc.name }]
          };
          state.selectedProfile = clean;
          state.statusMsg = "Created Freeze Profile '" + clean + "' with '" + proc.name + "'!";
          state.tab = 'profiles';
          renderViewport();
        }
      });
    }

    document.body.appendChild(menu);
    const rect = menu.getBoundingClientRect();
    const left = Math.min(clientX, window.innerWidth - rect.width - 12);
    const top = Math.min(clientY, window.innerHeight - rect.height - 12);
    menu.style.left = Math.max(8, left) + 'px';
    menu.style.top = Math.max(8, top) + 'px';
    ctxMenuEl = menu;
  }

  function simulateAiReply(promptText) {
    const r = rig();
    const m = currentMetrics();
    const diag = buildDeepFindings();
    const stamp = new Date().toLocaleTimeString();
    let reply = '';
    const low = promptText.toLowerCase();
    if (low.indexOf('thermal') !== -1 || low.indexOf('fan') !== -1 || low.indexOf('diagnostic') !== -1 || low.indexOf('fail') !== -1) {
      if (m.fault) {
        reply =
          'Based on live telemetry (' + r.host + '):\n' +
          '1. [FAIL RISK] CPU Heatsink Fan reports 0 RPM while CPU is ' + m.cpuTemp + ' °C (throttling active). Check PWM fan header & cooler bearing immediately.\n' +
          '2. [FAIL RISK] 2 systemd services failed (backup-sync.service). Run `systemctl status backup-sync.service`.\n' +
          '3. [IMPROVE] NVMe wear is 78% at 86% disk capacity — free ~25 GiB to restore full TRIM write headroom.';
      } else {
        reply =
          'Thermals & cooling look healthy on ' + r.host + ' (Health Score ' + diag.score + '/100):\n' +
          '• CPU: ' + m.cpuTemp + ' °C at ' + m.cpuPct + '% load (' + m.cpuWatts + ' W RAPL) — zero throttling.\n' +
          '• GPU: ' + r.gpuName + ' at ' + m.gpuTemp + ' °C (' + m.gpuWatts + ' W / ' + r.gpuPowerCap + ' W cap).\n' +
          '• Fans: All ' + r.fans.length + ' tachometers spinning smoothly (' + r.fans.map(function (f) { return f.rpm + ' RPM'; }).join(', ') + ').';
      }
    } else if (low.indexOf('process') !== -1 || low.indexOf('consumer') !== -1 || low.indexOf('freeze') !== -1) {
      const top = state.processes.slice().sort(function (a, b) { return b.cpu - a.cpu; }).slice(0, 3);
      reply =
        'Top active resource consumers right now:\n' +
        top.map(function (p) { return '• ' + p.name + ' (PID ' + p.pid + '): ' + p.cpu.toFixed(1) + '% CPU · ' + p.rssMb + ' MiB RSS [' + p.status + ']'; }).join('\n') +
        '\nTip: Right-click distractions in the Processes tab or activate the Gamer / Studio / Developer Freeze Profile to drop them to 0% CPU.';
    } else {
      reply =
        'System Summary (' + r.cpuModel + ' + ' + r.gpuName + '):\n' +
        '• Power Profile: ' + state.powerMode.toUpperCase() + ' · Freeze Profile: ' + (state.activeFreezeProfile || 'None (all apps active)') + '\n' +
        '• Load: CPU ' + m.cpuPct + '% (' + m.cpuTemp + ' °C), GPU ' + m.gpuPct + '% (' + m.vramUsedGb + '/' + r.vramTotalGb + ' GiB VRAM), RAM ' + m.ramUsedGb + '/' + r.ramTotalGb + ' GiB.\n' +
        '• Deep Diagnostics: Score ' + diag.score + '/100 (' + diag.verdict + ').';
    }
    state.aiLog += '\n\n[' + stamp + '] You: ' + promptText + '\n[' + stamp + '] Simulated Local AI (' + state.activeModel + '):\n' + reply;
    renderViewport();
    const logBox = modalEl ? modalEl.querySelector('#sim-ai-log') : null;
    if (logBox) logBox.scrollTop = logBox.scrollHeight;
  }

  function startFakeModelPull(tag, gbSize) {
    if (state.pullProgress > 0 && state.pullProgress < 100) return;
    state.pullLabel = 'Pulling pretend GGUF ' + tag + ' (~' + gbSize + ' GB) via loopback Ollama…';
    state.pullProgress = 12;
    renderViewport();
    const step = setInterval(function () {
      state.pullProgress = Math.min(100, state.pullProgress + 24);
      if (state.pullProgress >= 100) {
        clearInterval(step);
        const shortName = tag.replace('hf.co/', '');
        if (!state.installedModels.some(function (m) { return m.name === tag; })) {
          state.installedModels.push({ name: tag, gb: gbSize, params: gbSize > 7 ? '14B' : (gbSize > 4 ? '7B' : '4B'), quant: 'Q4_K_M' });
        }
        state.activeModel = tag;
        state.pullLabel = "✓ Installed & activated pretend model '" + shortName + "'!";
        state.statusMsg = "Simulated download complete: '" + tag + "' is now active in Local AI.";
      }
      renderViewport();
    }, 240);
  }

  function renderFloatingHud(m, r) {
    if (!state.hudOpen) return '';
    const isDark = document.documentElement.getAttribute('data-theme') !== 'light';
    const alpha = (state.hudOpacity / 100).toFixed(2);
    const panelBg = isDark ? 'rgba(25, 35, 49, ' + alpha + ')' : 'rgba(255, 255, 255, ' + alpha + ')';
    const pillBg = isDark ? 'rgba(17, 27, 41, ' + Math.min(1, alpha * 0.94).toFixed(2) + ')' : 'rgba(246, 248, 251, ' + alpha + ')';
    const posStyle = state.hudFullscreen
      ? ''
      : (state.hudX !== null ? 'left:' + state.hudX + 'px;top:' + state.hudY + 'px;right:auto;' : 'top:' + state.hudY + 'px;right:24px;');

    return (
      '<div id="sim-floating-hud" class="sim-floating-hud' + (state.hudFullscreen ? ' fullscreen' : '') + '" style="background:' + panelBg + ';' + posStyle + '">' +
        '<div class="sim-hud-hdr">' +
          '<div><strong style="letter-spacing:0.05em;">DEV HUD</strong> <span class="badge ok" style="padding:2px 7px;font-size:11px;">' + effectiveIntervalLabel() + '</span></div>' +
          '<div style="display:flex;gap:4px;">' +
            (state.hudOnly ? '<button type="button" class="sim-btn outlined" data-hud-act="restore" title="Return to Main Window">↗ App</button>' : '') +
            '<button type="button" class="sim-btn" data-hud-act="mode" title="Toggle Compact / Expanded">' + (state.hudCompact ? '▣' : '▤') + '</button>' +
            '<button type="button" class="sim-btn" data-hud-act="full" title="Toggle Full-Screen HUD">⛶</button>' +
            '<button type="button" class="sim-btn" data-hud-act="close" title="Hide HUD (remembers position)">✕</button>' +
          '</div>' +
        '</div>' +
        '<div class="sim-hud-grid">' +
          '<div class="sim-hud-pill" style="background:' + pillBg + ';"><span class="txt-muted">CPU</span><br><strong class="txt-accent" style="font-size:16px;">' + m.cpuPct + '%</strong> · ' + m.cpuTemp + ' °C</div>' +
          '<div class="sim-hud-pill" style="background:' + pillBg + ';"><span class="txt-muted">GPU</span><br><strong style="font-size:16px;color:var(--blue);">' + m.gpuPct + '%</strong> · ' + m.gpuTemp + ' °C</div>' +
          (!state.hudCompact
            ? '<div class="sim-hud-pill" style="background:' + pillBg + ';"><span class="txt-muted">RAM / VRAM</span><br><strong>' + m.ramUsedGb + ' GiB</strong> · ' + m.vramUsedGb + 'G VRAM</div>' +
              '<div class="sim-hud-pill" style="background:' + pillBg + ';"><span class="txt-muted">Power &amp; Fan</span><br><strong>' + m.cpuWatts + 'W</strong> CPU · ' + (r.fans[0] ? r.fans[0].rpm : 0) + ' RPM</div>'
            : '') +
        '</div>' +
        '<div style="margin-top:8px;display:flex;align-items:center;gap:8px;font-size:11.5px;color:var(--muted);">' +
          '<span>Opacity ' + state.hudOpacity + '%</span>' +
          '<input id="sim-hud-opacity" type="range" min="35" max="100" value="' + state.hudOpacity + '" style="flex:1;accent-color:var(--accent);">' +
          '<span>Drag me!</span>' +
        '</div>' +
      '</div>'
    );
  }

  function renderTabContent(m, r) {
    if (state.hudOnly) {
      return (
        '<div class="sim-card sim-hud-only-placeholder">' +
          '<h3 style="margin:0 0 8px;">Main Window Hidden — Floating HUD-Only Eco Mode</h3>' +
          '<p class="txt-muted" style="margin:0 0 14px;">Notice the HUD badge switched automatically from <strong>1.0s Live</strong> to <strong>3.5s Eco</strong> lightweight polling (skipping heavy process &amp; SMART scans). Drag the HUD or click <strong>⛶</strong> Full-Screen to watch it accelerate back to 1.0s Live!</p>' +
          '<button type="button" class="sim-btn primary" id="sim-restore-main">↗ Restore Main DEV UTILITIES Window</button>' +
        '</div>'
      );
    }

    if (state.tab === 'overview') {
      return (
        '<div class="sim-grid-3">' +
          '<div class="sim-card">' +
            '<div class="sim-card-hdr"><span class="sim-card-title">CPU</span><span id="sim-ov-cpu" class="sim-metric-big blue">' + m.cpuPct + '%</span></div>' +
            '<canvas id="sim-spark-cpu" class="sim-spark"></canvas>' +
            '<div class="sim-subline"><span id="sim-ov-cputemp">Temp ' + m.cpuTemp + ' °C · ' + m.cpuWatts + ' W</span><span id="sim-ov-cpumhz">Clock ' + m.cpuMhz + ' MHz</span></div>' +
          '</div>' +
          '<div class="sim-card">' +
            '<div class="sim-card-hdr"><span class="sim-card-title">GPU</span><span id="sim-ov-gpu" class="sim-metric-big accent">' + m.gpuPct + '%</span></div>' +
            '<canvas id="sim-spark-gpu" class="sim-spark"></canvas>' +
            '<div class="sim-subline"><span id="sim-ov-gputemp">' + m.gpuTemp + ' °C · ' + m.gpuWatts + ' W</span><span>VRAM ' + m.vramUsedGb + ' / ' + r.vramTotalGb + ' GiB</span></div>' +
          '</div>' +
          '<div class="sim-card">' +
            '<div class="sim-card-hdr"><span class="sim-card-title">Memory</span><span id="sim-ov-ram" class="sim-metric-big iris">' + m.ramPct + '%</span></div>' +
            '<canvas id="sim-spark-ram" class="sim-spark"></canvas>' +
            '<div class="sim-subline"><span>' + m.ramUsedGb + ' / ' + r.ramTotalGb + ' GiB</span><span>Swap 0.4 GiB</span></div>' +
          '</div>' +
        '</div>' +
        '<div class="sim-card" style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">' +
          '<span style="font-size:13px;"><strong>' + r.gpuName + '</strong> &nbsp;·&nbsp; Secondary: ' + r.secondaryGpu + ' &nbsp;·&nbsp; Max Fan ' + Math.max.apply(null, r.fans.map(function (f) { return f.rpm; })) + ' RPM</span>' +
          '<div style="display:flex;gap:8px;flex-wrap:wrap;">' +
            '<span class="badge ' + (m.fault ? 'amber' : 'ok') + '">CPU throttling · ' + (m.fault ? 'ACTIVE (Thermal)' : '0 events') + '</span>' +
            '<span class="badge ok">GPU thermal slowdown · SW No · HW No</span>' +
          '</div>' +
        '</div>' +
        '<div class="sim-card">' +
          '<div class="sim-card-hdr"><span class="sim-card-title">Linux Power Mode</span><span class="txt-muted" style="font-size:12.5px;">Active: ' + state.powerMode.toUpperCase() + (state.activeFreezeProfile ? ' · Freeze Profile: ' + state.activeFreezeProfile : '') + '</span></div>' +
          '<div class="sim-modes-row">' +
            [['power-saver', '🍃 Eco'], ['balanced', '⚖ Balanced'], ['performance', '🚀 Performance'], ['turbo', '⚡ Timed Turbo']].map(function (pair) {
              return '<button type="button" class="sim-mode-btn' + (state.powerMode === pair[0] ? ' active' : '') + '" data-pm="' + pair[0] + '">' + pair[1] + '</button>';
            }).join('') +
          '</div>' +
          '<div class="txt-muted" style="font-size:12.5px;">Click any power mode to test simulated clock/wattage scaling — or open <strong>Profiles</strong> &amp; <strong>Processes</strong> to freeze specific apps in Studio, Gamer, or Developer mode.</div>' +
        '</div>'
      );
    }

    if (state.tab === 'pause') {
      const eligible = state.processes.filter(function (p) { return !p.protected && p.status !== 'zombie'; });
      return (
        '<div class="sim-card">' +
          '<div class="sim-card-hdr"><span class="sim-card-title">Timed Turbo App &amp; Scope Pause List (cgroup v2 Freezer)</span>' +
            '<div style="display:flex;gap:7px;"><button type="button" class="sim-btn outlined" id="sim-go-profiles">Open Studio / Gamer / Developer Profiles →</button></div>' +
          '</div>' +
          '<p class="txt-muted" style="margin:0 0 10px;font-size:12.8px;">Only user-selected apps pause during a timed session; core desktop compositors, audio (PipeWire), SSH, and Ollama stay protected automatically.</p>' +
          '<div class="sim-table-wrap"><table class="sim-table"><thead><tr><th>App or Service</th><th>Type</th><th>CPU %</th><th>RAM</th><th>Safety Status</th><th>Action</th></tr></thead><tbody>' +
            state.processes.slice(0, 8).map(function (p) {
              const frozen = p.status === 'stopped';
              return '<tr>' +
                '<td><strong>' + p.name + '</strong></td>' +
                '<td>App</td>' +
                '<td>' + p.cpu.toFixed(1) + '%</td>' +
                '<td>' + p.rssMb + ' MiB</td>' +
                '<td class="' + (p.protected ? 'txt-muted' : (frozen ? 'txt-amber' : 'txt-accent')) + '">' + (p.protected ? 'Protected Infrastructure' : (frozen ? 'FROZEN (0% CPU)' : 'Eligible to Pause')) + '</td>' +
                '<td>' + (p.protected || p.status === 'zombie' ? '—' : '<button type="button" class="sim-btn" data-toggle-freeze="' + p.pid + '">' + (frozen ? 'Resume' : 'Pause') + '</button>') + '</td>' +
              '</tr>';
            }).join('') +
          '</tbody></table></div>' +
          '<div class="txt-muted" style="margin-top:8px;font-size:12px;">' + eligible.length + ' eligible user apps · Protected system/compositor daemons cannot be frozen.</div>' +
        '</div>'
      );
    }

    if (state.tab === 'profiles') {
      const pNames = Object.keys(state.profiles);
      const cur = state.profiles[state.selectedProfile] || state.profiles.Studio;
      const eligibleApps = state.processes.filter(function (p) { return !p.protected && p.status !== 'zombie'; });
      const sampleServices = [
        'tracker-miner-fs-3.service',
        'app-org.kde.discover.notifier@autostart.service',
        'baloo_file.service',
        'evolution-addressbook-factory.service',
        'steam-background-helper.service'
      ];
      return (
        '<div class="sim-card">' +
          '<div class="sim-card-hdr">' +
            '<div><span class="sim-card-title">App &amp; Service Freeze Profiles (Studio · Gamer · Developer)</span> ' +
              '<span class="badge ' + (state.activeFreezeProfile ? 'ok' : '') + '">' + (state.activeFreezeProfile ? 'ACTIVE: ' + state.activeFreezeProfile : 'Idle · All apps running') + '</span>' +
            '</div>' +
            '<div style="display:flex;gap:7px;flex-wrap:wrap;">' +
              '<button type="button" class="sim-btn outlined" id="sim-fp-thaw"' + (!state.activeFreezeProfile ? ' disabled' : '') + '>Thaw / Restore All</button>' +
              '<button type="button" class="sim-btn primary" id="sim-fp-activate">Activate &amp; Freeze "' + state.selectedProfile + '"</button>' +
            '</div>' +
          '</div>' +
          '<div style="display:flex;gap:7px;align-items:center;flex-wrap:wrap;margin-bottom:8px;">' +
            pNames.map(function (n) {
              return '<button type="button" class="sim-btn' + (state.selectedProfile === n ? ' active' : '') + '" data-pick-prof="' + n + '">' + n + '</button>';
            }).join('') +
            '<button type="button" class="sim-btn outlined" id="sim-fp-new">+ New Profile…</button>' +
          '</div>' +
          '<p class="txt-muted" style="margin:0 0 10px;font-size:12.8px;">' + cur.desc + '</p>' +
          '<div class="sim-table-wrap"><table class="sim-table"><thead><tr><th>Target App / Service</th><th>Type</th><th>Identifier</th><th>Simulated Live Status</th><th>Remove</th></tr></thead><tbody>' +
            (cur.targets.length ? cur.targets.map(function (t, idx) {
              let st = 'Not running';
              let cls = 'txt-muted';
              if (t.kind === 'service') {
                const isFrz = state.frozenServices.indexOf(t.id) !== -1;
                st = isFrz ? 'FROZEN (cgroup)' : 'Active systemd --user service';
                cls = isFrz ? 'txt-amber' : 'txt-accent';
              } else {
                const match = state.processes.find(function (p) { return p.name.toLowerCase() === t.id.toLowerCase(); });
                if (match) {
                  st = match.status === 'stopped' ? 'FROZEN (PID ' + match.pid + ' · 0% CPU)' : 'Running (PID ' + match.pid + ' · ' + match.cpu.toFixed(1) + '% CPU)';
                  cls = match.status === 'stopped' ? 'txt-amber' : 'txt-accent';
                }
              }
              return '<tr><td><strong>' + t.label + '</strong></td><td>' + (t.kind === 'service' ? 'User Service' : 'App / Process') + '</td><td><code>' + t.id + '</code></td><td class="' + cls + '">' + st + '</td>' +
                '<td><button type="button" class="sim-btn" data-rem-target="' + idx + '">Remove</button></td></tr>';
            }).join('') : '<tr><td colspan="5" class="txt-muted">No targets in this profile yet — add an app or user service below!</td></tr>') +
          '</tbody></table></div>' +
          '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px;align-items:center;">' +
            '<select id="sim-add-app-sel" class="sim-select">' +
              eligibleApps.map(function (p) { return '<option value="' + p.name + '">' + p.name + ' (' + p.cpu.toFixed(1) + '% CPU)</option>'; }).join('') +
            '</select>' +
            '<button type="button" class="sim-btn outlined" id="sim-add-app-btn">+ Add Running App</button>' +
            '<select id="sim-add-svc-sel" class="sim-select">' +
              sampleServices.map(function (s) { return '<option value="' + s + '">' + s + '</option>'; }).join('') +
            '</select>' +
            '<button type="button" class="sim-btn outlined" id="sim-add-svc-btn">+ Add User Service</button>' +
          '</div>' +
        '</div>'
      );
    }

    if (state.tab === 'cpu') {
      const cells = [];
      for (let i = 0; i < r.cores; i++) {
        const pct = Math.max(2, Math.min(99, Math.round(m.cpuPct + Math.sin(i * 1.4 + Date.now() / 700) * 14)));
        const ghz = (m.cpuMhz / 1000 + (i % 3) * 0.08).toFixed(2);
        cells.push(
          '<div class="sim-core-cell">' +
            '<div style="display:flex;justify-content:space-between;"><strong>Core ' + i + '</strong><span>' + pct + '% · ' + ghz + ' GHz</span></div>' +
            '<div class="sim-bar-track"><div class="sim-bar-fill blue" style="width:' + pct + '%;"></div></div>' +
          '</div>'
        );
      }
      return (
        '<div class="sim-grid-2">' +
          '<div class="sim-card">' +
            '<div class="sim-card-hdr"><span class="sim-card-title">Host &amp; Processor Topology</span><span class="badge ok">RAPL Power Active</span></div>' +
            '<div style="font-size:13px;line-height:1.75;">' +
              '<div><span class="txt-muted">Processor:</span> <strong>' + r.cpuModel + '</strong></div>' +
              '<div><span class="txt-muted">OS / Kernel:</span> ' + r.os + '</div>' +
              '<div><span class="txt-muted">Package Power:</span> <strong>' + m.cpuWatts + ' W</strong> &nbsp;·&nbsp; <span class="txt-muted">Package Temp:</span> <strong>' + m.cpuTemp + ' °C</strong></div>' +
              '<div><span class="txt-muted">Governor:</span> <code>' + state.powerMode + '</code> &nbsp;·&nbsp; <span class="txt-muted">Average Clock:</span> ' + m.cpuMhz + ' MHz</div>' +
            '</div>' +
          '</div>' +
          '<div class="sim-card">' +
            '<div class="sim-card-hdr"><span class="sim-card-title">Memory &amp; Page Cache Breakdown</span><span class="badge">' + m.ramUsedGb + ' / ' + r.ramTotalGb + ' GiB</span></div>' +
            '<div style="font-size:13px;line-height:1.8;">' +
              '<div>Used RAM (' + m.ramPct + '%)</div><div class="sim-bar-track"><div class="sim-bar-fill iris" style="width:' + m.ramPct + '%;"></div></div>' +
              '<div style="margin-top:8px;" class="txt-muted">Page Cache: 6.4 GiB &nbsp;·&nbsp; Buffers: 0.8 GiB &nbsp;·&nbsp; Available: ' + (r.ramTotalGb - m.ramUsedGb).toFixed(1) + ' GiB</div>' +
            '</div>' +
          '</div>' +
        '</div>' +
        '<div class="sim-card"><div class="sim-card-hdr"><span class="sim-card-title">Per-Core Utilization &amp; Frequency Grid</span></div><div class="sim-core-grid">' + cells.join('') + '</div></div>'
      );
    }

    if (state.tab === 'gpu') {
      const vramPct = Math.round((m.vramUsedGb / r.vramTotalGb) * 100);
      return (
        '<div class="sim-grid-2">' +
          '<div class="sim-card">' +
            '<div class="sim-card-hdr"><span class="sim-card-title">' + r.gpuName + '</span><span class="badge ok">' + r.gpuVendor + '</span></div>' +
            '<div style="font-size:13px;line-height:1.8;">' +
              '<div>Core Utilization: <strong>' + m.gpuPct + '%</strong> · Temp: <strong>' + m.gpuTemp + ' °C</strong> · Power: <strong>' + m.gpuWatts + ' / ' + r.gpuPowerCap + ' W</strong></div>' +
              '<div class="sim-bar-track"><div class="sim-bar-fill" style="width:' + m.gpuPct + '%;"></div></div>' +
              '<div style="margin-top:8px;">Dedicated VRAM: <strong>' + m.vramUsedGb + ' / ' + r.vramTotalGb + ' GiB (' + vramPct + '%)</strong></div>' +
              '<div class="sim-bar-track"><div class="sim-bar-fill blue" style="width:' + vramPct + '%;"></div></div>' +
              '<div style="margin-top:8px;" class="txt-muted">Secondary Hybrid Adapter: <strong>' + r.secondaryGpu + '</strong></div>' +
            '</div>' +
          '</div>' +
          '<div class="sim-card">' +
            '<div class="sim-card-hdr"><span class="sim-card-title">Cooling Fans &amp; Categorized Thermal Sensors</span></div>' +
            '<div class="sim-table-wrap"><table class="sim-table"><thead><tr><th>Sensor / Fan</th><th>Group</th><th>Reading</th><th>State</th></tr></thead><tbody>' +
              r.fans.map(function (f) {
                const bad = f.rpm === 0 && m.cpuTemp >= 70;
                return '<tr><td><strong>' + f.label + '</strong></td><td>' + f.group + '</td><td>' + f.rpm + ' RPM</td><td class="' + (bad ? 'txt-warn' : 'txt-accent') + '">' + (bad ? 'STALLED (FAIL RISK)' : 'Nominal') + '</td></tr>';
              }).join('') +
              '<tr><td>NVMe Composite</td><td>Storage</td><td>41 °C</td><td class="txt-accent">Nominal</td></tr>' +
              '<tr><td>VRM / Motherboard</td><td>Motherboard</td><td>47 °C</td><td class="txt-accent">Nominal</td></tr>' +
            '</tbody></table></div>' +
          '</div>' +
        '</div>'
      );
    }

    if (state.tab === 'storage') {
      const wear = m.fault ? 78 : 4;
      const rootPct = m.fault ? 86 : 48;
      return (
        '<div class="sim-card">' +
          '<div class="sim-card-hdr"><span class="sim-card-title">Physical NVMe / SATA Drives &amp; SMART Longevity</span><span class="badge ok">smartctl JSON Active</span></div>' +
          '<div class="sim-table-wrap"><table class="sim-table"><thead><tr><th>Drive</th><th>Model</th><th>Transport</th><th>SMART</th><th>Temp</th><th>Flash Wear</th><th>Spare</th><th>Media Errors</th></tr></thead><tbody>' +
            '<tr><td><code>nvme0n1</code></td><td><strong>Samsung SSD 990 PRO 2TB</strong></td><td>NVMe PCIe 4.0</td><td class="txt-accent">PASSED</td><td>41 °C</td><td class="' + (wear > 70 ? 'txt-amber' : 'txt-accent') + '">' + wear + '% used</td><td>100%</td><td>0</td></tr>' +
            '<tr><td><code>nvme1n1</code></td><td><strong>WD_BLACK SN850X 2TB</strong></td><td>NVMe PCIe 4.0</td><td class="txt-accent">PASSED</td><td>39 °C</td><td class="txt-accent">2% used</td><td>100%</td><td>0</td></tr>' +
          '</tbody></table></div>' +
        '</div>' +
        '<div class="sim-grid-2">' +
          '<div class="sim-card"><div class="sim-card-hdr"><span class="sim-card-title">Live Disk Throughput</span><span>' + state.histDiskR[state.histDiskR.length - 1] + ' MiB/s Read</span></div><canvas id="sim-spark-disk" class="sim-spark"></canvas></div>' +
          '<div class="sim-card"><div class="sim-card-hdr"><span class="sim-card-title">Mounted Volumes</span></div>' +
            '<div style="font-size:13px;line-height:1.8;">' +
              '<div><code>/</code> (ext4) — <strong>' + rootPct + '% full</strong> (1.8 TiB total)</div>' +
              '<div class="sim-bar-track"><div class="sim-bar-fill ' + (rootPct > 80 ? 'amber' : '') + '" style="width:' + rootPct + '%;"></div></div>' +
              '<div style="margin-top:8px;"><code>/home/media</code> (btrfs) — <strong>34% full</strong> (2.0 TiB total)</div>' +
              '<div class="sim-bar-track"><div class="sim-bar-fill blue" style="width:34%;"></div></div>' +
            '</div>' +
          '</div>' +
        '</div>'
      );
    }

    if (state.tab === 'network') {
      return (
        '<div class="sim-grid-2">' +
          '<div class="sim-card"><div class="sim-card-hdr"><span class="sim-card-title">Live Network Throughput</span><span class="badge ok">Gateway RTT 1.4 ms</span></div><canvas id="sim-spark-net" class="sim-spark"></canvas>' +
            '<div class="sim-subline"><span>Download: ' + state.histNetD[state.histNetD.length - 1] + ' MiB/s</span><span>Upload: 0.4 MiB/s</span></div>' +
          '</div>' +
          '<div class="sim-card"><div class="sim-card-hdr"><span class="sim-card-title">Active Interfaces &amp; Per-Process Sockets</span></div>' +
            '<div class="sim-table-wrap"><table class="sim-table"><thead><tr><th>Adapter / Process</th><th>Details</th><th>State</th></tr></thead><tbody>' +
              '<tr><td><code>enp6s0</code> (2.5GbE)</td><td>2500 Mb/s · MTU 1500</td><td class="txt-accent">UP</td></tr>' +
              '<tr><td><code>wlan0</code> (Wi-Fi 7)</td><td>1200 Mb/s · MTU 1500</td><td class="txt-accent">UP</td></tr>' +
              '<tr><td><code>chromium</code></td><td>28 active TCP/QUIC sockets</td><td>ESTABLISHED</td></tr>' +
              '<tr><td><code>ollama</code></td><td>127.0.0.1:11434 (Loopback Only)</td><td class="txt-accent">LISTEN</td></tr>' +
            '</tbody></table></div>' +
          '</div>' +
        '</div>'
      );
    }

    if (state.tab === 'processes') {
      const rows = sortedFilteredProcesses();
      const cols = [
        ['pid', 'PID'],
        ['name', 'Process'],
        ['user', 'User'],
        ['status', 'State'],
        ['cpu', 'CPU %'],
        ['ramPct', 'RAM %'],
        ['rssMb', 'RSS'],
        ['readKbs', 'Read/s'],
        ['writeKbs', 'Write/s'],
        ['sockets', 'Sockets']
      ];
      const sel = state.processes.find(function (p) { return p.pid === state.selectedPid; }) || rows[0];
      return (
        '<div class="sim-card" style="padding:9px 12px;">' +
          '<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">' +
            '<input id="sim-proc-search" class="sim-input" style="flex:1;min-width:210px;" placeholder="Search PID, process, command… (Click any column header to sort · Right-click row for actions)" value="' + state.procSearch.replace(/"/g, '&quot;') + '">' +
            '<select id="sim-proc-filter" class="sim-select">' +
              [['all', 'Filter: All'], ['high', 'High Load'], ['unresponsive', 'Zombie / Frozen'], ['network', 'With Network']].map(function (o) {
                return '<option value="' + o[0] + '"' + (state.procFilter === o[0] ? ' selected' : '') + '>' + o[1] + '</option>';
              }).join('') +
            '</select>' +
            '<button type="button" class="sim-btn outlined" id="sim-flip-sort">' + (state.sortDesc ? '▼ High→Low' : '▲ Low→High') + '</button>' +
            '<span class="txt-muted" style="font-size:12px;">' + rows.length + ' / ' + state.processes.length + ' processes</span>' +
          '</div>' +
        '</div>' +
        '<div class="sim-table-wrap" style="flex:1;min-height:190px;">' +
          '<table class="sim-table"><thead><tr>' +
            cols.map(function (c) {
              const isSorted = state.sortCol === c[0];
              const arrow = isSorted ? (state.sortDesc ? ' ▼' : ' ▲') : '';
              return '<th class="sortable' + (isSorted ? ' sorted' : '') + '" data-sort-col="' + c[0] + '">' + c[1] + arrow + '</th>';
            }).join('') +
            '<th>Menu</th>' +
          '</tr></thead><tbody>' +
            rows.map(function (p) {
              const isSel = sel && sel.pid === p.pid;
              const cls = p.status === 'zombie' ? 'txt-warn' : (p.status === 'stopped' ? 'txt-amber' : (p.cpu >= 25 ? 'txt-amber' : ''));
              return '<tr class="' + (isSel ? 'selected ' : '') + cls + '" data-pid="' + p.pid + '">' +
                '<td>' + p.pid + '</td>' +
                '<td><strong>' + p.name + '</strong>' + (p.protected ? ' <small class="txt-muted">[Protected]</small>' : '') + '</td>' +
                '<td>' + p.user + '</td>' +
                '<td>' + (p.status === 'stopped' ? 'FROZEN' : p.status) + '</td>' +
                '<td>' + p.cpu.toFixed(1) + '%</td>' +
                '<td>' + p.ramPct.toFixed(1) + '%</td>' +
                '<td>' + p.rssMb + ' MiB</td>' +
                '<td>' + p.readKbs + ' KB/s</td>' +
                '<td>' + p.writeKbs + ' KB/s</td>' +
                '<td>' + p.sockets + '</td>' +
                '<td><button type="button" class="sim-btn" data-row-menu="' + p.pid + '">Actions ▾</button></td>' +
              '</tr>';
            }).join('') +
          '</tbody></table>' +
        '</div>' +
        (sel ? (
          '<div class="sim-card" style="padding:10px 13px;">' +
            '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">' +
              '<div><strong>' + sel.name + ' (PID ' + sel.pid + ')</strong> &nbsp;<span class="txt-muted" style="font-size:12px;">User: ' + sel.user + ' · State: ' + sel.status + ' · RSS: ' + sel.rssMb + ' MiB · Cmd: <code>' + sel.cmd + '</code></span></div>' +
              '<div style="display:flex;gap:6px;flex-wrap:wrap;">' +
                '<button type="button" class="sim-btn outlined" id="sim-insp-prof">Add to Freeze Profile ▾</button>' +
                '<button type="button" class="sim-btn" id="sim-insp-freeze"' + (sel.protected || sel.status === 'zombie' ? ' disabled' : '') + '>' + (sel.status === 'stopped' ? 'Resume Process' : 'Freeze Process') + '</button>' +
                '<button type="button" class="sim-btn warn" id="sim-insp-kill"' + (sel.protected || sel.status === 'zombie' ? ' disabled' : '') + '>Terminate (SIGTERM)</button>' +
              '</div>' +
            '</div>' +
          '</div>'
        ) : '')
      );
    }

    if (state.tab === 'diagnostics') {
      const diag = buildDeepFindings();
      const filtered = diag.findings.filter(function (f) {
        if (state.diagFilter === 'issues') return f.sev !== 'HEALTHY';
        if (state.diagFilter !== 'all') return f.area === state.diagFilter;
        return true;
      });
      const badgeCls = diag.verdict.indexOf('FAILURE') !== -1 ? 'warn' : (diag.verdict.indexOf('IMPROVEMENT') !== -1 ? 'amber' : 'ok');
      return (
        '<div class="sim-card">' +
          '<div class="sim-card-hdr">' +
            '<div><span class="sim-card-title">Full-System &amp; Utility Failure-Risk / Improvement Analyzer</span> ' +
              '<span class="badge ' + badgeCls + '">SCORE ' + diag.score + '/100 · ' + diag.verdict + '</span>' +
            '</div>' +
            '<div style="display:flex;gap:7px;flex-wrap:wrap;">' +
              '<select id="sim-diag-filter" class="sim-select">' +
                [['all', 'All Audited Areas'], ['issues', 'Needs Attention Only'], ['Cooling & Fans', 'Cooling & Fans'], ['Thermals', 'Thermals'], ['Services & Processes', 'Services & Processes'], ['Storage & SMART', 'Storage & SMART'], ['DEV UTILITIES', 'DEV UTILITIES']].map(function (o) {
                  return '<option value="' + o[0] + '"' + (state.diagFilter === o[0] ? ' selected' : '') + '>' + o[1] + '</option>';
                }).join('') +
              '</select>' +
              '<button type="button" class="sim-btn ' + (m.fault ? 'warn' : 'outlined') + '" id="sim-toggle-fault">' + (m.fault ? '✓ Fault Demo Active (Click to Heal)' : '⚡ Simulate Hardware/Fan Faults') + '</button>' +
              '<button type="button" class="sim-btn primary" id="sim-diag-ask-ai">Ask Local AI About Findings →</button>' +
            '</div>' +
          '</div>' +
          '<div class="sim-table-wrap"><table class="sim-table"><thead><tr><th>Severity</th><th>Area</th><th>Component</th><th>Observed Condition / Telemetry</th><th>Recommended Improvement / Fix</th></tr></thead><tbody>' +
            filtered.map(function (f) {
              const c = f.sev === 'FAIL_RISK' ? 'txt-warn' : (f.sev === 'IMPROVE' ? 'txt-amber' : 'txt-accent');
              return '<tr><td class="' + c + '">' + f.sev.replace('_', ' ') + '</td><td>' + f.area + '</td><td><strong>' + f.comp + '</strong></td><td class="wrap-cell">' + f.obs + '</td><td class="wrap-cell">' + f.fix + '</td></tr>';
            }).join('') +
          '</tbody></table></div>' +
        '</div>'
      );
    }

    // Tab 10: Local AI + Task Hardware Scanner + Hugging Face GGUF Hub
    const hfMatches = PRETEND_HF_CATALOG.filter(function (item) {
      const q = state.hfQuery.trim().toLowerCase();
      return !q || item.repo.toLowerCase().indexOf(q) !== -1 || item.why.toLowerCase().indexOf(q) !== -1;
    });
    return (
      '<div class="sim-grid-2">' +
        '<div class="sim-card">' +
          '<div class="sim-card-hdr"><span class="sim-card-title">Local Telemetry AI Assistant (127.0.0.1:11434)</span><span class="badge ok">Active: ' + state.activeModel + '</span></div>' +
          '<div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px;">' +
            ['System Health Summary', 'Thermals & Cooling Fans', 'Top Process Consumers', 'Explain Diagnostic Findings'].map(function (q) {
              return '<button type="button" class="sim-btn" data-ai-quick="' + q + '">' + q + '</button>';
            }).join('') +
          '</div>' +
          '<div id="sim-ai-log" class="sim-ai-log">' + state.aiLog.replace(/</g, '&lt;') + '</div>' +
          '<div style="display:flex;gap:7px;margin-top:8px;">' +
            '<input id="sim-ai-input" class="sim-input" style="flex:1;" placeholder="Ask pretend local LLM about CPU, GPU, fans, SMART, or processes…">' +
            '<button type="button" class="sim-btn primary" id="sim-ai-send">Ask Local AI</button>' +
          '</div>' +
        '</div>' +
        '<div class="sim-card">' +
          '<div class="sim-card-hdr"><span class="sim-card-title">Smart System-Scan LLM Finder &amp; Hugging Face GGUF Hub</span><span class="badge">' + r.vramTotalGb + ' GiB VRAM Detected</span></div>' +
          '<div style="font-size:12.5px;margin-bottom:8px;" class="txt-accent">' +
            '✓ Local Model Recommended First (0 GB download): <strong>' + state.installedModels[0].name + '</strong> — already installed &amp; fits 100% in ' + r.vramTotalGb + ' GiB VRAM!' +
          '</div>' +
          '<div style="display:flex;gap:6px;margin-bottom:8px;flex-wrap:wrap;">' +
            '<input id="sim-hf-search" class="sim-input" style="flex:1;" placeholder="Search pretend Hugging Face GGUF models (gemma, qwen, deepseek)…" value="' + state.hfQuery.replace(/"/g, '&quot;') + '">' +
            '<button type="button" class="sim-btn outlined" id="sim-catch-gguf">Simulate Browser .gguf Download</button>' +
          '</div>' +
          (state.caughtGguf ? '<div style="margin-bottom:8px;"><button type="button" class="sim-btn primary" id="sim-import-caught">⬇ Auto-Caught in ~/Downloads: Install ' + state.caughtGguf + ' into Ollama</button></div>' : '') +
          (state.pullLabel ? '<div style="font-size:12px;margin-bottom:6px;" class="txt-accent">' + state.pullLabel + ' (' + state.pullProgress + '%)</div>' : '') +
          '<div class="sim-table-wrap"><table class="sim-table"><thead><tr><th>Hugging Face GGUF Repo</th><th>Size</th><th>Rig Fit</th><th>Action</th></tr></thead><tbody>' +
            hfMatches.map(function (h) {
              const fits = r.vramTotalGb >= h.minVram;
              const installed = state.installedModels.some(function (im) { return im.name === h.tag; });
              return '<tr><td><strong>' + h.repo + '</strong></td><td>~' + h.gb + ' GB</td>' +
                '<td class="' + (fits ? 'txt-accent' : 'txt-amber') + '">' + (fits ? 'Fits 100% in VRAM' : 'Hybrid GPU+RAM') + '</td>' +
                '<td><button type="button" class="sim-btn ' + (installed ? '' : 'outlined') + '" data-pull-hf="' + h.tag + '" data-pull-gb="' + h.gb + '">' + (installed ? 'Activate' : '1-Click Pull GGUF') + '</button></td></tr>';
            }).join('') +
          '</tbody></table></div>' +
        '</div>' +
      '</div>'
    );
  }

  function updateLiveBindings() {
    if (!modalEl || !state.open) return;
    const m = currentMetrics();
    const clockEl = modalEl.querySelector('#sim-clock');
    if (clockEl) {
      clockEl.textContent = 'Simulated (' + effectiveIntervalLabel() + ') · ' + new Date().toLocaleTimeString();
    }
    const cpuEl = modalEl.querySelector('#sim-ov-cpu');
    if (cpuEl) cpuEl.textContent = m.cpuPct + '%';
    const gpuEl = modalEl.querySelector('#sim-ov-gpu');
    if (gpuEl) gpuEl.textContent = m.gpuPct + '%';
    const ramEl = modalEl.querySelector('#sim-ov-ram');
    if (ramEl) ramEl.textContent = m.ramPct + '%';
    const ctEl = modalEl.querySelector('#sim-ov-cputemp');
    if (ctEl) ctEl.textContent = 'Temp ' + m.cpuTemp + ' °C · ' + m.cpuWatts + ' W';
    const cmEl = modalEl.querySelector('#sim-ov-cpumhz');
    if (cmEl) cmEl.textContent = 'Clock ' + m.cpuMhz + ' MHz';
    const gtEl = modalEl.querySelector('#sim-ov-gputemp');
    if (gtEl) gtEl.textContent = m.gpuTemp + ' °C · ' + m.gpuWatts + ' W';

    drawSparkline(modalEl.querySelector('#sim-spark-cpu'), state.histCpu, themeColor('--blue', '#9cbfff'), 100);
    drawSparkline(modalEl.querySelector('#sim-spark-gpu'), state.histGpu, themeColor('--accent', '#73e5c6'), 100);
    drawSparkline(modalEl.querySelector('#sim-spark-ram'), state.histRam, themeColor('--iris', '#c6abff'), 100);
    drawSparkline(modalEl.querySelector('#sim-spark-disk'), state.histDiskR, themeColor('--accent', '#73e5c6'), 6);
    drawSparkline(modalEl.querySelector('#sim-spark-net'), state.histNetD, themeColor('--blue', '#9cbfff'), 5);
  }

  function attachHudDrag(hudEl, viewportEl) {
    if (!hudEl || !viewportEl) return;
    let dragging = false;
    let startX = 0;
    let startY = 0;
    let origLeft = 0;
    let origTop = 0;

    hudEl.addEventListener('pointerdown', function (ev) {
      if (state.hudFullscreen) return;
      if (ev.target.closest('button') || ev.target.closest('input')) return;
      dragging = true;
      const hRect = hudEl.getBoundingClientRect();
      const vRect = viewportEl.getBoundingClientRect();
      origLeft = hRect.left - vRect.left;
      origTop = hRect.top - vRect.top + viewportEl.scrollTop;
      startX = ev.clientX;
      startY = ev.clientY;
      hudEl.setPointerCapture(ev.pointerId);
    });

    hudEl.addEventListener('pointermove', function (ev) {
      if (!dragging) return;
      const maxLeft = Math.max(10, viewportEl.clientWidth - hudEl.offsetWidth - 10);
      const maxTop = Math.max(10, viewportEl.clientHeight - hudEl.offsetHeight - 10);
      state.hudX = Math.max(8, Math.min(maxLeft, Math.round(origLeft + (ev.clientX - startX))));
      state.hudY = Math.max(8, Math.min(maxTop, Math.round(origTop + (ev.clientY - startY))));
      hudEl.style.left = state.hudX + 'px';
      hudEl.style.top = state.hudY + 'px';
      hudEl.style.right = 'auto';
    });

    hudEl.addEventListener('pointerup', function () {
      if (dragging) {
        dragging = false;
        state.statusMsg = 'HUD position saved at (' + state.hudX + ', ' + state.hudY + ') — hides & reopens in this exact spot!';
        const sb = modalEl ? modalEl.querySelector('#sim-status-msg') : null;
        if (sb) sb.textContent = state.statusMsg;
      }
    });
  }

  function renderViewport() {
    if (!modalEl) return;
    closeContextMenu();
    const r = rig();
    const m = currentMetrics();
    const step = TOUR_STEPS[state.tourIdx] || TOUR_STEPS[0];

    modalEl.innerHTML =
      '<div class="sim-shell" role="dialog" aria-modal="true" aria-label="DEV UTILITIES Interactive Simulator">' +
        '<div class="sim-tour-bar">' +
          '<div class="sim-tour-left">' +
            '<span class="sim-step-pill">WALKTHROUGH ' + (state.tourIdx + 1) + ' / ' + TOUR_STEPS.length + '</span>' +
            '<div class="sim-tour-text"><strong>' + step.title + ':</strong> ' + step.hint + '</div>' +
          '</div>' +
          '<div class="sim-tour-controls">' +
            '<button type="button" class="sim-btn" id="sim-prev-step">◀ Prev</button>' +
            '<button type="button" class="sim-btn primary" id="sim-next-step">Next Tour Step ▶</button>' +
            '<select id="sim-rig-picker" class="sim-select" title="Switch Pretend Hardware Rig">' +
              '<option value="rtx3070"' + (state.rigKey === 'rtx3070' ? ' selected' : '') + '>Rig: RTX 3070 (8GB) Desktop</option>' +
              '<option value="egpu"' + (state.rigKey === 'egpu' ? ' selected' : '') + '>Rig: Radeon RX 7800 XT USB4 eGPU</option>' +
              '<option value="faultdemo"' + (state.rigKey === 'faultdemo' ? ' selected' : '') + '>Rig: Fault &amp; Stalled-Fan Demo</option>' +
            '</select>' +
            '<button type="button" class="sim-btn warn" id="sim-close-btn">✕ Close Simulator</button>' +
          '</div>' +
        '</div>' +

        '<div class="sim-app-header">' +
          '<div class="sim-app-brand">' +
            '<img src="./dev-utilities.svg" alt="" width="34" height="34">' +
            '<strong>DEV UTILITIES</strong>' +
            '<span class="badge ok">' + r.host + '</span>' +
            (m.fault ? '<button type="button" class="sim-btn warn" id="sim-alert-pill">⚠ 3 Hardware / Service Alerts</button>' : '') +
          '</div>' +
          '<div class="sim-app-right">' +
            '<span id="sim-clock" class="sim-live-clock">Simulated (' + effectiveIntervalLabel() + ') · ' + new Date().toLocaleTimeString() + '</span>' +
            '<select id="sim-rate-select" class="sim-select" title="Adaptive Update Interval">' +
              [['auto', 'Auto (Smart)'], ['1.0', 'Fast (1.0s)'], ['2.0', 'Balanced (2.0s)'], ['4.0', 'Low Resource (4.0s)'], ['8.0', 'Eco Idle (8.0s)']].map(function (o) {
                return '<option value="' + o[0] + '"' + (state.refreshMode === o[0] ? ' selected' : '') + '>' + o[1] + '</option>';
              }).join('') +
            '</select>' +
            '<button type="button" class="sim-btn outlined' + (state.hudOpen ? ' active' : '') + '" id="sim-toggle-hud">▣ HUD</button>' +
            '<button type="button" class="sim-btn" id="sim-hud-only">HUD Only</button>' +
            '<button type="button" class="sim-btn" id="sim-theme-flip" title="Toggle Dark / Light DEV APPS Theme">☀/☾</button>' +
          '</div>' +
        '</div>' +

        '<div class="sim-tabs" role="tablist">' +
          TABS.map(function (t) {
            return '<button type="button" class="sim-tab' + (state.tab === t.id && !state.hudOnly ? ' active' : '') + '" data-tab="' + t.id + '">' + t.label + '</button>';
          }).join('') +
        '</div>' +

        '<div class="sim-viewport" id="sim-viewport">' +
          renderTabContent(m, r) +
          renderFloatingHud(m, r) +
        '</div>' +

        '<div class="sim-statusbar">' +
          '<span id="sim-status-msg">' + state.statusMsg + '</span>' +
          '<span>100% Synthetic Walkthrough Data · Download AppImage or .deb on main page for real hardware telemetry</span>' +
        '</div>' +
      '</div>';

    wireModalEvents();
    updateLiveBindings();
  }

  function applyTourStep(idx) {
    state.tourIdx = (idx + TOUR_STEPS.length) % TOUR_STEPS.length;
    const step = TOUR_STEPS[state.tourIdx];
    state.hudOnly = false;
    state.tab = step.tab;
    if (step.openHud) {
      state.hudOpen = true;
    }
    state.statusMsg = 'Walkthrough Step ' + (state.tourIdx + 1) + ': ' + step.title;
    renderViewport();
  }

  function wireModalEvents() {
    if (!modalEl) return;
    const q = function (sel) { return modalEl.querySelector(sel); };

    q('#sim-close-btn').addEventListener('click', closeSimulator);
    q('#sim-prev-step').addEventListener('click', function () { applyTourStep(state.tourIdx - 1); });
    q('#sim-next-step').addEventListener('click', function () { applyTourStep(state.tourIdx + 1); });

    q('#sim-rig-picker').addEventListener('change', function (e) {
      state.rigKey = e.target.value;
      state.statusMsg = 'Switched simulated machine to ' + rig().gpuName + ' (' + rig().cpuModel + ').';
      renderViewport();
    });

    q('#sim-rate-select').addEventListener('change', function (e) {
      state.refreshMode = e.target.value;
      state.statusMsg = 'Update interval mode set to ' + effectiveIntervalLabel() + '.';
      renderViewport();
    });

    q('#sim-toggle-hud').addEventListener('click', function () {
      state.hudOpen = !state.hudOpen;
      if (!state.hudOpen) state.hudOnly = false;
      state.statusMsg = state.hudOpen
        ? 'Opened translucent HUD' + (state.hudX !== null ? ' at saved position (' + state.hudX + ', ' + state.hudY + ').' : ' — drag it anywhere!')
        : 'Closed HUD (position remembered for next open).';
      renderViewport();
    });

    q('#sim-hud-only').addEventListener('click', function () {
      state.hudOpen = true;
      state.hudOnly = !state.hudOnly;
      state.statusMsg = state.hudOnly
        ? 'Entered HUD-Only Eco Mode — update interval dropped automatically to 3.5s Eco!'
        : 'Restored full 10-tab main window (1.0s Live polling).';
      renderViewport();
    });

    q('#sim-theme-flip').addEventListener('click', function () {
      const mainToggle = document.getElementById('theme-toggle');
      if (mainToggle) mainToggle.click();
      renderViewport();
    });

    const alertPill = q('#sim-alert-pill');
    if (alertPill) {
      alertPill.addEventListener('click', function () {
        state.hudOnly = false;
        state.tab = 'diagnostics';
        renderViewport();
      });
    }

    modalEl.querySelectorAll('[data-tab]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        state.hudOnly = false;
        state.tab = btn.getAttribute('data-tab');
        renderViewport();
      });
    });

    const restoreBtn = q('#sim-restore-main');
    if (restoreBtn) {
      restoreBtn.addEventListener('click', function () {
        state.hudOnly = false;
        renderViewport();
      });
    }

    // Overview power modes
    modalEl.querySelectorAll('[data-pm]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        state.powerMode = btn.getAttribute('data-pm');
        state.statusMsg = 'Applied simulated Linux power mode: ' + state.powerMode.toUpperCase() + '.';
        renderViewport();
      });
    });

    // Pause list actions
    const goProf = q('#sim-go-profiles');
    if (goProf) goProf.addEventListener('click', function () { state.tab = 'profiles'; renderViewport(); });
    modalEl.querySelectorAll('[data-toggle-freeze]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        const pid = Number(btn.getAttribute('data-toggle-freeze'));
        const p = state.processes.find(function (x) { return x.pid === pid; });
        if (!p) return;
        if (p.status === 'stopped') {
          p.status = 'sleeping';
          p.cpu = p._origCpu || 5.0;
          state.statusMsg = "Resumed '" + p.name + "' (PID " + p.pid + ').';
        } else {
          p._origCpu = p.cpu || 5.0;
          p.cpu = 0.0;
          p.status = 'stopped';
          state.statusMsg = "Paused '" + p.name + "' (PID " + p.pid + ') — 0% CPU while retaining memory.';
        }
        renderViewport();
      });
    });

    // Freeze Profiles tab
    modalEl.querySelectorAll('[data-pick-prof]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        state.selectedProfile = btn.getAttribute('data-pick-prof');
        renderViewport();
      });
    });
    const actProfBtn = q('#sim-fp-activate');
    if (actProfBtn) actProfBtn.addEventListener('click', function () { activateFreezeProfile(state.selectedProfile); });
    const thawBtn = q('#sim-fp-thaw');
    if (thawBtn) thawBtn.addEventListener('click', thawAllProfiles);
    const newProfBtn = q('#sim-fp-new');
    if (newProfBtn) {
      newProfBtn.addEventListener('click', function () {
        const nm = window.prompt('Create new Freeze Profile (e.g. Streaming, Local AI, Recording):', 'Streaming');
        if (nm && nm.trim()) {
          const clean = nm.trim().slice(0, 32);
          state.profiles[clean] = { desc: 'Custom user Freeze Profile (' + clean + ').', power: 'performance', targets: [] };
          state.selectedProfile = clean;
          state.statusMsg = "Created custom Freeze Profile '" + clean + "'. Add apps or user services below!";
          renderViewport();
        }
      });
    }
    modalEl.querySelectorAll('[data-rem-target]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        const idx = Number(btn.getAttribute('data-rem-target'));
        const cur = state.profiles[state.selectedProfile];
        if (cur) {
          const removed = cur.targets.splice(idx, 1)[0];
          if (removed) state.statusMsg = "Removed '" + removed.label + "' from " + state.selectedProfile + '.';
          renderViewport();
        }
      });
    });
    const addAppBtn = q('#sim-add-app-btn');
    if (addAppBtn) {
      addAppBtn.addEventListener('click', function () {
        const sel = q('#sim-add-app-sel');
        const val = sel ? sel.value : '';
        const cur = state.profiles[state.selectedProfile];
        if (val && cur && !cur.targets.some(function (t) { return t.id === val; })) {
          cur.targets.push({ kind: 'process', id: val, label: val });
          state.statusMsg = "Added app '" + val + "' to " + state.selectedProfile + ' profile.';
          renderViewport();
        }
      });
    }
    const addSvcBtn = q('#sim-add-svc-btn');
    if (addSvcBtn) {
      addSvcBtn.addEventListener('click', function () {
        const sel = q('#sim-add-svc-sel');
        const val = sel ? sel.value : '';
        const cur = state.profiles[state.selectedProfile];
        if (val && cur && !cur.targets.some(function (t) { return t.id === val; })) {
          cur.targets.push({ kind: 'service', id: val, label: val });
          state.statusMsg = "Added systemd --user service '" + val + "' to " + state.selectedProfile + ' profile.';
          renderViewport();
        }
      });
    }

    // Processes tab sorting + right-click context menu
    modalEl.querySelectorAll('[data-sort-col]').forEach(function (th) {
      th.addEventListener('click', function () {
        const col = th.getAttribute('data-sort-col');
        if (state.sortCol === col) {
          state.sortDesc = !state.sortDesc;
        } else {
          state.sortCol = col;
          state.sortDesc = true; // First click Highest->Lowest, second click Lowest->Highest!
        }
        state.statusMsg = 'Sorted Processes by ' + th.textContent.replace(/[▼▲]/g, '').trim() + ' (' + (state.sortDesc ? 'Highest to Lowest' : 'Lowest to Highest') + ').';
        renderViewport();
      });
    });
    const flipSortBtn = q('#sim-flip-sort');
    if (flipSortBtn) {
      flipSortBtn.addEventListener('click', function () {
        state.sortDesc = !state.sortDesc;
        renderViewport();
      });
    }
    const procSearch = q('#sim-proc-search');
    if (procSearch) {
      procSearch.addEventListener('input', function (e) {
        state.procSearch = e.target.value;
        const pos = e.target.selectionStart;
        renderViewport();
        const again = q('#sim-proc-search');
        if (again) {
          again.focus();
          again.setSelectionRange(pos, pos);
        }
      });
    }
    const procFlt = q('#sim-proc-filter');
    if (procFlt) {
      procFlt.addEventListener('change', function (e) {
        state.procFilter = e.target.value;
        renderViewport();
      });
    }
    modalEl.querySelectorAll('tr[data-pid]').forEach(function (tr) {
      const pid = Number(tr.getAttribute('data-pid'));
      tr.addEventListener('click', function (ev) {
        if (ev.target.closest('[data-row-menu]')) return;
        state.selectedPid = pid;
        renderViewport();
      });
      tr.addEventListener('contextmenu', function (ev) {
        ev.preventDefault();
        state.selectedPid = pid;
        const proc = state.processes.find(function (p) { return p.pid === pid; });
        if (proc) openProcessContextMenu(proc, ev.clientX, ev.clientY);
      });
    });
    modalEl.querySelectorAll('[data-row-menu]').forEach(function (btn) {
      btn.addEventListener('click', function (ev) {
        ev.stopPropagation();
        const pid = Number(btn.getAttribute('data-row-menu'));
        state.selectedPid = pid;
        const proc = state.processes.find(function (p) { return p.pid === pid; });
        const rect = btn.getBoundingClientRect();
        if (proc) openProcessContextMenu(proc, rect.left, rect.bottom + 4);
      });
    });
    const inspProf = q('#sim-insp-prof');
    if (inspProf) {
      inspProf.addEventListener('click', function (ev) {
        ev.stopPropagation();
        const proc = state.processes.find(function (p) { return p.pid === state.selectedPid; });
        const rect = inspProf.getBoundingClientRect();
        if (proc) openProcessContextMenu(proc, rect.left, rect.top - 10);
      });
    }
    const inspFrz = q('#sim-insp-freeze');
    if (inspFrz) {
      inspFrz.addEventListener('click', function () {
        const proc = state.processes.find(function (p) { return p.pid === state.selectedPid; });
        if (!proc || proc.protected) return;
        if (proc.status === 'stopped') {
          proc.status = 'sleeping';
          proc.cpu = proc._origCpu || 4.0;
        } else {
          proc._origCpu = proc.cpu || 4.0;
          proc.cpu = 0.0;
          proc.status = 'stopped';
        }
        renderViewport();
      });
    }
    const inspKill = q('#sim-insp-kill');
    if (inspKill) {
      inspKill.addEventListener('click', function () {
        const proc = state.processes.find(function (p) { return p.pid === state.selectedPid; });
        if (!proc || proc.protected) return;
        state.processes = state.processes.filter(function (p) { return p.pid !== proc.pid; });
        state.statusMsg = "Terminated simulated process '" + proc.name + "' (PID " + proc.pid + ').';
        renderViewport();
      });
    }

    // Deep Diagnostics events
    const diagFlt = q('#sim-diag-filter');
    if (diagFlt) {
      diagFlt.addEventListener('change', function (e) {
        state.diagFilter = e.target.value;
        renderViewport();
      });
    }
    const toggleFault = q('#sim-toggle-fault');
    if (toggleFault) {
      toggleFault.addEventListener('click', function () {
        if (rig().faultMode) {
          state.rigKey = 'rtx3070';
          state.faultInjected = false;
        } else {
          state.faultInjected = !state.faultInjected;
        }
        state.statusMsg = (rig().faultMode || state.faultInjected)
          ? 'Injected simulated 0-RPM fan failure, high CPU thermal throttling & failed systemd services!'
          : 'Cleared simulated hardware faults — all subsystems restored to healthy.';
        renderViewport();
      });
    }
    const diagAskAi = q('#sim-diag-ask-ai');
    if (diagAskAi) {
      diagAskAi.addEventListener('click', function () {
        state.tab = 'ai';
        simulateAiReply('Explain Diagnostic Findings and give me step-by-step fixes');
      });
    }

    // Local AI & Hugging Face Hub events
    modalEl.querySelectorAll('[data-ai-quick]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        simulateAiReply(btn.getAttribute('data-ai-quick'));
      });
    });
    const aiSend = q('#sim-ai-send');
    const aiInput = q('#sim-ai-input');
    if (aiSend && aiInput) {
      const submitAi = function () {
        const val = aiInput.value.trim();
        if (val) simulateAiReply(val);
      };
      aiSend.addEventListener('click', submitAi);
      aiInput.addEventListener('keydown', function (ev) {
        if (ev.key === 'Enter') submitAi();
      });
    }
    const hfSearch = q('#sim-hf-search');
    if (hfSearch) {
      hfSearch.addEventListener('input', function (e) {
        state.hfQuery = e.target.value;
        const pos = e.target.selectionStart;
        renderViewport();
        const again = q('#sim-hf-search');
        if (again) {
          again.focus();
          again.setSelectionRange(pos, pos);
        }
      });
    }
    modalEl.querySelectorAll('[data-pull-hf]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        const tag = btn.getAttribute('data-pull-hf');
        const gb = Number(btn.getAttribute('data-pull-gb') || 4.0);
        if (state.installedModels.some(function (m) { return m.name === tag; })) {
          state.activeModel = tag;
          state.statusMsg = "Activated pretend local model '" + tag + "'.";
          renderViewport();
        } else {
          startFakeModelPull(tag, gb);
        }
      });
    });
    const catchBtn = q('#sim-catch-gguf');
    if (catchBtn) {
      catchBtn.addEventListener('click', function () {
        state.caughtGguf = 'Mistral-Small-24B-Instruct-Q4_K_M.gguf (4.3 GiB)';
        state.statusMsg = '~/Downloads watcher automatically caught Mistral-Small-24B-Instruct-Q4_K_M.gguf!';
        renderViewport();
      });
    }
    const importCaught = q('#sim-import-caught');
    if (importCaught) {
      importCaught.addEventListener('click', function () {
        state.caughtGguf = null;
        startFakeModelPull('mistral-small-caught:q4_k_m', 4.3);
      });
    }

    // Floating HUD controls & drag
    const hudEl = q('#sim-floating-hud');
    if (hudEl) {
      attachHudDrag(hudEl, q('#sim-viewport'));
      const opSlider = q('#sim-hud-opacity');
      if (opSlider) {
        opSlider.addEventListener('input', function (e) {
          state.hudOpacity = Number(e.target.value);
          renderViewport();
        });
      }
      hudEl.querySelectorAll('[data-hud-act]').forEach(function (btn) {
        btn.addEventListener('click', function () {
          const act = btn.getAttribute('data-hud-act');
          if (act === 'close') {
            state.hudOpen = false;
            state.hudOnly = false;
          } else if (act === 'mode') {
            state.hudCompact = !state.hudCompact;
            state.hudFullscreen = false;
          } else if (act === 'full') {
            state.hudFullscreen = !state.hudFullscreen;
            if (state.hudFullscreen) state.hudCompact = false;
          } else if (act === 'restore') {
            state.hudOnly = false;
          }
          renderViewport();
        });
      });
    }
  }

  function openSimulator(startTourIdx) {
    if (!modalEl) {
      modalEl = document.createElement('div');
      modalEl.className = 'sim-modal';
      modalEl.addEventListener('click', function (ev) {
        if (ev.target === modalEl) closeSimulator();
        else closeContextMenu();
      });
      document.body.appendChild(modalEl);
    }
    state.open = true;
    modalEl.classList.remove('hidden');
    document.body.style.overflow = 'hidden';
    if (typeof startTourIdx === 'number') {
      applyTourStep(startTourIdx);
    } else {
      renderViewport();
    }
    if (!tickTimer) {
      tickTimer = setInterval(stepTelemetry, 1100);
    }
  }

  function closeSimulator() {
    closeContextMenu();
    state.open = false;
    if (modalEl) modalEl.classList.add('hidden');
    document.body.style.overflow = '';
  }

  document.addEventListener('keydown', function (ev) {
    if (!state.open) return;
    if (ev.key === 'Escape') closeSimulator();
  });

  document.addEventListener('click', function () {
    closeContextMenu();
  });

  // Wire preview image & walkthrough launch buttons on main page
  document.querySelectorAll('[data-open-simulator]').forEach(function (el) {
    el.addEventListener('click', function () {
      const stepAttr = el.getAttribute('data-tour-step');
      openSimulator(stepAttr !== null && stepAttr !== '' ? Number(stepAttr) : undefined);
    });
    el.addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter' || ev.key === ' ') {
        ev.preventDefault();
        openSimulator();
      }
    });
  });
})();
