#!/usr/bin/python3
"""Comprehensive simulation, fault-injection, anti-flicker, and CLI verification suite for DEV UTILITIES."""
from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6 import sip
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox, QWidget

import ai_engine
import telemetry_core
import telemetry_models
import utilities_hud
import utilities_pages
import utilities_ui
from test_utilities_ui import FIXTURE, sample


class DevUtilitiesSimulationSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")

    def pump(self, ms: int = 15) -> None:
        self.app.processEvents()
        QTest.qWait(ms)
        self.app.processEvents()

    def test_01_policy_zero_gold_and_zero_sentinel_modes(self) -> None:
        py_files = [
            "utilities_ui.py",
            "utilities_pages.py",
            "utilities_hud.py",
            "utilities_api.py",
            "telemetry_core.py",
            "telemetry_models.py",
            "ai_engine.py",
        ]
        forbidden_patterns = [
            re.compile(r"#d4af37", re.I),
            re.compile(r"Gaming\s+Mode", re.I),
            re.compile(r"Studio\s+Precision", re.I),
            re.compile(r"SentinelProfile", re.I),
        ]
        for fname in py_files:
            content = (HERE / fname).read_text(encoding="utf-8")
            for pat in forbidden_patterns:
                self.assertIsNone(
                    pat.search(content),
                    f"Forbidden pattern {pat.pattern!r} found in {fname}",
                )

    def test_02_live_hardware_collection_and_runtime_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_runtime = Path(tmp) / "runtime"
            with patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmp, "XDG_CONFIG_HOME": tmp}), \
                 patch.object(telemetry_models, "get_runtime_dir", return_value=tmp_runtime), \
                 patch.object(telemetry_core, "get_runtime_dir", return_value=tmp_runtime):
                mon = telemetry_core.SystemMonitor()
                snap1 = mon.collect_snapshot()
                time.sleep(0.15)
                snap2 = mon.collect_snapshot()
                procs = mon.collect_processes()

                self.assertGreater(snap2.cpu.logical_cores, 0)
                self.assertEqual(len(snap2.cpu.per_core), snap2.cpu.logical_cores)
                self.assertIsNotNone(snap2.memory)
                self.assertGreater(snap2.memory.total_bytes, 0)
                self.assertGreater(len(procs), 10)

                ok = telemetry_core.write_live_telemetry_cache(
                    snap2,
                    (),
                    extra={"power_profile": "performance"},
                )
                self.assertTrue(ok)
                cached = telemetry_core.read_live_telemetry_cache(max_age_seconds=10.0)
                self.assertIsNotNone(cached)
                self.assertEqual(cached["power_profile"], "performance")
                cache_file = tmp_runtime / "telemetry.json"
                self.assertEqual(cache_file.stat().st_mode & 0o777, 0o600)

    def test_03_all_ten_tabs_simulation_interactions_and_anti_flicker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.dict(
                os.environ,
                {
                    "XDG_RUNTIME_DIR": tmp,
                    "XDG_CONFIG_HOME": tmp,
                    "XDG_CACHE_HOME": tmp,
                },
            ):
                controller = root / "fixture.py"
                controller.write_text(FIXTURE, encoding="utf-8")
                state_path = root / "state.json"
                state_path.write_text(json.dumps(sample()), encoding="utf-8")
                pref_path = root / "profiles.json"

                win = utilities_ui.Utilities(controller, pref_path, False)
                win.resize(1240, 840)
                win.show()
                win.refresh()
                until = time.monotonic() + 5.0
                while win.poll_job is not None and time.monotonic() < until:
                    self.pump(15)
                self.assertTrue(win.capable)
                self.assertEqual(win.stack.count(), 10)

                mon = telemetry_core.SystemMonitor()
                base_snap = mon.collect_snapshot()
                base_procs = mon.collect_processes()
                win.ingest_telemetry(base_snap, base_procs)
                self.pump(20)

                # Anti-flicker invariant across all 10 tabs over 8 mutating telemetry ticks
                for tab_idx in range(10):
                    win.page(tab_idx)
                    self.pump(20)
                    page_widget = win.stack.widget(tab_idx)
                    # Record widget identities after initial population
                    win.ingest_telemetry(base_snap, base_procs)
                    self.pump(10)
                    ids_before = {sip.unwrapinstance(w) for w in page_widget.findChildren(QWidget)}

                    for step in range(8):
                        mut_cpu = dataclasses.replace(
                            base_snap.cpu,
                            percent=float((15 + step * 9) % 100),
                            temperature_c=52.0 + step * 1.5,
                        )
                        mut_snap = dataclasses.replace(
                            base_snap,
                            timestamp=base_snap.timestamp + step + 1,
                            cpu=mut_cpu,
                        )
                        win.ingest_telemetry(mut_snap, base_procs if step % 2 == 0 else None)
                        self.pump(5)

                    ids_after = {sip.unwrapinstance(w) for w in page_widget.findChildren(QWidget)}
                    self.assertEqual(
                        ids_before,
                        ids_after,
                        f"Widget churn/flicker detected on tab index {tab_idx} ({utilities_ui.TAB_SPECS[tab_idx][0]})",
                    )
                    pix = win.grab()
                    self.assertFalse(pix.isNull())

                # Test NetworkTab connection filter interaction
                win.page(6)
                self.pump(15)
                win.network_tab.conn_filter.setText("127.0.0.1")
                self.pump(10)
                win.network_tab.conn_filter.clear()
                self.pump(10)

                # Test ProcessesTab search, filter, sort, tree view, inspector, and self-termination guard
                win.page(7)
                self.pump(15)
                self.assertGreater(win.processes_tab.table.rowCount(), 5)
                win.processes_tab.tree_check.setChecked(True)
                self.pump(15)
                self.assertGreater(win.processes_tab.table.rowCount(), 5)
                win.processes_tab.tree_check.setChecked(False)
                for s_idx in range(win.processes_tab.sort_combo.count()):
                    win.processes_tab.sort_combo.setCurrentIndex(s_idx)
                    self.pump(5)
                for f_idx in range(win.processes_tab.filter_combo.count()):
                    win.processes_tab.filter_combo.setCurrentIndex(f_idx)
                    self.pump(5)
                win.processes_tab.filter_combo.setCurrentIndex(0)
                win.processes_tab.search_edit.setText("python")
                self.pump(10)
                if win.processes_tab.table.rowCount() > 0:
                    win.processes_tab.table.selectRow(0)
                    self.pump(10)
                win.processes_tab.search_edit.clear()
                term_self = win.terminate_process(os.getpid(), force=False)
                self.assertFalse(term_self.success)

                # Test AlertsDiagnosticsTab critical alert trigger -> header alert pill -> ack -> diagnostics export
                hot_cpu = dataclasses.replace(base_snap.cpu, temperature_c=96.5, throttling_active=True)
                hot_gpu = dataclasses.replace(base_snap.gpu, available=True, temperature_c=93.0, thermal_throttling=True)
                hot_snap = dataclasses.replace(base_snap, timestamp=base_snap.timestamp + 120, cpu=hot_cpu, gpu=hot_gpu)
                win.page(0)
                win.ingest_telemetry(hot_snap, None)
                self.pump(15)
                self.assertTrue(win.alert_btn.isVisible())
                self.assertIn("alert", win.alert_btn.text().lower())

                # Clicking header alert button jumps to Alerts & Diag (index 8)
                win.alert_btn.click()
                self.pump(15)
                self.assertEqual(win.stack.currentIndex(), 8)
                self.assertGreater(win.alerts_tab.alerts_table.rowCount(), 0)

                # Acknowledge all hides header alert button
                win.alerts_tab.btn_ack_all.click()
                self.pump(15)
                self.assertFalse(win.alert_btn.isVisible())

                # Save thresholds & run diagnostics + export .txt report
                win.alerts_tab.sp_cpu_warn.setValue(81.0)
                win.alerts_tab.btn_save_thresh.click()
                win.alerts_tab.btn_run_diag.click()
                self.pump(15)
                self.assertGreaterEqual(win.alerts_tab.diag_table.rowCount(), 7)

                export_txt = root / "diag_report.txt"
                with patch.object(QFileDialog, "getSaveFileName", return_value=(str(export_txt), "Text Files (*.txt)")), \
                     patch.object(QMessageBox, "information", return_value=QMessageBox.StandardButton.Ok):
                    win.alerts_tab.btn_export_diag.click()
                self.assertTrue(export_txt.is_file())
                report_body = export_txt.read_text(encoding="utf-8")
                self.assertIn("CPU", report_body)
                self.assertIn("Memory", report_body)

                # Test LocalAiTab status detection + mocked non-blocking Q&A + clean close
                win.page(9)
                deadline = time.monotonic() + 6.0
                while (
                    win.ai_tab._engine_worker is not None
                    and win.ai_tab._engine_worker.isRunning()
                    and time.monotonic() < deadline
                ):
                    self.pump(25)
                self.pump(25)

                fake_reply = ai_engine.OperationResult(
                    success=True,
                    message="CPU is at 52.0 °C and GPU is nominal with zero throttling.",
                )
                with patch.object(
                    win.ai_tab._get_assistant(),
                    "ask",
                    return_value=fake_reply,
                ):
                    win.ai_tab.question_edit.setText("How are my temperatures?")
                    win.ai_tab.btn_ask.click()
                    deadline = time.monotonic() + 4.0
                    while (
                        win.ai_tab._chat_worker is not None
                        and win.ai_tab._chat_worker.isRunning()
                        and time.monotonic() < deadline
                    ):
                        self.pump(20)
                    self.pump(20)
                self.assertIn("52.0 °C", win.ai_tab.transcript.toPlainText())
                self.assertTrue(win.ai_tab.btn_ask.isEnabled())

                # Test theme switch (DARK -> LIGHT -> DARK) across all tabs
                win.theme_btn.click()
                self.pump(20)
                self.assertTrue(win.light)
                for idx in range(10):
                    win.page(idx)
                    self.pump(5)
                win.theme_btn.click()
                self.pump(20)
                self.assertFalse(win.light)

                # Test HudOverlay toggle, Compact/Expanded modes, settings, anti-flicker, and close sync
                win.hud_btn.click()
                self.pump(20)
                self.assertIsNotNone(win.hud_overlay)
                self.assertTrue(win.hud_overlay.isVisible())
                self.assertTrue(win.hud_btn.isChecked())

                hud = win.hud_overlay
                hud_ids_compact = {sip.unwrapinstance(w) for w in hud.findChildren(QWidget)}
                for step in range(6):
                    win.ingest_telemetry(
                        dataclasses.replace(base_snap, timestamp=base_snap.timestamp + 200 + step),
                        None,
                    )
                    self.pump(5)
                self.assertEqual(hud_ids_compact, {sip.unwrapinstance(w) for w in hud.findChildren(QWidget)})

                # Switch HUD to Expanded mode and verify anti-flicker again
                hud.mode_btn.click()
                self.pump(15)
                hud_ids_expanded = {sip.unwrapinstance(w) for w in hud.findChildren(QWidget)}
                for step in range(6):
                    win.ingest_telemetry(
                        dataclasses.replace(base_snap, timestamp=base_snap.timestamp + 300 + step),
                        None,
                    )
                    self.pump(5)
                self.assertEqual(hud_ids_expanded, {sip.unwrapinstance(w) for w in hud.findChildren(QWidget)})

                # Open gear settings, change opacity, toggle metric
                hud.gear_btn.click()
                self.pump(10)
                hud.opacity_slider.setValue(80)
                self.pump(10)
                hud.close_btn.click()
                self.pump(15)
                self.assertFalse(hud.isVisible())
                self.assertFalse(win.hud_btn.isChecked())

                # Test degraded/headless snapshot fault injection (missing GPU, battery, drives, network, sensors)
                degraded_snap = telemetry_models.SystemSnapshot(
                    timestamp=time.time(),
                    cpu=telemetry_models.CpuMetrics(
                        percent=12.5,
                        per_core=tuple([12.5] * 8),
                        physical_cores=4,
                        logical_cores=8,
                        load_avg=(0.4, 0.3, 0.2),
                        model_name="Simulated CPU",
                    ),
                    memory=None,
                    swap=None,
                    disks=(),
                    disk_io=None,
                    gpu=telemetry_models.GpuMetrics(available=False, reason="No discrete GPU"),
                    network=None,
                    temperatures=(),
                    fans=(),
                    battery=telemetry_models.BatteryMetrics(available=False),
                    system=telemetry_models.SystemInfo(
                        hostname="HEADLESS-SIM",
                        os_name="Ubuntu Linux",
                        kernel="6.x",
                        architecture="x86_64",
                        python_version="3.14",
                        boot_time=time.time() - 3661.0,
                        uptime_seconds=3661.0,
                    ),
                    drives=(),
                )
                win.hud_btn.click()
                win.ingest_telemetry(degraded_snap, [])
                for idx in range(3, 10):
                    win.page(idx)
                    self.pump(10)

                # Trigger async status check right before closing to verify zero QThread crash on close
                win.ai_tab.refresh_engine_status(force=True)
                win.close()
                self.pump(30)
                self.assertFalse(win.isVisible())

    def test_04_cli_api_endpoints_and_shared_ollama_status(self) -> None:
        api_script = str(HERE / "utilities_api.py")
        for args in (
            ["telemetry"],
            ["processes", "--limit", "5"],
            ["diagnostics"],
            ["alerts"],
            ["ai-status"],
            ["ai-context", "--json"],
        ):
            proc = subprocess.run(
                ["/usr/bin/python3", "-IB", api_script, *args],
                capture_output=True,
                text=True,
                timeout=25,
                check=True,
            )
            payload = json.loads(proc.stdout)
            self.assertTrue(payload.get("ok"), f"Subcommand {args} returned not-ok: {payload}")

        proc_txt = subprocess.run(
            ["/usr/bin/python3", "-IB", api_script, "diagnostics", "--text"],
            capture_output=True,
            text=True,
            timeout=25,
            check=True,
        )
        self.assertIn("Overall", proc_txt.stdout)

    def test_05_standalone_hud_overlay_instantiation_and_worker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = telemetry_models.OverlayPreferencesStore(Path(tmp) / "overlay_preferences.json")
            hud = utilities_hud.HudOverlay(prefs_store=store, colors=utilities_ui.DARK)
            hud.show()
            mon = telemetry_core.SystemMonitor()
            hist = telemetry_core.TelemetryHistory(maxlen=30)
            snap = mon.collect_snapshot()
            hist.record(snap)
            hud.update_telemetry(snap, hist)
            self.pump(15)
            pix = hud.grab()
            self.assertFalse(pix.isNull())
            hud.close()
            self.pump(10)
            self.assertTrue((Path(tmp) / "overlay_preferences.json").is_file())

    def test_06_dev_nas_to_dev_brain_ssh_ai_routing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ai_engine.AiPreferencesStore(
                Path(tmp) / "ai_preferences.json",
                legacy_path=Path(tmp) / "none.json",
            )

            def fake_ssh_run(cmd, **kwargs):
                # Distinguish ssh proxy calls vs local commands
                if cmd and cmd[0] == "/usr/bin/ssh" and "dev-brain" in cmd:
                    env_in = json.loads(kwargs.get("input") or "{}")
                    if env_in.get("op") == "probe":
                        out = json.dumps(
                            {
                                "ok": True,
                                "version": "0.40.18",
                                "tags": {
                                    "models": [
                                        {
                                            "name": "gemma4:12b",
                                            "size": 8021618941,
                                            "details": {
                                                "parameter_size": "11.9B",
                                                "quantization_level": "Q4_K_M",
                                                "family": "gemma4",
                                            },
                                        },
                                        {
                                            "name": "qwen2.5-coder:14b",
                                            "size": 8988124298,
                                            "details": {
                                                "parameter_size": "14.8B",
                                                "quantization_level": "Q4_K_M",
                                                "family": "qwen2",
                                            },
                                        },
                                    ]
                                },
                                "ps": {"models": [{"name": "gemma4:12b"}]},
                                "gpu": "NVIDIA GeForce RTX 5080 Laptop GPU, 16303 MiB",
                            }
                        )
                        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")
                    if env_in.get("op") == "request" and env_in.get("path") == "/api/chat":
                        payload = env_in.get("payload") or {}
                        self.assertIs(payload.get("think"), False)
                        out = json.dumps(
                            {
                                "ok": True,
                                "data": {
                                    "message": {
                                        "role": "assistant",
                                        "content": "Answered on DEV-BRAIN RTX 5080 for DEV-NAS telemetry.",
                                    }
                                },
                            }
                        )
                        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")

            with patch.object(ai_engine, "is_brain_host", return_value=False), \
                 patch.object(ai_engine, "is_nas_host", return_value=True):
                mgr = ai_engine.AiEngineManager(prefs_store=store, subprocess_run=fake_ssh_run)
                self.assertEqual(mgr.effective_backend(), "dev-brain")
                st = mgr.detect_status(force=True)
                self.assertEqual(st.state, "ready")
                self.assertEqual(st.api_url, ai_engine.SSH_BRAIN_API_URL)
                self.assertEqual(mgr.preferences.default_model, "gemma4:12b")
                hw = mgr.assess_hardware(status=st)
                self.assertIn("DEV-BRAIN via SSH", hw.summary)

                assistant = ai_engine.LocalAiAssistant(mgr)
                ans = assistant.ask("Check NAS health", snapshot=None)
                self.assertTrue(ans.success)
                self.assertIn("DEV-BRAIN RTX 5080", ans.message)

    def test_07_universal_multi_vendor_internal_and_external_egpu(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pci_root = root / "pci"
            drm_root = root / "drm"
            pci_root.mkdir()
            drm_root.mkdir()

            # 1) Create simulated PCI topology:
            # - 0000:00:02.0 -> internal Intel iGPU
            # - 0000:01:00.0 -> internal NVIDIA RTX 3060 Laptop GPU (fixed)
            # - 0000:42:00.0 -> external Thunderbolt NVIDIA RTX 4070 eGPU (upstream bridge removable)
            igpu_real = root / "sys_devices" / "pci0000:00" / "0000:00:02.0"
            dgpu_real = root / "sys_devices" / "pci0000:00" / "0000:00:01.0" / "0000:01:00.0"
            tb_bridge = root / "sys_devices" / "pci0000:00" / "0000:00:07.0"
            egpu_real = tb_bridge / "0000:42:00.0"
            for d in (igpu_real, dgpu_real, egpu_real):
                d.mkdir(parents=True, exist_ok=True)
            (tb_bridge / "external_facing").write_text("1\n", encoding="utf-8")
            (egpu_real / "removable").write_text("removable\n", encoding="utf-8")

            # Note: is_pci_device_external checks cur.startswith('/sys/devices'), or thunderbolt in path.
            tb_egpu_real = root / "sys_devices" / "thunderbolt0" / "0000:42:00.0"
            tb_egpu_real.mkdir(parents=True, exist_ok=True)
            (pci_root / "0000:00:02.0").symlink_to(igpu_real)
            (pci_root / "0000:01:00.0").symlink_to(dgpu_real)
            (pci_root / "0000:42:00.0").symlink_to(tb_egpu_real)

            # Populate Intel iGPU card1 under drm_root
            c1 = drm_root / "card1"
            (c1 / "gt" / "gt0").mkdir(parents=True)
            (c1 / "device").symlink_to(igpu_real)
            (igpu_real / "vendor").write_text("0x8086\n", encoding="utf-8")
            (igpu_real / "uevent").write_text("DRIVER=i915\nPCI_SLOT_NAME=0000:00:02.0\n", encoding="utf-8")
            (c1 / "gt_act_freq_mhz").write_text("1150\n", encoding="utf-8")
            (c1 / "gt" / "gt0" / "rc6_residency_ms").write_text("1000\n", encoding="utf-8")

            # Connector entry card1-eDP-1 must be ignored
            (drm_root / "card1-eDP-1").mkdir()

            clock = [100.0]

            def fake_nv_run(cmd, **kwargs):
                exe = os.path.basename(cmd[0]) if cmd else ""
                if exe == "lspci":
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        stdout="00:02.0 VGA compatible controller: Intel Corporation Iris Xe Graphics (rev 01)\n",
                        stderr="",
                    )
                if exe == "nvidia-smi":
                    joined = " ".join(cmd)
                    if "--query-gpu=" in joined:
                        csv_out = (
                            "NVIDIA GeForce RTX 3060 Laptop GPU, 570.86, P8, 00000000:01:00.0, 5, 2, 310, 6144, 46, 14.2, 95.0, 95.0, 420, 810, 0, 8.6\n"
                            "NVIDIA GeForce RTX 4070, 570.86, P0, 00000000:42:00.0, 72, 41, 6400, 12288, 61, 168.5, 200.0, 200.0, 2475, 10501, 48, 8.9\n"
                        )
                        return subprocess.CompletedProcess(cmd, 0, stdout=csv_out, stderr="")
                    if "-q" in cmd and "-x" in cmd:
                        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
                    if "--query-compute-apps" in joined:
                        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
                    return subprocess.CompletedProcess(cmd, 0, stdout="CUDA Version: 12.8\n", stderr="")
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")

            mon = telemetry_core.SystemMonitor(
                subprocess_run=fake_nv_run,
                which_fn=lambda name: f"/usr/bin/{name}" if name in ("nvidia-smi", "lspci") else None,
                monotonic_fn=lambda: clock[0],
            )
            mon._drm_sysfs_root = str(drm_root)
            mon._pci_sysfs_root = str(pci_root)
            mon._prime_drm_gpu_counters()
            clock[0] = 101.0
            (c1 / "gt" / "gt0" / "rc6_residency_ms").write_text("1750\n", encoding="utf-8")  # 750ms idle out of 1000ms => 25% busy

            gpu_egpu = mon.collect_gpu()
            self.assertTrue(gpu_egpu.available)
            self.assertEqual(gpu_egpu.name, "NVIDIA GeForce RTX 4070")
            self.assertEqual(gpu_egpu.vendor, "nvidia")
            self.assertEqual(gpu_egpu.form_factor, "External eGPU")
            self.assertEqual(len(gpu_egpu.secondary_gpus), 2)
            self.assertTrue(any("RTX 3060" in s for s in gpu_egpu.secondary_gpus))
            self.assertTrue(any("Iris Xe" in s for s in gpu_egpu.secondary_gpus))

            # 2) Hot-unplug eGPU & disable NVIDIA -> automatic fallback to Intel Iris Xe iGPU with 35% RC6 utilization
            def fake_no_nv_run(cmd, **kwargs):
                exe = os.path.basename(cmd[0]) if cmd else ""
                if exe == "nvidia-smi":
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="No devices were found\n")
                return fake_nv_run(cmd, **kwargs)

            mon_igpu = telemetry_core.SystemMonitor(
                subprocess_run=fake_no_nv_run,
                which_fn=lambda name: "/usr/bin/lspci" if name == "lspci" else None,
                monotonic_fn=lambda: clock[0],
            )
            mon_igpu._drm_sysfs_root = str(drm_root)
            mon_igpu._pci_sysfs_root = str(pci_root)
            (c1 / "gt" / "gt0" / "rc6_residency_ms").write_text("2000\n", encoding="utf-8")
            mon_igpu._prime_drm_gpu_counters()
            clock[0] = 102.0
            (c1 / "gt" / "gt0" / "rc6_residency_ms").write_text("2650\n", encoding="utf-8")  # 650ms idle / 1000ms => 35% busy

            gpu_intel = mon_igpu.collect_gpu(
                temperatures=(
                    telemetry_models.TemperatureReading(
                        group="coretemp",
                        label="Package id 0",
                        current_c=49.0,
                        category="CPU",
                    ),
                )
            )
            self.assertTrue(gpu_intel.available)
            self.assertEqual(gpu_intel.vendor, "intel")
            self.assertEqual(gpu_intel.form_factor, "Integrated GPU")
            self.assertAlmostEqual(gpu_intel.utilization_percent or 0.0, 35.0, places=1)
            self.assertEqual(gpu_intel.clock_graphics_mhz, 1150.0)
            self.assertEqual(gpu_intel.temperature_c, 49.0)
            self.assertIsNone(gpu_intel.memory_total_mb)

            # 3) Simulate AMD Radeon RX 7800 XT discrete GPU via amdgpu DRM sysfs
            amd_real = root / "sys_devices" / "pci0000:00" / "0000:03:00.0"
            (amd_real / "hwmon" / "hwmon4").mkdir(parents=True)
            (pci_root / "0000:03:00.0").symlink_to(amd_real)
            c0 = drm_root / "card0"
            c0.mkdir()
            (c0 / "device").symlink_to(amd_real)
            (amd_real / "vendor").write_text("0x1002\n", encoding="utf-8")
            (amd_real / "uevent").write_text("DRIVER=amdgpu\nPCI_SLOT_NAME=0000:03:00.0\n", encoding="utf-8")
            (amd_real / "gpu_busy_percent").write_text("64\n", encoding="utf-8")
            (amd_real / "mem_info_vram_total").write_text(str(16 * 1024 ** 3) + "\n", encoding="utf-8")
            (amd_real / "mem_info_vram_used").write_text(str(4 * 1024 ** 3) + "\n", encoding="utf-8")
            (amd_real / "power_dpm_force_performance_level").write_text("auto\n", encoding="utf-8")
            hw4 = amd_real / "hwmon" / "hwmon4"
            (hw4 / "temp1_input").write_text("58000\n", encoding="utf-8")
            (hw4 / "power1_average").write_text("142500000\n", encoding="utf-8")
            (hw4 / "power1_cap").write_text("263000000\n", encoding="utf-8")
            (hw4 / "freq1_input").write_text("2430000000\n", encoding="utf-8")
            (hw4 / "freq2_input").write_text("1218000000\n", encoding="utf-8")
            (hw4 / "pwm1").write_text("128\n", encoding="utf-8")

            def fake_amd_lspci(cmd, **kwargs):
                if "-s" in cmd and "03:00.0" in cmd:
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        stdout="03:00.0 VGA compatible controller: Advanced Micro Devices, Inc. [AMD/ATI] Navi 32 [Radeon RX 7800 XT] (rev c8)\n",
                        stderr="",
                    )
                return fake_no_nv_run(cmd, **kwargs)

            mon_amd = telemetry_core.SystemMonitor(
                subprocess_run=fake_amd_lspci,
                which_fn=lambda name: "/usr/bin/lspci" if name == "lspci" else None,
                monotonic_fn=lambda: clock[0],
            )
            mon_amd._drm_sysfs_root = str(drm_root)
            mon_amd._pci_sysfs_root = str(pci_root)
            gpu_amd = mon_amd.collect_gpu()
            self.assertTrue(gpu_amd.available)
            self.assertEqual(gpu_amd.vendor, "amd")
            self.assertEqual(gpu_amd.form_factor, "Discrete GPU")
            self.assertIn("Radeon RX 7800 XT", gpu_amd.name or "")
            self.assertEqual(gpu_amd.utilization_percent, 64.0)
            self.assertEqual(gpu_amd.memory_total_mb, 16384.0)
            self.assertEqual(gpu_amd.memory_used_mb, 4096.0)
            self.assertEqual(gpu_amd.temperature_c, 58.0)
            self.assertEqual(gpu_amd.power_draw_watts, 142.5)
            self.assertEqual(gpu_amd.clock_graphics_mhz, 2430.0)
            self.assertEqual(len(gpu_amd.secondary_gpus), 1)

            hw_amd = ai_engine.assess_hardware(
                ram_total_gb=32.0,
                ram_available_gb=24.0,
                disk_free_gb=100.0,
                cpu_arch="x86_64",
                gpu_name=gpu_amd.name,
                gpu_vendor=gpu_amd.vendor,
                gpu_vram_gb=(gpu_amd.memory_total_mb or 0.0) / 1024.0,
                gpu_available=True,
            )
            self.assertTrue(hw_amd.gpu_ollama_compatible)
            self.assertIn("AMD ROCm", hw_amd.execution_mode)

            # 4) Verify Portable Mode privacy & 6 GB RTX 3060 VRAM-fitting model auto-selection
            with patch.dict(os.environ, {"DEV_UTILITIES_PORTABLE": "1"}):
                self.assertFalse(ai_engine.has_fleet_brain_ssh())
                self.assertFalse(ai_engine.is_nas_host("devnas-pc"))
            models_3060 = (
                ai_engine.InstalledModel(name="gemma4:12b", size_bytes=int(8.1 * 1024 ** 3)),
                ai_engine.InstalledModel(name="gemma3:4b", size_bytes=int(3.3 * 1024 ** 3)),
            )
            picked = ai_engine._select_best_installed_model(models_3060, max_vram_bytes=6 * 1024 ** 3)
            self.assertEqual(picked, "gemma3:4b")

    def test_08_adaptive_intervals_task_llm_recommender_and_hf_gguf(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.dict(
                os.environ,
                {
                    "XDG_RUNTIME_DIR": tmp,
                    "XDG_CONFIG_HOME": tmp,
                    "XDG_CACHE_HOME": tmp,
                },
            ):
                controller = root / "fixture.py"
                controller.write_text(FIXTURE, encoding="utf-8")
                (root / "state.json").write_text(json.dumps(sample()), encoding="utf-8")
                win = utilities_ui.Utilities(controller, root / "profiles.json", False)
                win.show()
                self.pump(15)

                # 1) Verify Auto interval transitions: Main open (1.0s) -> HUD Only (3.5s Eco) -> HUD Fullscreen (1.0s) -> Restore Main (1.0s)
                self.assertEqual(win._active_interval_s, 1.0)
                win.enter_hud_only()
                self.pump(20)
                self.assertTrue(win._hud_only_mode)
                self.assertIsNotNone(win.hud_overlay)
                self.assertTrue(win.hud_overlay.isVisible())
                self.assertEqual(win._active_interval_s, 3.5)
                self.assertTrue(win.hud_overlay.open_app_btn.isVisible())

                # Fullscreen HUD speeds up to 1.0s automatically
                win.hud_overlay.full_btn.click()
                self.pump(15)
                self.assertTrue(win.hud_overlay.is_expanded_fullscreen())
                self.assertEqual(win._active_interval_s, 1.0)

                # Un-fullscreen HUD returns to 3.5s Eco while main window is hidden
                win.hud_overlay.full_btn.click()
                self.pump(15)
                self.assertFalse(win.hud_overlay.is_expanded_fullscreen())
                self.assertEqual(win._active_interval_s, 3.5)

                # Clicking '↗ App' on HUD restores main window and returns to 1.0s Live
                win.hud_overlay.open_app_btn.click()
                self.pump(15)
                self.assertFalse(win._hud_only_mode)
                self.assertEqual(win._active_interval_s, 1.0)

                # 2) Verify rgba opacity styling updates dynamically from 95% down to 40%
                hud = win.hud_overlay
                hud.opacity_slider.setValue(95)
                self.pump(10)
                self.assertIn(", 242)", hud.panel.styleSheet())
                hud.opacity_slider.setValue(40)
                self.pump(10)
                self.assertIn(", 102)", hud.panel.styleSheet())

                # 3) Task-based LLM recommender prioritizes installed local model FIRST & suggests HF/Ollama models
                fake_status = ai_engine.EngineStatus(
                    state="ready",
                    installed=True,
                    binary_path="/usr/local/bin/ollama",
                    version="0.40.18",
                    installed_models=(
                        ai_engine.InstalledModel(name="gemma3:4b", size_bytes=int(3.3 * 1024 ** 3)),
                    ),
                )
                fake_hw = ai_engine.assess_hardware(
                    ram_total_gb=16.0,
                    ram_available_gb=12.0,
                    disk_free_gb=80.0,
                    cpu_arch="x86_64",
                    gpu_name="NVIDIA GeForce RTX 3070",
                    gpu_vendor="nvidia",
                    gpu_vram_gb=8.0,
                    gpu_available=True,
                )
                rec = ai_engine.recommend_models_for_task(
                    "Diagnose my hardware temperatures and GPU throttling",
                    status=fake_status,
                    hw=fake_hw,
                )
                self.assertEqual(rec.task_key, "diagnostics")
                self.assertEqual(rec.best_local_model, "gemma3:4b")
                self.assertTrue(rec.suggestions[0].already_installed)
                self.assertTrue(any(s.source == "Hugging Face GGUF" for s in rec.suggestions))
                self.assertTrue(any(s.source == "Ollama Library" for s in rec.suggestions))

                # 4) Verify Hugging Face GGUF search parser + ~/Downloads .gguf catcher
                fake_hf_json = json.dumps(
                    [
                        {
                            "id": "Qwen/Qwen2.5-Coder-7B-Instruct-GGUF",
                            "downloads": 920000,
                            "likes": 410,
                            "tags": ["gguf", "text-generation"],
                        }
                    ]
                ).encode("utf-8")

                class _FakeResp:
                    def __enter__(self):
                        return self

                    def __exit__(self, *a):
                        return False

                    def read(self):
                        return fake_hf_json

                hf_res = ai_engine.search_huggingface_gguf(
                    "qwen2.5-coder",
                    hw=fake_hw,
                    urlopen_fn=lambda req, timeout=7.0: _FakeResp(),
                )
                self.assertEqual(len(hf_res), 1)
                self.assertEqual(hf_res[0].ollama_tag, "hf.co/Qwen/Qwen2.5-Coder-7B-Instruct-GGUF")
                self.assertIn("VRAM", hf_res[0].fit_label)

                dl_dir = root / "Downloads"
                dl_dir.mkdir()
                fake_gguf = dl_dir / "test-model-q4_k_m.gguf"
                fake_gguf.write_bytes(b"GGUF" + b"\0" * (16 * 1024 * 1024))
                caught = ai_engine.scan_downloads_for_gguf(dl_dir)
                self.assertEqual(caught, (fake_gguf,))

                win.close()
                self.pump(20)

    def test_09_process_header_sort_freeze_profiles_and_deep_diagnostics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.dict(
                os.environ,
                {"XDG_CONFIG_HOME": tmp, "XDG_RUNTIME_DIR": tmp, "DEV_UTILITIES_CONFIG_DIR": tmp},
            ):
                win = utilities_ui.Utilities(settings=root / "profiles.json", auto=False)
                win.resize(1120, 620)
                win.show()
                self.pump(30)

                # 1) Verify Processes screen fit (bottom power bar auto-hidden on Processes tab)
                win.page(7)
                self.pump(20)
                self.assertTrue(win.bar.isHidden())
                self.assertTrue(win.processes_tab.btn_sigterm.isVisible())
                self.assertTrue(win.processes_tab.btn_add_profile.isVisible())

                # 2) Verify clickable category header sorting (Highest->Lowest then Lowest->Highest)
                p_low = telemetry_models.ProcessInfo(
                    pid=101, ppid=1, name="alpha_app", username="user", status="sleeping",
                    cpu_percent=4.0, memory_percent=1.2, memory_rss_bytes=40 * 1024 * 1024,
                    num_threads=2, cmdline="alpha_app", io_read_bytes_per_sec=100.0,
                    io_write_bytes_per_sec=5000.0, net_connections=1, high_resource=False,
                    unresponsive=False, unresponsive_reason=None,
                )
                p_high = telemetry_models.ProcessInfo(
                    pid=505, ppid=1, name="zeta_render", username="user", status="running",
                    cpu_percent=78.5, memory_percent=14.0, memory_rss_bytes=950 * 1024 * 1024,
                    num_threads=12, cmdline="zeta_render --4k", io_read_bytes_per_sec=800000.0,
                    io_write_bytes_per_sec=200.0, net_connections=9, high_resource=True,
                    unresponsive=False, unresponsive_reason=None,
                )
                p_mid = telemetry_models.ProcessInfo(
                    pid=250, ppid=1, name="mid_worker", username="user", status="zombie",
                    cpu_percent=18.0, memory_percent=5.0, memory_rss_bytes=210 * 1024 * 1024,
                    num_threads=4, cmdline="mid_worker", io_read_bytes_per_sec=4500.0,
                    io_write_bytes_per_sec=900.0, net_connections=4, high_resource=False,
                    unresponsive=True, unresponsive_reason="Zombie process (defunct)",
                )
                ptab = win.processes_tab
                ptab.update_data([p_low, p_high, p_mid])

                # Default CPU % descending: 505 -> 250 -> 101
                self.assertEqual(ptab.table.item(0, 0).text(), "505")
                self.assertEqual(ptab.table.item(2, 0).text(), "101")

                # Click CPU % (col 4) again -> flips Lowest to Highest: 101 -> 250 -> 505
                ptab._on_header_clicked(4)
                self.assertEqual(ptab.table.item(0, 0).text(), "101")
                self.assertEqual(ptab.table.item(2, 0).text(), "505")

                # Click Write/s (col 8) once -> Highest to Lowest: p_low (5000) -> p_mid (900) -> p_high (200)
                ptab._on_header_clicked(8)
                self.assertEqual(ptab.table.item(0, 0).text(), "101")
                self.assertEqual(ptab.table.item(2, 0).text(), "505")
                # Click Write/s (col 8) again -> Lowest to Highest: p_high (200) -> p_mid (900) -> p_low (5000)
                ptab._on_header_clicked(8)
                self.assertEqual(ptab.table.item(0, 0).text(), "505")
                self.assertEqual(ptab.table.item(2, 0).text(), "101")

                # 3) Verify Studio / Gamer / Developer Freeze Profiles + process & service management + live SIGSTOP/SIGCONT
                mgr = win.freeze_manager
                prof_names = [p.name for p in mgr.list_profiles()]
                self.assertEqual(prof_names[:3], ["Studio", "Gamer", "Developer"])

                # Protected infrastructure must be blocked from freezing
                ok_bad, _ = mgr.add_target("Gamer", "process", "plasmashell")
                self.assertFalse(ok_bad)
                ok_bad_svc, _ = mgr.add_target("Studio", "service", "pipewire.service")
                self.assertFalse(ok_bad_svc)

                # Add process via right-click helper & add/remove user service
                ptab._add_proc_to_profile("Studio", p_high)
                self.assertIn("Studio", mgr.profiles_containing_process("zeta_render"))
                ok_svc, _ = mgr.add_target("Studio", "service", "custom-indexer.service", "Custom Indexer")
                self.assertTrue(ok_svc)
                ok_rem, _ = mgr.remove_target("Studio", "service", "custom-indexer.service")
                self.assertTrue(ok_rem)

                # Test real SIGSTOP / SIGCONT cycle on a disposable sleep child process
                import subprocess as _sp
                child = _sp.Popen(["/bin/sleep", "30"])
                try:
                    child_name = telemetry_core.psutil.Process(child.pid).name()
                    ok_new, _ = mgr.create_profile("BenchFreeze")
                    self.assertTrue(ok_new)
                    ok_t, _ = mgr.add_target("BenchFreeze", "process", child_name)
                    self.assertTrue(ok_t)
                    ok_act, _ = mgr.activate_profile("BenchFreeze")
                    self.assertTrue(ok_act)
                    self.assertEqual(mgr.active_session_summary()["active_profile"], "BenchFreeze")
                    self.assertGreaterEqual(mgr.active_session_summary()["total_frozen"], 1)
                    self.assertEqual(telemetry_core.psutil.Process(child.pid).status().lower(), "stopped")
                    ok_deact, _ = mgr.deactivate_all()
                    self.assertTrue(ok_deact)
                    self.assertNotEqual(telemetry_core.psutil.Process(child.pid).status().lower(), "stopped")
                finally:
                    child.terminate()
                    child.wait(timeout=3)

                # 4) Verify Deep Hardware, Fan, Thermal & Service Failure-Risk / Improvement Analyzer
                hot_snap = telemetry_core.SystemMonitor().collect_snapshot()
                hot_fan = telemetry_models.FanReading(group="asus", label="CPU Fan", rpm=0, hardware_label="Chassis")
                hot_cpu = dataclasses.replace(hot_snap.cpu, temperature_c=88.0, percent=12.0, throttling_active=True)
                failing_drv = telemetry_models.StorageDriveHealth(
                    name="nvme9n1", device="/dev/nvme9n1", model="Test NVMe", transport="NVME", media_type="SSD",
                    size_bytes=500 * 1024 ** 3, smart_supported=True, smart_passed=False,
                    temperature_c=74.0, wear_percent=93.0, available_spare_percent=12.0,
                    power_on_hours=9000, media_errors=4,
                )
                risk_snap = dataclasses.replace(hot_snap, cpu=hot_cpu, fans=(hot_fan,), drives=(failing_drv,))

                def fake_systemctl_failed(cmd, **kw):
                    class _R:
                        returncode = 0
                        stdout = "broken-backup.service loaded failed failed Nightly Backup\n" if "--user" not in cmd else ""
                        stderr = ""
                    return _R()

                analysis = telemetry_core.analyze_system_health_and_improvements(
                    risk_snap,
                    processes=[p_low, p_high, p_mid],
                    subprocess_run=fake_systemctl_failed,
                )
                self.assertEqual(analysis.overall_verdict, "FAILURE RISK DETECTED")
                self.assertGreaterEqual(analysis.fail_risk_count, 3)
                cats = {f.category for f in analysis.findings}
                self.assertIn("Services & Processes", cats)
                self.assertIn("Cooling & Fans", cats)
                self.assertIn("Thermals", cats)
                self.assertIn("Storage & SMART", cats)

                win.page(8)
                win.alerts_tab._render_deep_analysis(analysis)
                self.pump(20)
                self.assertGreaterEqual(win.alerts_tab.deep_table.rowCount(), 4)

                win.close()
                self.pump(20)


if __name__ == "__main__":
    unittest.main(verbosity=2)
