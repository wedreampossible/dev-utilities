#!/usr/bin/python3
"""Atomic per-user deployment and rollback. No background processes at install time."""
import sys, tempfile, json, hashlib, os, subprocess, shutil, shlex, time, fcntl
from pathlib import Path as P
os.umask(0o077)
HERE=P(__file__).resolve().parent
BASE=P.home()/'.local'
APP=BASE/'opt/dev-utilities'
NAME='dev-utilities'
RUN=BASE/'bin'/NAME
ENTRY=BASE/'share/applications/dev-utilities.desktop'
STATE=APP/'current.json'
REQUIRED=[
    'utilities_ui.py',
    'utilities_pages.py',
    'utilities_hud.py',
    'utilities_api.py',
    'telemetry_core.py',
    'telemetry_models.py',
    'ai_engine.py',
    'utilityctl.py',
    'install.py',
    'dev-utilities.svg',
    'README.md',
]
def check(x,msg):
    if not x:raise SystemExit(msg)
def sha(b):return hashlib.sha256(b).hexdigest()
def put(p,b,mode):
    with tempfile.NamedTemporaryFile(dir=p.parent,delete=False) as f:
        f.write(b);f.flush();os.fsync(f.fileno())
        os.fchmod(f.fileno(),mode)
    os.replace(f.name,p)
def invoke():
    check(os.getuid()!=0,'Use your normal account.')
    check(len(sys.argv)==2 and sys.argv[1] in ('install','rollback','check'),'Use install, check or rollback.')
    for p in [APP,ENTRY.parent,RUN.parent]:
        p.mkdir(mode=0o700,parents=True,exist_ok=True)
        check(p.owner()==P.home().owner() and not p.is_symlink(),'Local ownership check failed.')
    lock=(APP/'install.lock').open('a')
    fcntl.flock(lock,fcntl.LOCK_EX)
    for p in [RUN,ENTRY,STATE]:check(not p.is_symlink(),'Linked file, no changes made.')
    old=json.loads(STATE.read_bytes()) if STATE.exists() else None
    for p in [RUN,ENTRY]:
        check((not old and not p.exists()) or (old and p.is_file() and sha(p.read_bytes())==old[p.name]),'Changed launcher, not overwriting '+str(p))
    if sys.argv[1]=='rollback':
        check(old is not None,'Nothing to roll back.')
        s=json.loads(subprocess.check_output([RUN,'--status']))
        check(s['ok'] and not s['turbo'],'Restore Turbo first.')
        back=APP/old['backup']
        for p in [RUN,ENTRY,STATE]:
            f=back/p.name
            if f.exists():put(p,f.read_bytes(),0o700 if p==RUN else 0o600)
            else:p.unlink()
        print('Previous launchers restored. Settings and source builds retained.')
        return
    from PyQt6 import QtWidgets
    listing=(HERE/'SHA256SUMS').read_bytes()
    payload={}
    for line in listing.decode().splitlines():
        digest,n=line.split('  ')
        check(P(n).name==n and not (HERE/n).is_symlink(),'Invalid file list.')
        b=(HERE/n).read_bytes()
        check(sha(b)==digest,'Checksum failed '+n)
        payload[n]=b
    check(all(x in payload for x in REQUIRED),'Incomplete release')
    for name,b in payload.items():
        if name.endswith('.py'):compile(b,name,'exec')
    release=sha(listing)[:12]
    root=APP/('build-'+release)
    payload['SHA256SUMS']=listing
    print('Build',release,'•',RUN,'•',ENTRY)
    if sys.argv[1]=='check':return
    if root.exists():
        check(not root.is_symlink() and all((root/n).read_bytes()==b for n,b in payload.items()),'Existing build was edited.')
    else:
        staging=P(tempfile.mkdtemp(prefix='stage-',dir=APP))
        for n,b in payload.items():put(staging/n,b,0o600)
        staging.rename(root)
    cmd=b'''#!/bin/sh
set -eu
if [ -z "${QT_QPA_PLATFORM:-}" ] && [ -n "${DISPLAY:-}" ]; then
  export QT_QPA_PLATFORM="xcb;wayland"
fi
d='''+shlex.quote(str(root)).encode()+b'''
case "$#" in
  0) exec /usr/bin/python3 -IB "$d/utilities_ui.py" ;;
esac
action=$1
shift
case "$action" in
  --status|--restore|--profile|--turbo) exec /usr/bin/python3 -IB "$d/utilityctl.py" "${action#--}" "$@" ;;
  --telemetry|--processes|--diagnostics|--alerts|--ai-context|--ai-status|--ask) exec /usr/bin/python3 -IB "$d/utilities_api.py" "${action#--}" "$@" ;;
  --overlay) exec /usr/bin/python3 -IB "$d/utilities_hud.py" "$@" ;;
  --rollback) exec /usr/bin/python3 -IB "$d/install.py" rollback ;;
  *) printf '%s\n' 'Use --status, --restore, --profile, --turbo, --telemetry, --processes, --diagnostics, --alerts, --ai-context, --ai-status, --ask, --overlay or --rollback.'; exit 2 ;;
esac
'''
    entry=f"""[Desktop Entry]
Type=Application
Name=DEV UTILITIES
GenericName=System monitor, diagnostics, local AI and Turbo mode
Comment=Live CPU, GPU (NVIDIA, AMD, Intel & external eGPU), SMART/NVMe, network, process, alert, HUD overlay and local Ollama AI telemetry. Pause selected apps temporarily.
Exec="{RUN}"
Icon={root}/dev-utilities.svg
Terminal=false
Categories=System;Monitor;
Keywords=Turbo;AI;Performance;Thermal;Pause;GPU;RAM;NVMe;SMART;Network;Overlay;Ollama;Diagnostics;
StartupNotify=false
""".encode()
    if old and old.get('version')==release:
        print('Already current.');return
    if old:
        s=json.loads(subprocess.check_output([RUN,'--status']))
        check(s['ok'] and not s['turbo'],'Restore Turbo first.')
    back=P(tempfile.mkdtemp(dir=APP,prefix='previous-'))
    dest={RUN:cmd,ENTRY:entry}
    state={f.name:sha(b) for f,b in dest.items()}
    state.update(backup=back.name,version=release)
    dest[STATE]=json.dumps(state,indent=2).encode()
    for f in dest:
        if f.exists():shutil.copy2(f,back/f.name)
    touched=[]
    try:
        for p,b in dest.items():
            put(p,b,0o700 if p==RUN else 0o600)
            touched.append(p)
        check(json.loads(subprocess.check_output([RUN,'--status'],timeout=25))['ok'],'Desktop backend failed.')
        if shutil.which('desktop-file-validate'):subprocess.run(['desktop-file-validate',ENTRY],check=True)
    except BaseException:
        for p in touched:
            prior=back/p.name
            if prior.exists():put(p,prior.read_bytes(),0o700 if p==RUN else 0o600)
            else:p.unlink()
        raise
    print('Installed for this desktop account. Rollback with',RUN,'--rollback')
if __name__=='__main__':invoke()
