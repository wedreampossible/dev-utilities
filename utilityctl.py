#!/usr/bin/python3
"""Local per-user DEV UTILITIES telemetry and reversible, bounded Turbo sessions."""
import argparse
import contextlib
import csv
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import socket
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import unquote

UID = os.getuid()
BASE = f'/user.slice/user-{UID}.slice/user@{UID}.service'
CG = Path('/sys/fs/cgroup' + BASE)
PROC = Path('/proc')
DMI = Path('/sys/class/dmi/id')
SUPPLIES = Path('/sys/class/power_supply')
THROTTLE = Path('/sys/devices/system/cpu/cpu0/thermal_throttle')
DRM = Path('/sys/class/drm')
RUN = Path(f'/run/user/{UID}/dev-utilities-v1')
PORTABLE = os.environ.get('DEV_UTILITIES_PORTABLE') == '1'
PP = (shutil.which('powerprofilesctl') or '/usr/bin/powerprofilesctl') if PORTABLE else '/usr/bin/powerprofilesctl'
SYSTEMCTL = (shutil.which('systemctl') or '/usr/bin/systemctl') if PORTABLE else '/usr/bin/systemctl'
PROFILES = ('performance', 'balanced', 'power-saver')
LIMIT = 8
# Unit identity AND the actual sole executable must match. No shells or arbitrary scripts.
NOTIFIER='app-org.kde.discover.notifier@autostart.service'
NOTIFIER_PATH='/usr/lib/x86_64-linux-gnu/libexec/DiscoverNotifier'
ALLOW = {
    'vlc': ('VLC local media', '/usr/bin/vlc'),
    'org.gnome.Mines': ('Mines', '/usr/bin/gnome-mines'),
    'org.gnome.Sudoku': ('Sudoku', '/usr/bin/gnome-sudoku'),
    'org.gnome.Mahjongg': ('Mahjongg', '/usr/bin/gnome-mahjongg'),
    'org.gnome.Chess': ('Chess', '/usr/bin/gnome-chess'),
    'org.gnome.Quadrapassel': ('Quadrapassel', '/usr/bin/quadrapassel'),
    'org.kde.kcalc': ('KCalc', '/usr/bin/kcalc'),
    'org.kde.kcharselect': ('Character selector', '/usr/bin/kcharselect'),
    'org.kde.kcolorchooser': ('Color chooser', '/usr/bin/kcolorchooser'),
    'org.gnome.Calculator': ('Calculator', '/usr/bin/gnome-calculator'),
    'org.kde.elisa': ('Elisa music player', '/usr/bin/elisa'),
    'org.atheme.audacious': ('Audacious music player', '/usr/bin/audacious'),
    **{'org.kde.'+k:(k.title(), '/usr/games/'+k) for k in
       ('kmines','kpat','kmahjongg','kbreakout','ksudoku','kblocks','kshisen','knetwalk','klickety','kapman','katomic','kblackbox','kjumpingcube','kfourinline','kdiamond')},
}
DEMO = re.compile(r'(?:app-devutilities-demo-[a-z0-9]{1,16}\.scope|dev-utilities-demo-[a-z0-9]{1,16}\.service)')
SAFE_ENV = dict(PATH='/usr/local/bin:/usr/sbin:/sbin:/usr/bin:/bin' if PORTABLE else '/usr/bin:/bin',
                LANG='C', LC_ALL='C', HOME=str(Path.home()),
                XDG_RUNTIME_DIR=f'/run/user/{UID}', DBUS_SESSION_BUS_ADDRESS=f'unix:path=/run/user/{UID}/bus',
                SYSTEMD_PAGER='cat', SYSTEMD_COLORS='0', PYTHONNOUSERSITE='1')
stop_requested=False

class Problem(Exception):pass

def check(condition, why):
    if not condition:raise Problem(why)

def now():
    return time.clock_gettime(time.CLOCK_BOOTTIME)

def run(*argv,timeout=3):
    try:
        r=sp.run(argv,stdin=sp.DEVNULL,stdout=sp.PIPE,stderr=sp.PIPE,text=True,
                 errors='replace',timeout=timeout,env=SAFE_ENV)
    except (OSError,sp.TimeoutExpired):
        raise Problem(Path(argv[0]).name+' is missing or timed out.') from None
    check(not r.returncode, Path(argv[0]).name+' failed. Check the active user session and permissions.')
    return r.stdout.strip()

def system(*args):
    return run(SYSTEMCTL,'--user','--no-ask-password','--no-pager',*args)

def text(p):
    try:return p.read_text().strip()
    except (OSError,UnicodeError):return ''

def num(s):
    try:return float(s)
    except (ValueError,TypeError):return None

def fields(s):
    return {k:int(v) for k,v in re.findall(r'^(\w+):?\s+(\d+)',s,re.M)}

def package_counter(key):
    # Linux reports the same package counters on each member CPU. Sample CPU0 once.
    value=text(THROTTLE/key)
    return int(value) if re.fullmatch('[0-9]{1,20}',value) else None

def resources():
    ram=fields(text(Path('/proc/meminfo')))
    freqs=[float(v) for v in re.findall(r'^cpu MHz\s*:\s*([\d.]+)',text(Path('/proc/cpuinfo')),re.M)]
    if not freqs:
        v=num(text(Path('/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq')))
        if v:freqs=[v/1000]
    return dict(ram_total_mib=ram.get('MemTotal',0)//1024,
        ram_used_mib=max(0,ram.get('MemTotal',0)-ram.get('MemAvailable',0))//1024,
        swap_used_mib=max(0,ram.get('SwapTotal',0)-ram.get('SwapFree',0))//1024,
        cpu_mhz=round(sum(freqs)/len(freqs)) if freqs else None,
        cpu_throttle_count=package_counter('package_throttle_count'),
        cpu_throttle_ms=package_counter('package_throttle_total_time_ms'))

def thermal():
    temps=[]; fans=[]
    for d in Path('/sys/class/hwmon').glob('hwmon*'):
        if text(d/'name') in ('coretemp','k10temp','zenpower','cpu_thermal','cpu_thermal_zone'):
            temps.extend(num(text(p)) for p in d.glob('temp*_input'))
        fans.extend(num(text(p)) for p in d.glob('fan*_input'))
    for d in Path('/sys/class/thermal').glob('thermal_zone*'):
        if text(d/'type').lower() in ('x86_pkg_temp','cpu-thermal','cpu_thermal','soc-thermal','cpu-thermal-zone','tcpu'):
            temps.append(num(text(d/'temp')))
    temps=[t/1000 for t in temps if t is not None and 0<t<150000]
    return (round(max(temps),1) if temps else None,max((int(x) for x in fans if x is not None and x>=0), default=None))

def external_power():
    try:sources={d:text(d/'type') for d in SUPPLIES.iterdir()}
    except OSError:return None
    mains=[text(d/'online') for d,kind in sources.items() if kind=='Mains']
    if mains:return True if '1' in mains else False if '0' in mains else None
    if PORTABLE:
        has_sys_battery=any(kind=='Battery' and text(d/'scope')!='Device' for d,kind in sources.items())
        return None if has_sys_battery else True
    # DEV-NAS is a fixed desktop without an AC adapter entry. Never generalize
    # this inference to a laptop, a different NUC, or unreadable battery data.
    if (text(DMI/'product_name')!='NUC11PAHi5' or text(DMI/'chassis_type')!='35'
            or text(DMI/'sys_vendor')!='Intel(R) Client Systems'):return None
    for d,kind in sources.items():
        if (kind=='USB' and re.fullmatch(r'ucsi-source-psy-USBC000:00[12]',d.name)
                and text(d/'scope')=='Device'):
            continue
        if kind!='Battery' or not re.fullmatch(r'hidpp_battery_[0-9]+',d.name) or text(d/'scope')!='Device':
            return None
    return True

def _drm_gpu_status():
    if not DRM.is_dir():return None
    candidates=[]
    for card in sorted(DRM.iterdir()):
        if not re.fullmatch(r'card[0-9]+',card.name):continue
        dev=card/'device'
        if not dev.is_dir():continue
        vendor=text(dev/'vendor').lower()
        drv=os.path.basename(os.path.realpath(dev/'driver')) if (dev/'driver').is_symlink() else ''
        if drv=='nvidia' or vendor not in ('0x1002','0x8086','0x10de'):continue
        is_ext=False
        try:
            cur=Path(os.path.realpath(dev))
            if 'thunderbolt' in str(cur).lower() or 'usb4' in str(cur).lower():is_ext=True
            while str(cur).startswith('/sys/devices') and str(cur)!='/sys/devices':
                if text(cur/'removable').lower() in ('1','removable') or text(cur/'external_facing')=='1' or text(cur/'untrusted')=='1':
                    is_ext=True;break
                cur=cur.parent
        except OSError:pass
        temp_c=watts=mhz=None
        for hw in sorted((dev/'hwmon').glob('hwmon*')) if (dev/'hwmon').is_dir() else ():
            t=num(text(hw/'temp1_input'))
            if t and 0<t<200000:temp_c=round(t/1000,1)
            pw=num(text(hw/'power1_average')) or num(text(hw/'power1_input'))
            if pw is not None and pw>=0:watts=round(pw/1000000,1)
            f1=num(text(hw/'freq1_input'))
            if f1 and f1>0:mhz=round(f1/1000000)
        if mhz is None:
            for rel in (card/'gt_act_freq_mhz',card/'gt_cur_freq_mhz',card/'gt/gt0/rps_act_freq_mhz',
                        dev/'tile0/gt0/freq0/act_freq',dev/'tile0/gt0/freq0/cur_freq'):
                fv=num(text(rel))
                if fv is not None and fv>=0:mhz=round(fv);break
        vram_tot=num(text(dev/'mem_info_vram_total')) or num(text(dev/'lmem_total_bytes'))
        vram_used=num(text(dev/'mem_info_vram_used'))
        gtt_tot=num(text(dev/'mem_info_gtt_total'));gtt_used=num(text(dev/'mem_info_gtt_used'))
        dedicated=bool(vram_tot and vram_tot>=1536*1048576)
        integrated=not is_ext and not dedicated
        if vram_tot and vram_tot>0:
            if integrated and gtt_tot and gtt_tot>vram_tot:
                total_mib=round((vram_tot+gtt_tot)/1048576);used_mib=round(((vram_used or 0)+(gtt_used or 0))/1048576)
            else:
                total_mib=round(vram_tot/1048576);used_mib=round(vram_used/1048576) if vram_used is not None else None
        else:
            total_mib=used_mib=None
        busy=num(text(dev/'gpu_busy_percent'))
        util_pct=busy if busy is not None and 0<=busy<=100 else None
        default_name='AMD Radeon Graphics' if vendor=='0x1002' else ('Intel Graphics' if vendor=='0x8086' else 'Linux DRM Graphics')
        name=default_name
        try:
            bdf=os.path.basename(os.path.realpath(dev))
            short_bdf=bdf[5:] if bdf.startswith('0000:') else bdf
            lspci_bin=shutil.which('lspci') or '/usr/bin/lspci'
            if Path(lspci_bin).is_file():
                ln=run(lspci_bin,'-s',short_bdf,timeout=2).splitlines()[0]
                if ': ' in ln:
                    nm=re.sub(r'\s*\(rev\s+[0-9a-fA-F]+\)\s*$','',ln.split(': ',1)[1])
                    nm=nm.replace('Advanced Micro Devices, Inc. [AMD/ATI]','AMD').replace('Intel Corporation','Intel')
                    name=' '.join(nm.split()) or default_name
        except (Problem,IndexError,OSError):pass
        tier=3 if is_ext else (2 if dedicated else 1)
        candidates.append((tier,total_mib or 0,dict(name=name,temp_c=temp_c,util_pct=util_pct,used_mib=used_mib,
            total_mib=total_mib,clock_mhz=mhz,watts=watts,sw_throttle=False,hw_throttle=False,hw_thermal=False,
            integrated=integrated,vendor='amd' if vendor=='0x1002' else 'intel')))
    if not candidates:return None
    candidates.sort(key=lambda r:(r[0],r[1]),reverse=True)
    return candidates[0][2]

def gpu_status():
    smi='/usr/bin/nvidia-smi'
    if PORTABLE and not Path(smi).is_file():
        smi=shutil.which('nvidia-smi') or smi
    query='name,temperature.gpu,utilization.gpu,memory.used,memory.total,clocks.gr,power.draw,'
    cols=['sw_thermal_slowdown','hw_thermal_slowdown','hw_slowdown']
    for prefix in ('clocks_event_reasons.','clocks_throttle_reasons.'):
        try:
            out=run(smi,'--query-gpu='+query+','.join(prefix+c for c in cols),
                    '--format=csv,noheader,nounits',timeout=2)
            rows=[r for r in csv.reader(out.splitlines(),skipinitialspace=True) if len(r)==10]
            if not rows:continue
            values=max(rows,key=lambda r:(num(r[4]) or 0,num(r[2]) or 0))
            name,t,u,used,total,mhz,w,sw,hw,slow=values
            flags={'Active':True,'Not Active':False}
            sw,hw,slow=(flags.get(x) for x in (sw,hw,slow))
            aggregate=True if hw or slow else False if hw is slow is False else None
            return dict(name=name,temp_c=num(t),util_pct=num(u),used_mib=num(used),total_mib=num(total),
                        clock_mhz=num(mhz),watts=num(w),sw_throttle=sw,
                        hw_throttle=aggregate,hw_thermal=hw)
        except (Problem,StopIteration,csv.Error):continue
    if not Path('/sys/module/nvidia').exists() or PORTABLE:
        return _drm_gpu_status()
    return None

def profiles():
    try:
        data=run(PP,'list')
        available=re.findall(r'(?m)^\s*\*?\s*(performance|balanced|power-saver):',data)
        active=run(PP,'get')
        return active,available,bool(re.search(r'Degraded:\s+yes',data))
    except Problem:return 'unavailable',[],False

def performance_reason(ac,cpu,gpu,available,degraded):
    if 'performance' not in available:return 'Performance is unavailable on this system.'
    if degraded:return 'The system reports degraded Performance mode.'
    if ac is not True:return 'Connect verified AC power before requesting Performance.'
    if cpu is None:return 'CPU temperature is unavailable.'
    if cpu>=88:return 'CPU temperature reached the 88 °C application limit.'
    is_igpu=bool(gpu and gpu.get('integrated'))
    if (gpu is None and Path('/sys/module/nvidia').exists()) or (gpu and not is_igpu and gpu['temp_c'] is None):
        return 'NVIDIA temperature is unavailable.'
    if gpu and ((gpu['temp_c'] is not None and gpu['temp_c']>=82) or gpu['sw_throttle'] or gpu['hw_throttle']):
        return 'NVIDIA temperature reached 82 °C or hardware or thermal throttling is active.'
    return ''

def power():
    ac=external_power()
    cpu,fan=thermal()
    gpu=gpu_status()
    profile,options,degraded=profiles()
    reason=performance_reason(ac,cpu,gpu,options,degraded)
    return dict(ac=ac,cpu_temp_c=cpu,fan_rpm=fan,gpu=gpu,profile=profile,profiles=options,performance_reason=reason)

def allowed(unit):
    if unit==NOTIFIER:return ('Discover update notifications',NOTIFIER_PATH)
    if DEMO.fullmatch(unit):return ('Disposable sleep test','/usr/bin/sleep')
    for app,info in ALLOW.items():
        if re.fullmatch(r'app-'+re.escape(app)+r'(?:-\d+\.scope|@[0-9a-f]{32}\.service)',unit):
            return info
    return None

def start_time(pid):
    try:
        d=PROC/str(int(pid))
        if pid<=1 or d.stat().st_uid!=UID:return None
        stats=text(d/'stat').rsplit(')',1)[-1].split()
        if stats[0] in ('X','Z'):return None
        return int(stats[19])
    except (IndexError,OSError,ValueError):return None

def metadata(unit):
    check(bool(allowed(unit)),'Protected unit. Only approved individual app instances can be paused.')
    raw=system('show','--property=ActiveState,FreezerState,InvocationID,ControlGroup',unit)
    return dict(line.split('=',1) for line in raw.splitlines() if '=' in line)

def frozen(d):
    val=fields(text(d/'cgroup.events')).get('frozen')
    check(val in (0,1),'The per-user cgroup freezer is unavailable.')
    return bool(val)

def freeze_state(d):
    requested=text(d/'cgroup.freeze')
    check(requested in ('0','1'),'Could not verify the freezer request.')
    return requested=='1',frozen(d)

def local_media(p,cmd):
    args=cmd[1:]
    if args[:1]==[b'--started-from-file']:args=args[1:]
    if len(args)!=1:return False
    name=os.fsdecode(args[0])
    if name.startswith('file:///'):name=unquote(name[7:])
    if not name.startswith('/') or Path(name).suffix.lower() not in {
            '.mp3','.ogg','.flac','.m4a','.wav','.mp4','.mkv','.webm','.avi','.mov'}:return False
    local={line.split()[0] for line in text(p/'mountinfo').splitlines()
           if re.search(r' - (ext[234]|btrfs|xfs|vfat|exfat|ntfs3|tmpfs|zfs) ',line)}
    for fd in (p/'fd').iterdir():
        try:
            if os.readlink(fd)==name and str(fields(text(p/'fdinfo'/fd.name)).get('mnt_id')) in local:return True
        except FileNotFoundError:continue
    return False

def executable(pid_dir,exe):
    st=Path(exe).stat()
    return st.st_uid==0 and not (st.st_mode&0o022) and os.readlink(pid_dir/'exe')==os.path.realpath(exe)

def identify(unit, is_frozen=False):
    meta=metadata(unit)
    name,exe=allowed(unit)
    d=CG/'app.slice'/unit
    check(meta.get('ActiveState')=='active' and meta.get('ControlGroup')==BASE+'/app.slice/'+unit
          and re.fullmatch('[a-f0-9]{32}',meta.get('InvocationID','')), 'Not a dedicated active user app.')
    check(meta.get('FreezerState')==('frozen' if is_frozen else 'running') and freeze_state(d)==(is_frozen,is_frozen),
          'Already frozen, changing state or unsupported freezer.')
    pids=text(d/'cgroup.procs').split()
    check(len(pids)==1 and pids[0].isdigit() and not any(p.is_dir() for p in d.iterdir()),
          'Protected because the group is shared, nested or empty.')
    pid=int(pids[0]); start=start_time(pid)
    check(start and pid not in (os.getpid(),os.getppid()),'Not an independent user process.')
    p=PROC/str(pid)
    check(executable(p,exe),
          'Executable does not match the approved app.')
    if DEMO.fullmatch(unit) or unit==NOTIFIER or exe=='/usr/bin/vlc':
        cmd=(p/'cmdline').read_bytes().rstrip(b'\0').split(b'\0')
    if unit==NOTIFIER:
        check(cmd==[os.fsencode(NOTIFIER_PATH),b'--check-delay',b'20'],'Only the standard notification helper is eligible.')
    elif exe=='/usr/bin/vlc':
        check(local_media(p,cmd),'Only one verified open local media file is eligible.')
    elif DEMO.fullmatch(unit):
        check(cmd in ([b'/usr/bin/sleep',b'300'],[b'/usr/bin/sleep',b'600']),'Only a disposable five or ten minute timer can be used.')
    check(start_time(pid)==start and text(p/'cgroup')=='0::'+meta['ControlGroup'],'The process or unit was replaced.')
    return dict(unit=unit,pid=pid,start=start,invocation=meta['InvocationID'],inode=d.stat().st_ino)

def cpu_ticks():
    a=[int(v) for v in text(Path('/proc/stat')).splitlines()[0].split()[1:9]]
    return sum(a),sum(a[3:5])

def metrics(d):
    return fields(text(d/'cpu.stat')).get('usage_usec')

def active_units():
    rows=system('list-units','--type=scope,service','--state=running','--plain','--no-legend','--full')
    return [s.split()[0] for s in rows.splitlines() if s.strip() and
            re.fullmatch(r'[\w@.\\:-]+\.(?:scope|service)',s.split()[0]) and not s.startswith('drkonqi-coredump-')]

def status():
    ledger=read_state()
    busy=ledger.get('phase') in ('queued','arming','active','restoring')
    warnings=[]
    try:units=active_units()
    except Problem:
        units=[];warnings.append('User service information is unavailable.')
    names=set(units)
    dirs={d.name:d for pattern in ('*','*.slice/*') for d in CG.glob(pattern) if d.name in names}
    before={k:metrics(d) for k,d in dirs.items()}
    start=now();total,idle=cpu_ticks()
    result=power()
    result.update(resources())
    time.sleep(max(0,.16-(now()-start)))
    dt=now()-start
    total2,idle2=cpu_ticks()
    cpu=max(0,min(100,100*(1-(idle2-idle)/max(1,total2-total))))
    paused=[];out=[]
    tracked={v['unit']:v for v in ledger.get('pending',[])}
    for u in sorted(names|set(tracked)):
        d=dirs.get(u)
        used=num(text(d/'memory.current')) if d else None
        old=before.get(u);new=metrics(d) if d else None
        pct=round(max(0,new-old)/10000/dt/(os.cpu_count() or 1),2) if old is not None and new is not None else None
        match=allowed(u)
        eligible=False;is_paused=False
        label=match[0] if match else u.replace(r'\x2d','-').replace(r'\x20',' ')
        reason='Protected by default. Infrastructure, work tools and unknown apps stay active.'
        if match:
            try:
                if u in tracked:
                    if identify(u,True)==tracked[u]:
                        is_paused=True;paused.append(u);reason='Paused by this Turbo session.'
                    else:reason='This instance changed. Leave it running.'
                else:
                    identify(u)
                    eligible=True;reason='Dedicated user app. Pausing suspends activity but retains memory.'
                    if u==NOTIFIER:reason='Only notification checks pause. Software updates and installation stay protected.'
            except (Problem,OSError) as e:
                reason=str(e) if isinstance(e,Problem) else 'Could not verify app identity.'
        out.append(dict(unit=u,name=label,kind='service' if u.endswith('.service') else 'app',
            eligible=eligible,reason=reason,paused=is_paused,memory_mib=round((used or 0)/1048576,1),cpu_pct=pct))
    if not result['profiles']:warnings.append('System power profiles are unavailable.')
    if not result['gpu'] and Path('/sys/module/nvidia').exists():warnings.append('NVIDIA readings unavailable.')
    if result['performance_reason'] and result['profiles']:warnings.append(result['performance_reason'])
    if ledger.get('warning'):warnings.append(ledger['warning'])
    return dict(ok=True,host=socket.gethostname(),cpu_pct=round(cpu,1),turbo=busy,
        remaining_s=max(0,int(ledger.get('until',0)-now())) if busy else 0,
        paused=paused,owner_pid=ledger.get('owner') if busy else None,
        units=sorted(out,key=lambda x:(not x['paused'],not x['eligible'],-x['memory_mib'])),
        warnings=warnings,**result)


def safe_directory():
    s=RUN.lstat()
    check(RUN.is_dir() and not RUN.is_symlink() and s.st_uid==UID and not (s.st_mode&0o077),
          'The local session state directory is not private.')

@contextlib.contextmanager
def lock():
    RUN.mkdir(mode=0o700,exist_ok=True)
    safe_directory()
    with os.fdopen(os.open(RUN/'lock',os.O_CREAT|os.O_NOFOLLOW|os.O_RDWR,0o600),'r+b') as f:
        fcntl.flock(f,fcntl.LOCK_EX)
        yield

def read_state():
    try:
        safe_directory()
        p=RUN/'session.json'
        check(not p.is_symlink(),'Refusing a linked session record.')
        obj=json.loads(p.read_bytes())
        check(isinstance(obj,dict),'Invalid session record.')
        return obj
    except FileNotFoundError:return {}

def save(s):
    with tempfile.NamedTemporaryFile(mode='w',dir=RUN,delete=False) as f:
        json.dump(s,f)
        f.flush();os.fsync(f.fileno())
    os.replace(f.name,RUN/'session.json')

def live(s):
    return s.get('phase','idle')!='idle'

def owner_alive(s):
    return bool(s.get('born')) and start_time(s['owner'])==s['born']

def guard(s):
    check(owner_alive(s),'The owning window closed.')
    check(now()<s['until'],'The timer expired.')
    check(not s.get('cancel') and not stop_requested,'Restore requested.')

def check_holds():
    check(not run(PP,'list-holds').strip(),'Another app holds a power profile. Release it there first or use pause-only mode.')

def profile(name):
    with lock():
        check(not live(read_state()),'Restore Turbo before changing power profiles.')
        current=power()
        check(name in PROFILES and name in current['profiles'],'This power profile is not supported.')
        if name=='performance':check(not current['performance_reason'],current['performance_reason'])
        if current['profile']!=name:
            check_holds()
            run(PP,'set',name)
            check(run(PP,'get')==name,'The system did not apply the requested profile.')
    return 'Active power profile is '+name+'.'

def thaw(row):
    # Never thaw a replacement unit or an independently frozen group.
    unit=row['unit'];check(allowed(unit),'Protected unit in saved session.')
    d=CG/'app.slice'/unit
    sent=False
    for attempt in range(9):
        try:
            if d.stat().st_ino!=row['inode']:return
        except FileNotFoundError:return
        meta=metadata(unit)
        if meta.get('InvocationID')!=row['invocation']:return
        check(meta.get('ControlGroup')==BASE+'/app.slice/'+unit,'The app group changed.')
        requested,effective=freeze_state(d)
        if not requested and not effective and meta.get('FreezerState')=='running':return
        check(start_time(row['pid'])==row['start'] and str(row['pid']) in text(d/'cgroup.procs').split(),
              'Original process identity could not be verified.')
        if not sent or (attempt==5 and requested):
            try:system('thaw',unit)
            except Problem:pass  # a timed-out call may still complete
            sent=True
        time.sleep(.12)
    raise Problem('Restore pending. Waiting for the app and both freezer states to return to running.')

def unwind(sid, reason='', failure=False):
    with lock():
        s=read_state()
        if s.get('sid')!=sid or not live(s):return
        s.update(phase='restoring',cancel=True)
        save(s)
        pending=[]
        for row in reversed(s['pending']):
            try:thaw(row)
            except (OSError,Problem):pending.append(row)
        if pending:
            s.update(pending=pending,warning='Restore incomplete. Check the original user session and retry Restore.')
            save(s)
            raise Problem(s['warning'])
        save(dict(phase='idle',sid=sid,warning=reason,failed=failure))

def hold():
    # This process only holds PPD while the pipe is open. EOF also releases it on a watchdog crash.
    return sp.Popen([PP,'launch','-p','performance','-i','org.devman.Utilities','-r','Timed Turbo session','/usr/bin/cat'],
              stdin=sp.PIPE,stdout=sp.DEVNULL,stderr=sp.DEVNULL,env=SAFE_ENV)

def arm(sid):
    with lock():
        s=read_state()
        check(s.get('sid')==sid and s.get('phase')=='arming','Session changed.')
        guard(s)
        for row in s['targets']:
            guard(s)
            u=row['unit']
            check(identify(u)==row,'An app instance changed. Please refresh.')
            # Journal intent first so a process crash during freeze is recoverable.
            s['pending'].append(row)
            save(s)
            system('freeze',u)
            check(identify(u,True)==row,'Freeze readback failed. Restoring the session.')
        guard(s)
        s['phase']='active'
        save(s)

def watch(sid):
    with lock():
        s=read_state()
        if s.get('sid')!=sid or not live(s):return
        restart=s['phase']!='queued'
        if not restart:s['phase']='arming'
        s.update(watcher=os.getpid(),watcher_start=start_time(os.getpid()))
        save(s)
    reason='';failed=True;pp=None
    try:
        check(not restart,'Watchdog restarted. Restoring original state.')
        guard(s)
        if s['boost']:
            sample=power()
            check(not sample['performance_reason'],sample['performance_reason'])
            check(sample['profile']==s['original'],'Power profile changed before launch.')
            check_holds()
            if sample['profile']!='performance':
                pp=hold()
                for _ in range(20):
                    if pp.poll() is not None:raise Problem('The temporary Performance hold was denied.')
                    if run(PP,'get')=='performance':break
                    time.sleep(.1)
                else:raise Problem('The system declined the temporary Performance hold.')
        arm(sid)
        failed=False;next_sample=0
        while True:
            s=read_state()
            check(s.get('sid')==sid and s.get('phase')=='active','Session ended.')
            guard(s)
            if s['boost'] and now()>=next_sample:
                sample=power()
                check(not sample['performance_reason'],sample['performance_reason'])
                check(sample['profile']=='performance' and (pp is None or pp.poll() is None),
                      'Performance mode was changed outside Turbo.')
                next_sample=now()+5
            time.sleep(.5)
    except Problem as e:
        if str(e)!='Restore requested.':reason=str(e)
    except (OSError,ValueError,KeyError):
        reason='Watchdog could not verify session state. Check the user manager.'
    finally:
        if pp is not None:
            pp.stdin.close()
            try:pp.wait(timeout=3)
            except sp.TimeoutExpired:reason='Temporary power hold release is taking longer than expected.'
        unwind(sid,reason,failed)

def launch_guard(sid):
    run('/usr/bin/systemd-run','--user','--quiet','--collect','--no-ask-password',
        '--unit=dev-utilities-watch-'+sid+'.service','--property=Restart=on-failure',
        '--property=RestartSec=4s','--service-type=exec','--expand-environment=no',
        '/usr/bin/python3','-IB',str(Path(__file__).resolve()),'_watch',sid,timeout=6)

def turbo(owner,minutes,units,boost=True):
    check(1<=minutes<=120,'Set a timer from 1 to 120 minutes.')
    check(len(set(units))==len(units)<=LIMIT,'Choose up to eight different app instances.')
    check(boost or units,'Select an eligible app for pause-only mode.')
    with lock():
        check(not live(read_state()),'Another Turbo session is active. Restore it first.')
        born=start_time(owner)
        check(born and owner!=os.getpid(),'The owning window is missing or belongs to another user.')
        selected=[identify(u) for u in units]
        check(all(row['pid']!=owner for row in selected),'The owning process must remain active.')
        sample=power() if boost else {}
        if boost:
            check(not sample['performance_reason'],sample['performance_reason'])
            check(sample['profile'] in PROFILES,'Cannot determine the original power profile.')
        sid=secrets.token_hex(12)
        save(dict(sid=sid,owner=owner,born=born,boost=boost,phase='queued',original=sample.get('profile'),
                  until=now()+minutes*60,targets=selected,pending=[]))
        try:launch_guard(sid)
        except (OSError,Problem):
            save({})
            raise Problem('Independent user watchdog unavailable. No changes made.') from None
    for _ in range(150):
        s=read_state()
        check(s.get('sid')==sid,'The active session changed.')
        if s['phase']=='active':return 'Timed session active. '+str(len(units))+' app instances paused.'
        if s['phase']=='idle':raise Problem(s.get('warning') or 'Session ended during startup.')
        time.sleep(.1)
    restore(sid)
    raise Problem('Startup timed out. Restore requested.')

def restore(wanted=None):
    with lock():
        s=read_state();sid=s.get('sid')
        if not live(s) or (wanted and wanted!=sid):return 'No matching Turbo session is active.'
        s['cancel']=True;save(s)
    for _ in range(90):
        s=read_state()
        if s.get('sid')!=sid or not live(s):return 'Turbo ended. Original app instances restored.'
        if not s.get('watcher_start') or start_time(s['watcher'])!=s['watcher_start']:
            unwind(sid)
            return 'Recovered the saved session.'
        time.sleep(.1)
    raise Problem('Restore pending. Check the user session and try Restore again.')

class Parser(argparse.ArgumentParser):
    def error(self,message):raise Problem('Invalid arguments. Use status, profile, turbo or restore.')

def on_signal(*_):
    global stop_requested
    stop_requested=True

def command(args):
    parser=Parser(add_help=False,allow_abbrev=False)
    parser.add_argument('action',choices=('status','profile','turbo','restore','_watch'))
    parser.add_argument('name',nargs='?')
    parser.add_argument('--owner',type=int)
    parser.add_argument('--minutes',type=int,default=60)
    parser.add_argument('--unit',action='append',default=[])
    parser.add_argument('--no-boost',action='store_true')
    a=parser.parse_args(args)
    if a.action!='turbo':
        check(len(args)==(2 if a.action in ('profile','_watch') else 1),'Unexpected command options.')
    if a.action=='status':return status()
    if a.action=='profile':check(a.name in PROFILES,'Select a supported power profile.')
    check(UID!=0 and UID==os.geteuid(),'Use your normal desktop account.')
    if a.action=='profile':message=profile(a.name)
    elif a.action=='turbo':
        check(a.owner and 1<a.owner<2**31 and not a.name,'Provide the owning window PID.')
        message=turbo(a.owner,a.minutes,a.unit,not a.no_boost)
    elif a.action=='restore':message=restore()
    else:
        check(re.fullmatch('[0-9a-f]{24}',a.name or '') and
              text(Path('/proc/self/cgroup')).endswith('/dev-utilities-watch-'+a.name+'.service'),
              'Only the session watchdog can run this operation.')
        for sig in (signal.SIGTERM,signal.SIGINT):signal.signal(sig,on_signal)
        watch(a.name)
        message='Watchdog finished.'
    return dict(ok=True,message=message)

if __name__=='__main__':
    os.umask(0o077)
    try:
        result=command(sys.argv[1:])
    except Problem as exc:
        result=dict(ok=False,error=str(exc))
    except (OSError,ValueError,IndexError,KeyError,TypeError):
        result=dict(ok=False,error='Could not safely read user session information. Check systemd and permissions.')
    print(json.dumps(result,ensure_ascii=False))
    sys.exit(0 if result['ok'] else 1)
