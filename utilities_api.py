#!/usr/bin/python3
"""CLI and cross-application JSON/text API bridge for DEV UTILITIES.

Allows DEV AI (`dev-ask`), DEV-PULSE, DEV-DASH, scripts, and terminal users to
query live hardware telemetry, SMART/NVMe health, network/sockets/gateway RTT,
processes, alerts, diagnostics, and grounded local Ollama AI telemetry Q&A.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import sys
import time

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import ai_engine
import telemetry_core
import telemetry_models
import utilityctl


def _collect_live_bundle(use_cache: bool = True) -> tuple[telemetry_models.SystemSnapshot, list[telemetry_models.ProcessInfo], list[telemetry_models.AlertRecord], dict]:
    """Collect a fresh SystemSnapshot, process list, evaluated alerts, and power status."""
    mon = telemetry_core.SystemMonitor()
    mon.prime()
    time.sleep(0.12)
    snap = mon.collect_snapshot()
    procs = mon.collect_processes()
    alert_engine = telemetry_core.AlertEngine()
    alert_engine.evaluate(snap)
    active_alerts = alert_engine.active_alerts()
    try:
        pwr = utilityctl.power()
        ledger = utilityctl.read_state()
        busy = ledger.get("phase") in ("queued", "arming", "active", "restoring")
        pwr["turbo"] = busy
        pwr["paused_units"] = [v.get("unit") for v in ledger.get("pending", []) if isinstance(v, dict)] if busy else []
    except Exception:
        pwr = {}
    if use_cache:
        telemetry_core.write_live_telemetry_cache(snap, active_alerts, extra={"power": pwr})
    return snap, procs, active_alerts, pwr


def cmd_telemetry(args: argparse.Namespace) -> int:
    if not args.fresh:
        cached = telemetry_core.read_live_telemetry_cache(max_age_seconds=3.5)
        if cached is not None:
            cached["source"] = "live_ui_cache"
            print(json.dumps(cached, ensure_ascii=False, indent=2 if args.pretty else None))
            return 0
    snap, _, active_alerts, pwr = _collect_live_bundle(use_cache=True)
    payload = {
        "ok": True,
        "source": "direct_probe",
        "updated_at": snap.timestamp,
        "snapshot": snap.to_dict(),
        "active_alerts": [asdict(a) for a in active_alerts],
        "power": pwr,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2 if args.pretty else None))
    return 0


def cmd_processes(args: argparse.Namespace) -> int:
    mon = telemetry_core.SystemMonitor()
    mon.prime()
    time.sleep(0.12)
    mon.collect_network()
    procs = mon.collect_processes()
    filter_map = {
        "all": "All",
        "high_load": "High Load",
        "unresponsive": "Unresponsive",
        "with_network": "With Network",
    }
    filtered = telemetry_core.filter_and_sort_processes(
        procs,
        search_query=args.search or "",
        sort_by=args.sort,
        descending=True,
        status_filter=filter_map[args.filter],
    )
    limit = max(1, min(500, int(args.limit)))
    payload = {
        "ok": True,
        "total_processes": len(procs),
        "matched_processes": len(filtered),
        "processes": [asdict(p) for p in filtered[:limit]],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2 if args.pretty else None))
    return 0


def _make_ai_manager(backend_override: str | None = None) -> ai_engine.AiEngineManager:
    mgr = ai_engine.AiEngineManager()
    if backend_override in ai_engine.VALID_AI_BACKENDS:
        mgr._prefs.ai_backend = backend_override
    return mgr


def cmd_diagnostics(args: argparse.Namespace) -> int:
    snap, procs, active_alerts, pwr = _collect_live_bundle(use_cache=True)
    mgr = _make_ai_manager()
    st = mgr.detect_status()
    host_tag = "DEV-BRAIN SSH, " if st.api_url == ai_engine.SSH_BRAIN_API_URL else ""
    ollama_desc = f"{st.state} ({host_tag}{st.version or 'no version'}, default={mgr.preferences.default_model or 'none'})"
    report = telemetry_core.run_system_diagnostics(snap, active_alerts, ollama_state=ollama_desc)
    fp_mgr = telemetry_core.FreezeProfileManager()
    deep = telemetry_core.analyze_system_health_and_improvements(
        snap,
        processes=procs,
        alerts=active_alerts,
        ollama_state=st.state,
        power_profile=pwr.get("profile") if isinstance(pwr, dict) else None,
        freeze_summary=fp_mgr.active_session_summary(),
    )
    if args.text:
        text = telemetry_core.format_diagnostic_report_text(report, snap, deep_analysis=deep)
        if pwr.get("profile"):
            text += f"\nLinux Power Profile: {pwr.get('profile')}  ·  Turbo Active: {'Yes' if pwr.get('turbo') else 'No'}"
        print(text)
        return 0
    payload = {
        "ok": True,
        "report": asdict(report),
        "deep_analysis": asdict(deep),
        "power": pwr,
        "ai_default_model": mgr.preferences.default_model,
        "ai_state": st.state,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2 if args.pretty else None))
    return 0


def cmd_alerts(args: argparse.Namespace) -> int:
    engine = telemetry_core.AlertEngine()
    if args.ack_all:
        engine.acknowledge_all()
    if args.clear_history:
        engine.clear_history()
    snap, _, _, _ = _collect_live_bundle(use_cache=False)
    engine.evaluate(snap)
    payload = {
        "ok": True,
        "preferences": engine.preferences.to_dict(),
        "unacknowledged_count": engine.unacknowledged_count(),
        "active_alerts": [asdict(a) for a in engine.active_alerts()],
        "history": [asdict(a) for a in engine.history()],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2 if args.pretty else None))
    return 0


def cmd_ai_status(args: argparse.Namespace) -> int:
    mgr = _make_ai_manager(getattr(args, "backend", None))
    status = mgr.detect_status(force=True)
    snap, _, _, _ = _collect_live_bundle(use_cache=False)
    hw = mgr.assess_hardware(snapshot=snap, status=status)
    payload = {
        "ok": True,
        "ai_backend": mgr.preferences.ai_backend,
        "effective_backend": "dev-brain" if status.api_url == ai_engine.SSH_BRAIN_API_URL else "local",
        "default_model": mgr.preferences.default_model,
        "api_url": status.api_url,
        "status": asdict(status),
        "hardware_assessment": asdict(hw),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2 if args.pretty else None))
    return 0


def cmd_ai_context(args: argparse.Namespace) -> int:
    snap, procs, active_alerts, pwr = _collect_live_bundle(use_cache=True)
    mgr = _make_ai_manager(getattr(args, "backend", None))
    st = mgr.detect_status()
    power_line = None
    if pwr:
        power_line = (
            f"Linux profile={pwr.get('profile', 'unknown')}, "
            f"AC={pwr.get('ac')}, Turbo={'active' if pwr.get('turbo') else 'inactive'}"
        )
    ctx = ai_engine.build_telemetry_context(
        snap,
        processes=procs,
        alerts=active_alerts,
        power_summary=power_line,
    )
    if args.json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "ai_backend": mgr.preferences.ai_backend,
                    "effective_backend": "dev-brain" if st.api_url == ai_engine.SSH_BRAIN_API_URL else "local",
                    "default_model": mgr.preferences.default_model,
                    "api_url": st.api_url,
                    "engine_state": st.state,
                    "installed_models": [m.name for m in st.installed_models],
                    "context": ctx,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(ctx)
    return 0


def cmd_ask(args: argparse.Namespace) -> int:
    question = " ".join(args.question).strip()
    if not question:
        print(json.dumps({"ok": False, "error": "Provide a question to ask the local telemetry assistant."}))
        return 1
    snap, procs, active_alerts, pwr = _collect_live_bundle(use_cache=True)
    mgr = _make_ai_manager(getattr(args, "backend", None))
    st = mgr.detect_status()
    assistant = ai_engine.LocalAiAssistant(mgr)
    power_line = (
        f"Linux profile={pwr.get('profile', 'unknown')}, AC={pwr.get('ac')}, Turbo={'active' if pwr.get('turbo') else 'inactive'}"
        if pwr
        else None
    )
    res = assistant.ask(
        question,
        snapshot=snap,
        processes=procs,
        alerts=active_alerts,
        model_name=args.model,
        power_summary=power_line,
    )
    if args.json:
        print(
            json.dumps(
                {
                    "ok": res.success,
                    "ai_backend": mgr.preferences.ai_backend,
                    "effective_backend": "dev-brain" if st.api_url == ai_engine.SSH_BRAIN_API_URL else "local",
                    "model": args.model or mgr.preferences.default_model,
                    "api_url": st.api_url,
                    "answer": res.message if res.success else None,
                    "error": None if res.success else res.message,
                    "details": res.details,
                    "recovery_hint": res.recovery_hint,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        if res.success:
            print(res.message)
        else:
            msg = f"DEV UTILITIES AI: {res.message}"
            if res.details:
                msg += f" ({res.details})"
            if res.recovery_hint:
                msg += f"\nHint: {res.recovery_hint}"
            print(msg, file=sys.stderr)
    return 0 if res.success else 1


def main(argv: list[str] | None = None) -> int:
    os.umask(0o077)
    parser = argparse.ArgumentParser(prog="dev-utilities", description="DEV UTILITIES telemetry & local AI CLI API")
    sub = parser.add_subparsers(dest="subcmd", required=True)

    p_tel = sub.add_parser("telemetry")
    p_tel.add_argument("--fresh", action="store_true", help="Force fresh hardware probe instead of live UI cache")
    p_tel.add_argument("--pretty", action="store_true")
    p_tel.set_defaults(func=cmd_telemetry)

    p_proc = sub.add_parser("processes")
    p_proc.add_argument("--search", default="")
    p_proc.add_argument("--filter", choices=("all", "high_load", "unresponsive", "with_network"), default="all")
    p_proc.add_argument("--sort", default="cpu_percent")
    p_proc.add_argument("--limit", type=int, default=80)
    p_proc.add_argument("--pretty", action="store_true")
    p_proc.set_defaults(func=cmd_processes)

    p_diag = sub.add_parser("diagnostics")
    p_diag.add_argument("--text", action="store_true", help="Output human-readable diagnostic report")
    p_diag.add_argument("--pretty", action="store_true")
    p_diag.set_defaults(func=cmd_diagnostics)

    p_al = sub.add_parser("alerts")
    p_al.add_argument("--ack-all", action="store_true")
    p_al.add_argument("--clear-history", action="store_true")
    p_al.add_argument("--pretty", action="store_true")
    p_al.set_defaults(func=cmd_alerts)

    p_ais = sub.add_parser("ai-status")
    p_ais.add_argument("-b", "--backend", choices=("auto", "local", "dev-brain"), default=None)
    p_ais.add_argument("--pretty", action="store_true")
    p_ais.set_defaults(func=cmd_ai_status)

    p_aic = sub.add_parser("ai-context")
    p_aic.add_argument("-b", "--backend", choices=("auto", "local", "dev-brain"), default=None)
    p_aic.add_argument("--json", action="store_true")
    p_aic.set_defaults(func=cmd_ai_context)

    p_ask = sub.add_parser("ask")
    p_ask.add_argument("-m", "--model", default=None, help="Ollama model tag override")
    p_ask.add_argument("-b", "--backend", choices=("auto", "local", "dev-brain"), default=None, help="AI host override (auto, local, dev-brain)")
    p_ask.add_argument("--json", action="store_true")
    p_ask.add_argument("question", nargs="*")
    p_ask.set_defaults(func=cmd_ask)

    parsed = parser.parse_args(argv)
    return int(parsed.func(parsed))


if __name__ == "__main__":
    raise SystemExit(main())
