#!/usr/bin/python3
"""DEV UTILITIES. Hardware telemetry, diagnostics, HUD, local Ollama AI, and asynchronous power/Turbo controller."""
from __future__ import annotations
import sys, os, time, math, json, tempfile, shutil, threading
if os.environ.get('DISPLAY') and not os.environ.get('QT_QPA_PLATFORM'):
    os.environ['QT_QPA_PLATFORM']='xcb;wayland'
from collections import deque
from pathlib import Path
from PyQt6.QtCore import QEvent, Qt, QTimer, QProcess, QThread, pyqtSignal, QSize, QPointF, QRectF
from PyQt6.QtGui import (
    QColor,QBrush,QPen,QIcon,QPixmap,QPainter,QPainterPath,QLinearGradient,
    QKeySequence,QShortcut,QFont)
from PyQt6.QtWidgets import (
    QApplication,QMainWindow,QWidget,QFrame,QLabel,QPushButton,QButtonGroup,QHBoxLayout,
    QVBoxLayout,QGridLayout,QStackedWidget,QMessageBox,QInputDialog,QLineEdit,QComboBox,
    QSpinBox,QDoubleSpinBox,QCheckBox,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,
    QPlainTextEdit,QProgressBar,QScrollArea,QSizePolicy)

HERE=Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0,str(HERE))

from telemetry_models import (
    REFRESH_MODES,
    OverlayPreferencesStore,
    format_rate,
    format_uptime,
    normalize_refresh_mode,
)
from telemetry_core import (
    AlertEngine,
    FreezeProfileManager,
    ProcessHistoryTracker,
    SystemMonitor,
    TelemetryHistory,
    is_target_freeze_protected,
    write_live_telemetry_cache,
)
from ai_engine import AiEngineManager
from utilities_pages import (
    ALIGN_C,
    ALIGN_L,
    AlertsDiagnosticsTab,
    GpuCoolingTab,
    LocalAiTab,
    NetworkTab,
    ProcessesTab,
    StorageTab,
    SystemCpuTab,
    _badge_css,
    set_css,
    set_text,
    sync_table,
)
from utilities_hud import HudOverlay

CONTROL=HERE/'utilityctl.py'
ICON=HERE/'dev-utilities.svg'
PREFS=Path(os.environ.get('XDG_CONFIG_HOME') or Path.home()/'.config')/'dev-utilities'/'profiles.json'
DARK=dict(bg='#101620',panel='#192331',field='#111b29',raised='#253449',border='#314257',
          ink='#edf3fc',muted='#aabbd0',soft='#173e3e',accent='#73e5c6',blue='#9cbfff',
          iris='#c6abff',amber='#ffcb85',warn='#ffaca1',badbg='#48282c')
LIGHT=dict(bg='#f1f5fa',panel='#ffffff',field='#f6f8fb',raised='#e3ebfa',border='#c7d4e2',
           ink='#14263c',muted='#4c6079',soft='#d8f2ec',accent='#026f5c',blue='#305dbb',
           iris='#7650af',amber='#965a00',warn='#a43628',badbg='#ffe7e3')
SYMBOLS={
 'power-saver':'<path d="M20 3C15 7 5 3 4 13c0 6 7 8 12 4 4-3 4-9 4-14ZM3 21l10-10"/>',
 'balanced':'<path d="M3 6h7m4 0h7M3 12h12m4 0h2M3 18h3m4 0h11"/><circle cx="12" cy="6" r="2"/><circle cx="17" cy="12" r="2"/><circle cx="8" cy="18" r="2"/>',
 'performance':'<path d="M3 18a10 10 0 1 1 18 0M5 18h14M12 15l5-7"/><circle cx="12" cy="15" r="1.5"/>',
 'turbo':'<path d="M14 2 4 14h7l-1 8 10-13h-7l1-7Z"/>',
 'cpu':'<rect x="5" y="5" width="14" height="14" rx="3"/><rect x="9" y="9" width="6" height="6" rx="1"/><path d="M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3M19 9h3m-3 6h3"/>',
 'gpu':'<rect x="2" y="5" width="20" height="13" rx="2"/><path d="M6 18v2h9v-2M16 9h2m-2 4h2"/><circle cx="9" cy="11.5" r="3.6"/>',
 'ram':'<rect x="2" y="6" width="20" height="12" rx="2"/><path d="M6 10v4m4-4v4m4-4v4m4-4v4M7 18v2m5-2v2m5-2v2"/>',
 'refresh':'<path d="M20 11a8 8 0 1 0-1 5M20 5v6h-6"/>',
 'light':'<path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1"/><circle cx="12" cy="12" r="5"/>',
 'dark':'<path d="M12 3a9 9 0 1 0 9 10A8 8 0 0 1 12 3Z"/>',
 'focus':'<path d="M9 3H4v5m11-5h5v5M4 16v5h5m6 0h5v-5"/><circle cx="12" cy="12" r="4"/>',
 'save':'<path d="M5 3h11l5 5v12H3V3h2ZM7 3v6h8V3m-8 17v-7h10v7"/>',
 'restore':'<path d="M4 5v6h6M4 11a8 8 0 1 1 2 7M12 8v5l4 2"/>',
 'activity':'<path d="M2 13h5l3-8 4 14 3-8 2 2h3"/>',
 'list':'<path d="m3 6 2 2 3-4m-5 9 2 2 3-4M12 6h9m-9 7h9M3 20h18"/>',
 'folder':'<path d="M3 7V4h7l2 3h9v12H3V7h18"/>',
 'drive':'<rect x="2" y="13" width="20" height="7" rx="2"/><path d="M5 13 7 4h10l2 9M6 16.5h.01M10 16.5h.01"/>',
 'network':'<circle cx="12" cy="12" r="9"/><path d="M3.5 9h17M3.5 15h17M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',
 'layers':'<path d="M12 2 2 7l10 5 10-5-10-5ZM2 17l10 5 10-5M2 12l10 5 10-5"/>',
 'shield':'<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Zm0-13v4m0 4h.01"/>',
 'bot':'<rect x="3" y="8" width="18" height="12" rx="3"/><path d="M12 3v5M9 3h6M8.5 13.5h.01M15.5 13.5h.01M9 17h6"/>',
 'hud':'<rect x="2" y="4" width="20" height="16" rx="2"/><rect x="12" y="11" width="7" height="6" rx="1"/>',
}
TAB_SPECS=(
 ('Overview','activity','Ctrl+1'),
 ('Pause list','list','Ctrl+2'),
 ('Profiles','folder','Ctrl+3'),
 ('System & CPU','cpu','Ctrl+4'),
 ('GPU & Cooling','gpu','Ctrl+5'),
 ('Storage','drive','Ctrl+6'),
 ('Network','network','Ctrl+7'),
 ('Processes','layers','Ctrl+8'),
 ('Alerts & Diag','shield','Ctrl+9'),
 ('Local AI','bot','Ctrl+0'),
)
MODES=('power-saver','balanced','performance','turbo')
NAMES=dict(zip(MODES,('Eco','Balanced','Performance','Turbo')))
DESCRIBE={
 'power-saver':'Lower power use for battery life or quieter work. Apps keep running.',
 'balanced':'Let Linux adjust power as your workload changes. Apps keep running.',
 'performance':'Prioritize speed where supported. This may increase heat and fan noise. Apps keep running.',
 'turbo':'Run a timed performance session. Only checked items pause. Restore early or let the timer finish.'}
MODE_COLORS=('accent','blue','iris','amber')
ROLE=Qt.ItemDataRole.UserRole
CENTER=Qt.AlignmentFlag.AlignCenter
def numeric(v):
    return isinstance(v,(int,float)) and math.isfinite(v) and not isinstance(v,bool)
def fmt(v,suffix='',places=0):
    return f'{v:,.{places}f}'+suffix if numeric(v) else '—'
def gb(v):
    return fmt(v/1024,' GiB',1) if numeric(v) else '—'
def share(a,b):
    return a*100/b if numeric(a) and numeric(b) and b>0 else None
def mode_name(key):
    return NAMES.get(key,key if isinstance(key,str) and key else '—')
def sym(key,color,size=20):
    svg=f'<svg width="{size*2}" height="{size*2}" viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg"><g fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">{SYMBOLS[key]}</g></svg>'
    p=QPixmap();p.loadFromData(svg.encode(),'SVG');p.setDevicePixelRatio(2)
    return QIcon(p)
def line(owner,vertical=False,margin=0,gap=8):
    r=(QVBoxLayout if vertical else QHBoxLayout)(owner)
    r.setContentsMargins(margin,margin,margin,margin);r.setSpacing(gap)
    return r
def frame(name='',v=False,m=0,gap=8):
    w=QFrame();w.setObjectName(name);return w,line(w,v,m,gap)
def label(text='',kind='',wrap=False):
    w=QLabel();w.setTextFormat(Qt.TextFormat.PlainText);w.setText(text);w.setObjectName(kind);w.setWordWrap(wrap)
    return w
def click(text,handler,kind='',hint=''):
    w=QPushButton(text);w.setObjectName(kind)
    w.setAccessibleName(hint or text);w.setToolTip(hint or text)
    w.setCursor(Qt.CursorShape.PointingHandCursor);w.clicked.connect(lambda _:handler())
    return w
def yesno(v):return 'Yes' if v is True else 'No' if v is False else 'Unavailable'

class Spark(QWidget):
    """Use only sampled values. Gaps in telemetry produce gaps in the trace."""
    def __init__(self,name,shade):
        super().__init__();self.setMinimumHeight(42);self.setMaximumHeight(180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Expanding)
        self.name=name;self.shade=shade;self.colors=DARK
        self.samples=deque(maxlen=24)
        self.setAccessibleName(name+' utilization history')
    def add(self,value):
        self.samples.append(value if numeric(value) else None)
        real=[v for v in self.samples if v is not None]
        msg=(f'{self.name}   ·   {len(real)} readings   ·   Low {min(real):.0f}%   ·   High {max(real):.0f}%'
             if real else 'Waiting for readings')
        self.setToolTip(msg);self.setAccessibleDescription(msg);self.update()
    def paintEvent(self,e):
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w,h=max(1,self.width()-8),max(1,self.height()-9)
        p.setPen(QPen(QColor(self.colors['border']),1))
        for tick in (0,.5,1):p.drawLine(QPointF(3,4+h*tick),QPointF(w+4,4+h*tick))
        col=QColor(self.colors[self.shade]);shade=QLinearGradient(0,0,0,self.height())
        base=QColor(col);base.setAlpha(92);shade.setColorAt(0,base);base.setAlpha(6);shade.setColorAt(1,base)
        run=[]
        def draw():
            if not run:return
            path=QPainterPath(run[0])
            for point in run[1:]:path.lineTo(point)
            fill=QPainterPath(path);fill.lineTo(run[-1].x(),h+4);fill.lineTo(run[0].x(),h+4);fill.closeSubpath()
            p.fillPath(fill,QBrush(shade));p.setPen(QPen(col,2.25))
            p.setBrush(Qt.BrushStyle.NoBrush);p.drawPath(path);p.setBrush(col);p.drawEllipse(run[-1],2.3,2.3)
            run.clear()
        n=len(self.samples)
        for i,val in enumerate(self.samples):
            if val is None:draw();continue
            run.append(QPointF(4+w*(i/(n-1) if n>1 else 1),4+h*(1-min(100,max(0,val))/100)))
        draw();p.end()

class Metric(QFrame):
    def __init__(self,name,key,color):
        super().__init__();self.setObjectName('panel');self.key,self.color=key,color
        layout=line(self,True,15,4)
        header,h=frame();self.logo=label();h.addWidget(self.logo);h.addWidget(label(name,'cardTitle'));h.addStretch()
        self.figure=label('—','metric');h.addWidget(self.figure);layout.addWidget(header)
        self.chart=Spark(name,color);layout.addWidget(self.chart,1)
        self.one=label('—','data',True);self.two=label('—','muted',True)
        for v in (self.one,self.two):
            v.setMinimumWidth(90);layout.addWidget(v)
    def theme(self,c):
        self.chart.colors=c;self.chart.update()
        self.logo.setPixmap(sym(self.key,c[self.color]).pixmap(22,22))
        set_css(self.figure,'color:'+c[self.color])
    def display(self,value,first,second):
        set_text(self.figure,fmt(value,'%'));self.chart.add(value)
        set_text(self.one,first);set_text(self.two,second)

class Controller(QProcess):
    """Exactly one asynchronous command. The interface stays responsive during long restores."""
    def __init__(self,parent,path,args,callback):
        super().__init__(parent);self.callback=callback;self.result=b''
        self.done=False;self.timedout=False
        self.setProgram(sys.executable or '/usr/bin/python3');self.setArguments(['-IB',str(path),*args])
        self.readyReadStandardOutput.connect(self.consume)
        self.readyReadStandardError.connect(self.readAllStandardError)
        self.finished.connect(self.complete)
        self.errorOccurred.connect(self.error_occurred)
        self.timer=QTimer(self);self.timer.setSingleShot(True);self.timer.timeout.connect(self.expire)
        self.timer.start(19000 if args[0]=='status' else 120000)
    def expire(self):
        self.timedout=True;self.kill()
    def consume(self):
        self.result+=bytes(self.readAllStandardOutput())
    def error_occurred(self,kind):
        if kind==self.ProcessError.FailedToStart:self.complete(-1)
    def complete(self,code,*args):
        if self.done:return
        self.done=True;self.timer.stop();self.consume()
        try:
            data=json.loads(self.result)
            if not isinstance(data,dict) or not isinstance(data.get('ok'),bool):raise ValueError()
            if code!=0 and data['ok']:raise ValueError()
        except (ValueError,UnicodeError):
            data={'ok':False,'error':'The controller did not return a usable reading. Check utilityctl.py and refresh.'}
        if self.timedout:data={'ok':False,'error':'Controller timed out. Refresh before retrying to check what changed.'}
        self.callback(data);self.deleteLater()

class TelemetryWorker(QThread):
    """Non-blocking background collector for SystemSnapshot and process list."""
    readingReady=pyqtSignal(object,object)
    def __init__(self,monitor:SystemMonitor,interval_s:float=1.0,parent=None):
        super().__init__(parent)
        self.monitor=monitor
        self.interval_s=max(0.5,float(interval_s))
        self._stop_evt=threading.Event()
        self._wake_evt=threading.Event()
        self.fast_processes=False
        self.low_resource=False
    def set_rate(self,interval_s:float,low_resource:bool=False):
        prev=self.interval_s
        self.interval_s=max(0.5,float(interval_s))
        self.low_resource=bool(low_resource)
        if self.interval_s<prev:self.wake()
    def wake(self):
        self._wake_evt.set()
    def stop(self):
        self._stop_evt.set();self._wake_evt.set()
    def run(self):
        tick=0
        while not self._stop_evt.is_set():
            started=time.monotonic()
            try:
                snap=self.monitor.collect_snapshot(lightweight=self.low_resource)
            except Exception:
                snap=None
            if self._stop_evt.is_set():break
            procs=None
            if not self.low_resource and (self.fast_processes or (tick%2==0)):
                try:
                    procs=self.monitor.collect_processes()
                except Exception:
                    procs=None
            if self._stop_evt.is_set():break
            if snap is not None:
                self.readingReady.emit(snap,procs)
            tick+=1
            wait_s=max(0.05,self.interval_s-(time.monotonic()-started))
            self._wake_evt.wait(wait_s)
            self._wake_evt.clear()

class Utilities(QMainWindow):
    def __init__(self,controller=CONTROL,settings=PREFS,auto=True):
        super().__init__();self.setWindowTitle('DEV UTILITIES')
        self.setWindowIcon(QIcon(str(ICON)))
        self.controller=Path(controller);self.settings=Path(settings);self.read_failed=False
        self.auto_telemetry=bool(auto)
        self.pref=self.read_settings();self.light=self.pref.get('theme')=='light'
        self.data={};self.seen=0;self.capable=False;self.cpu_base=None
        self.picks=set();self.mode=None;self.selecting=False;self.owns=False;self.last=None
        self.poll_job=None;self.job=None;self.closing=False;self.confirming=False
        self.profile_names=[];self.symbols={};self.controls={};self.keys=[]

        # Extended hardware monitor, alert engine, history trackers, local Ollama AI & HUD
        self.system_monitor=SystemMonitor()
        self.telemetry_history=TelemetryHistory(maxlen=60)
        self.process_history=ProcessHistoryTracker(max_points=40)
        self.alert_engine=AlertEngine(notify_fn=self._send_desktop_alert if self.auto_telemetry else None)
        self.ai_manager=AiEngineManager()
        fp_cfg=(self.settings.parent/'freeze_profiles.json') if self.settings!=PREFS else None
        fp_sess=(self.settings.parent/'freeze_profile_session.json') if self.settings!=PREFS else None
        self.freeze_manager=FreezeProfileManager(config_path=fp_cfg,session_path=fp_sess)
        self._fp_services_loaded=False
        self.latest_snapshot=None
        self.latest_processes=[]
        self.latest_alerts=[]
        self._last_cache_write=0.0
        self.hud_overlay=None
        self.telemetry_worker=None
        self._hud_only_mode=False
        self._active_interval_s=1.0
        self._refresh_mode=normalize_refresh_mode(self.pref.get('refresh_mode'))

        self.host_page=QWidget();self.setCentralWidget(self.host_page)
        self.layout_main=line(self.host_page,True,18,10)
        self.setup_header()
        self.stack=QStackedWidget();self.layout_main.addWidget(self.stack,1)
        self.overview();self.pause_page();self.profile_page();self.extended_pages();self.bottom()
        self.timer=QTimer(self);self.timer.setInterval(3200);self.timer.timeout.connect(self.refresh)
        self.clock=QTimer(self);self.clock.setInterval(1000);self.clock.timeout.connect(self.tick)
        self.clock.start()
        self.setMinimumSize(660,535);self.resize(1190,809)
        self.style_ui();self.page(0);self.update_controls()
        shortcuts=[
            ('Ctrl+1',lambda:self.page(0)),('Ctrl+2',lambda:self.page(1)),('Ctrl+3',lambda:self.page(2)),
            ('Ctrl+4',lambda:self.page(3)),('Ctrl+5',lambda:self.page(4)),('Ctrl+6',lambda:self.page(5)),
            ('Ctrl+7',lambda:self.page(6)),('Ctrl+8',lambda:self.page(7)),('Ctrl+9',lambda:self.page(8)),
            ('Ctrl+0',lambda:self.page(9)),('Ctrl+H',self.toggle_hud),
            ('F5',self.refresh),('Ctrl+F',self.filter_focus),
        ]
        for key,func in shortcuts:
            shortcut=QShortcut(QKeySequence(key),self);shortcut.activated.connect(func);self.keys.append(shortcut)
        app_inst=QApplication.instance()
        if app_inst is not None:app_inst.aboutToQuit.connect(self._cleanup_aux_windows)
        if self.read_failed:self.note('Saved profiles could not be read. Existing files were left untouched.',True)
        if auto:
            self.timer.start();QTimer.singleShot(0,self.refresh)
            self.start_telemetry_worker()
    def start_telemetry_worker(self):
        if self.telemetry_worker is not None:return
        self.telemetry_worker=TelemetryWorker(self.system_monitor,interval_s=1.0,parent=self)
        self.telemetry_worker.readingReady.connect(self.ingest_telemetry)
        self.telemetry_worker.start()
    def stop_telemetry_worker(self):
        w=self.telemetry_worker
        self.telemetry_worker=None
        if w is not None:
            try:w.readingReady.disconnect(self.ingest_telemetry)
            except Exception:pass
            w.stop()
            w.wait(2500)
    def _send_desktop_alert(self,record):
        notify_bin=shutil.which('notify-send')
        if not notify_bin:return
        urg='critical' if getattr(record,'severity','')=='CRIT' else 'normal'
        title=f"DEV UTILITIES · {getattr(record,'severity','WARN')} {getattr(record,'category','Alert')}"
        QProcess.startDetached(notify_bin,['-a','DEV UTILITIES','-u',urg,title,str(getattr(record,'message',''))])
    def read_settings(self):
        if not self.settings.exists():return {}
        try:
            data=json.loads(self.settings.read_bytes())
            if not isinstance(data,dict) or not isinstance(data.get('presets',{}),dict):raise ValueError()
            for k,v in data.get('presets',{}).items():
                if not isinstance(v,dict) or not v.get('mode') in MODES or not isinstance(v.get('minutes'),int) or not isinstance(v.get('units'),list) or not all(isinstance(u,str) for u in v['units']):raise ValueError()
            return data
        except (ValueError,OSError):self.read_failed=True;return {}
    def save_settings(self):
        if self.read_failed:
            self.note('Saved profiles are unreadable. The original file was preserved.',True);return False
        try:
            p=self.settings
            p.parent.mkdir(mode=0o700,exist_ok=True,parents=True)
            if p.is_symlink() or p.parent.is_symlink():raise OSError('Unexpected settings path')
            with tempfile.NamedTemporaryFile(mode='w',dir=p.parent,encoding='utf8',delete=False) as f:
                json.dump(self.pref,f,ensure_ascii=False,indent=2);f.flush();os.fsync(f.fileno())
            os.replace(f.name,p);return True
        except OSError:self.note('Unable to save settings on this computer.',True);return False
    def iconbutton(self,text,fn,icon,kind='',hint=''):
        w=click(text,fn,kind,hint);self.symbols[w]=icon;return w
    def setup_header(self):
        header,h=frame()
        self.badge=label();self.badge.setPixmap(QIcon(str(ICON)).pixmap(47,47));h.addWidget(self.badge)
        h.addWidget(label('DEV UTILITIES','brand'))
        self.host=label('Connecting…','badge');h.addWidget(self.host)
        self.alert_btn=click('Alerts',lambda:self.page(8),'alertPill','View active hardware alerts and diagnostics')
        self.alert_btn.hide();h.addWidget(self.alert_btn)
        h.addStretch()
        self.when=label('','muted');h.addWidget(self.when)
        self.rate_combo=QComboBox()
        self.rate_combo.setToolTip('Telemetry update interval (Auto lowers CPU use in floating HUD mode and speeds up when full window or HUD is open)')
        self.rate_combo.setAccessibleName('Telemetry update interval')
        for r_key,r_lbl in REFRESH_MODES:
            self.rate_combo.addItem(r_lbl,r_key)
        r_idx=self.rate_combo.findData(self._refresh_mode)
        if r_idx>=0:self.rate_combo.setCurrentIndex(r_idx)
        self.rate_combo.currentIndexChanged.connect(self._on_rate_combo_changed)
        h.addWidget(self.rate_combo)
        self.hud_btn=self.iconbutton('  HUD',self.toggle_hud,'hud','outlined','Toggle floating always-on-top HUD overlay   Ctrl+H')
        self.hud_btn.setCheckable(True);h.addWidget(self.hud_btn)
        self.hud_only_btn=click('HUD Only',self.enter_hud_only,'soft','Minimize main window into low-resource floating HUD')
        h.addWidget(self.hud_only_btn)
        self.ref=self.iconbutton('',self.refresh,'refresh','soft','Refresh readings   F5');h.addWidget(self.ref)
        self.theme_btn=self.iconbutton('',self.switch_theme,'light','soft','Switch dark or light mode');h.addWidget(self.theme_btn)
        self.layout_main.addWidget(header)

        nav_box,nv=frame('',True,0,4)
        row1_w,r1=frame('',False,0,4)
        row2_w,r2=frame('',False,0,4)
        self.nav=[]
        for i,(name,icon,shortcut_txt) in enumerate(TAB_SPECS):
            b=self.iconbutton(' '+name,lambda i=i:self.page(i),icon,'tab',name+'   '+shortcut_txt)
            b.setCheckable(True)
            self.nav.append(b)
            (r1 if i<5 else r2).addWidget(b)
        r1.addStretch()
        r2.addStretch()
        self.ai=self.iconbutton(' AI focus',self.ai_focus,'focus','outlined','Prepare a timed Turbo session. You choose what may pause.')
        r2.addWidget(self.ai)
        nv.addWidget(row1_w);nv.addWidget(row2_w)
        self.layout_main.addWidget(nav_box)
    def overview(self):
        self.over_scroll=QScrollArea();self.over_scroll.setWidgetResizable(True);self.stack.addWidget(self.over_scroll)
        root=QWidget();self.over_scroll.setWidget(root)
        page=line(root,True,0,10)
        self.stats,self.grid=frame()
        self.cards=[Metric('CPU','cpu','blue'),Metric('GPU','gpu','accent'),Metric('Memory','ram','iris')]
        for card in self.cards:self.grid.addWidget(card,1)
        page.addWidget(self.stats,1)
        sensors,s=frame('panel',False,13,12)
        self.sensors=label('Waiting for temperature and clock data…','muted',True)
        self.sensors.setToolTip('Thermal slowdown indicators come from the GPU driver. Unsupported readings are unavailable and appear as —.')
        self.sensor_row=s
        s.addWidget(self.sensors,1)
        self.cpu_thermal=label('','badge');self.cpu_thermal.hide()
        self.cpu_thermal.setAlignment(CENTER);s.addWidget(self.cpu_thermal)
        self.thermal=label('—','badge');self.thermal.setAlignment(CENTER);s.addWidget(self.thermal)
        tip=('CPU thermal slowdown since the previous valid reading. Events and elapsed milliseconds '
             'come from one Intel processor package, sampled once to avoid counting each core twice. '
             'Missing or reset counters are omitted. A zero shows no change in that counter. '
             'Thermal protection stays enabled.')
        self.cpu_thermal.setToolTip(tip);self.cpu_thermal.setAccessibleDescription(tip)
        self.cards[0].one.setToolTip(tip)
        page.addWidget(sensors)

        io_card,io_lay=frame('panel',False,11,10)
        self.io_summary=label('Disk I/O   —     ·     Network   —     ·     Gateway RTT   —     ·     Uptime   —','small',True)
        self.io_summary.setMinimumWidth(90)
        io_lay.addWidget(self.io_summary,1)
        page.addWidget(io_card)

        self.tune,t=frame('panel',True,15,11)
        title,h=frame();h.addWidget(label('Power mode','cardTitle'));h.addStretch()
        self.actual=label('Current   —','muted');h.addWidget(self.actual)
        t.addWidget(title);self.options,self.mode_layout=frame(gap=8)
        self.group=QButtonGroup(self)
        for key in MODES:
            b=self.iconbutton('  '+NAMES[key],lambda m=key:self.select_mode(m),key,'mode',DESCRIBE[key])
            b.setCheckable(True);self.group.addButton(b);self.mode_layout.addWidget(b,1);self.controls[key]=b
        t.addWidget(self.options)
        self.explainer=label('Select a mode to see how it works.','muted',True);t.addWidget(self.explainer)
        self.session_choices,row=frame()
        row.addWidget(label('Auto-restore','small'));self.minutes=QSpinBox()
        self.minutes.setRange(5,120);self.minutes.setSingleStep(5);self.minutes.setValue(60)
        self.minutes.setSuffix(' min');self.minutes.setAccessibleName('Restore after this many minutes')
        self.minutes.valueChanged.connect(self.update_controls);row.addWidget(self.minutes)
        self.keep=QCheckBox('Keep current power profile')
        self.keep.setToolTip('Pause the checked items without switching Linux to Performance.')
        self.keep.toggled.connect(self.update_controls);row.addWidget(self.keep)
        row.addStretch();t.addWidget(self.session_choices)
        self.tips=label('','warning',True);t.addWidget(self.tips)
        page.addWidget(self.tune)
    def pause_page(self):
        panel,p=frame('panel',True,15,9);self.stack.addWidget(panel)
        title,t=frame()
        t.addWidget(label('Choose what to pause','cardTitle'),1)
        self.choose_all=click('Check eligible',self.all_eligible,'outlined','Select all eligible units in this filtered view')
        self.clear_btn=click('Clear all',self.clear_all)
        t.addWidget(self.choose_all);t.addWidget(self.clear_btn);p.addWidget(title)
        self.pause_hint=label('Choose up to eight items. Turbo pauses activity but keeps memory allocated. Protected items stay running.','muted',True);p.addWidget(self.pause_hint)
        filters,f=frame()
        self.query=QLineEdit();self.query.setPlaceholderText('Find an app or service…');self.query.setClearButtonEnabled(True)
        self.query.textChanged.connect(self.populate);f.addWidget(self.query,1)
        self.view=QComboBox();self.view.addItems(['All items','Eligible','Checked','Protected','Paused'])
        self.view.currentIndexChanged.connect(self.populate);self.view.setAccessibleName('Filter the pause list');f.addWidget(self.view)
        p.addWidget(filters)
        table=self.table=QTableWidget(0,5)
        table.setHorizontalHeaderLabels(['App or service','Type','CPU','RAM','State'])
        table.setAccessibleName('Items to pause in Turbo. Press Space to toggle an eligible selected row.')
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows);table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers);table.setShowGrid(False)
        table.setWordWrap(False);table.verticalHeader().hide();table.verticalHeader().setDefaultSectionSize(39)
        head=table.horizontalHeader();head.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft|Qt.AlignmentFlag.AlignVCenter)
        head.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents);head.setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch)
        head.setMinimumSectionSize(69)
        table.itemChanged.connect(self.check_changed);table.itemSelectionChanged.connect(self.reason)
        self.list_stack=QStackedWidget();self.list_stack.addWidget(table)
        self.empty=label('Waiting for the controller…','muted',True);self.empty.setAlignment(CENTER);self.list_stack.addWidget(self.empty)
        p.addWidget(self.list_stack,1)
        self.reason_label=label('Select a row to see why it can or cannot pause.','muted',True)
        self.reason_label.setMinimumHeight(34);p.addWidget(self.reason_label)
        foot,r=frame();self.counts=label('','small',True);r.addWidget(self.counts,1)
        self.review_btn=click('Review Turbo  →',self.review_turbo,'outlined');r.addWidget(self.review_btn);p.addWidget(foot)
    def profile_page(self):
        prof_scroll=QScrollArea();prof_scroll.setWidgetResizable(True);self.stack.addWidget(prof_scroll)
        prof_host=QWidget();prof_scroll.setWidget(prof_host)
        outer=line(prof_host,True,0,11)

        # Card 1: Studio / Gamer / Developer & Custom App/Service Freeze Profile Manager
        fp_panel,fp=frame('panel',True,15,9)
        fp_top,ft=frame('',False,0,8)
        ft.addWidget(label('App & Service Freeze Profiles  (Studio · Gamer · Developer)','cardTitle'))
        self.fp_status_badge=label('Idle · All apps running','badge')
        ft.addWidget(self.fp_status_badge)
        ft.addStretch(1)
        self.btn_fp_thaw=click('Thaw / Restore All',self._deactivate_freeze_profile,'outlined','Resume all frozen processes and thaw all frozen user services immediately')
        self.btn_fp_activate=click('Activate & Freeze Profile',self._activate_selected_freeze_profile,'primary','Switch to this profile and freeze its running apps & user services')
        ft.addWidget(self.btn_fp_thaw);ft.addWidget(self.btn_fp_activate)
        fp.addWidget(fp_top)

        fp_bar,fb=frame('',False,0,8)
        fb.addWidget(label('Profile','small'))
        self.fp_combo=QComboBox();self.fp_combo.setMinimumWidth(145)
        self.fp_combo.setAccessibleName('Freeze profile selector')
        self.fp_combo.currentIndexChanged.connect(lambda _=0:self._refresh_freeze_profile_ui(reload_combo=False))
        fb.addWidget(self.fp_combo)

        self.btn_fp_studio=click('Studio',lambda:self._select_freeze_profile_by_name('Studio'),'outlined','Select Studio freeze profile')
        self.btn_fp_gamer=click('Gamer',lambda:self._select_freeze_profile_by_name('Gamer'),'outlined','Select Gamer freeze profile')
        self.btn_fp_dev=click('Developer',lambda:self._select_freeze_profile_by_name('Developer'),'outlined','Select Developer freeze profile')
        for qb in (self.btn_fp_studio,self.btn_fp_gamer,self.btn_fp_dev):fb.addWidget(qb)

        fb.addWidget(label('Power','small'))
        self.fp_power_combo=QComboBox()
        for pm_key,pm_lbl in (('performance','Performance'),('balanced','Balanced'),('power-saver','Eco'),('keep','Keep Current')):
            self.fp_power_combo.addItem(pm_lbl,pm_key)
        self.fp_power_combo.currentIndexChanged.connect(self._on_fp_power_changed)
        fb.addWidget(self.fp_power_combo)

        self.btn_fp_new=click('+ New Profile…',self._create_new_freeze_profile,'outlined','Create a new custom app & service freeze profile')
        self.btn_fp_del=click('Delete',self._delete_selected_freeze_profile,'','Delete selected freeze profile')
        fb.addStretch(1)
        fb.addWidget(self.btn_fp_new);fb.addWidget(self.btn_fp_del)
        fp.addWidget(fp_bar)

        self.fp_desc_lbl=label('Right-click any process in the Processes tab or add running apps and user services below to freeze them when switching profiles.','muted',True)
        fp.addWidget(self.fp_desc_lbl)

        self.fp_table=QTableWidget(0,4)
        self.fp_table.setHorizontalHeaderLabels(['Target App / Service','Type','Identifier','Live System Status'])
        self.fp_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.fp_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.fp_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.fp_table.setShowGrid(False);self.fp_table.setWordWrap(False)
        self.fp_table.setMinimumHeight(135)
        self.fp_table.verticalHeader().hide();self.fp_table.verticalHeader().setDefaultSectionSize(31)
        fhead=self.fp_table.horizontalHeader()
        fhead.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft|Qt.AlignmentFlag.AlignVCenter)
        fhead.setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch)
        fhead.setSectionResizeMode(1,QHeaderView.ResizeMode.ResizeToContents)
        fhead.setSectionResizeMode(2,QHeaderView.ResizeMode.Stretch)
        fhead.setSectionResizeMode(3,QHeaderView.ResizeMode.ResizeToContents)
        fp.addWidget(self.fp_table,1)

        add_row1,ar1=frame('',False,0,8)
        ar1.addWidget(label('Running Apps','small'))
        self.fp_running_combo=QComboBox();self.fp_running_combo.setMinimumWidth(185)
        ar1.addWidget(self.fp_running_combo,1)
        self.btn_fp_add_app=click('+ Add App / Process',self._add_running_app_to_fp,'outlined','Add selected running user process to this freeze profile')
        ar1.addWidget(self.btn_fp_add_app)

        ar1.addWidget(label('User Services','small'))
        self.fp_service_combo=QComboBox();self.fp_service_combo.setMinimumWidth(205)
        ar1.addWidget(self.fp_service_combo,1)
        self.btn_fp_reload_svc=click('↻',self._reload_fp_services_combo,'','Refresh running systemd --user services')
        self.btn_fp_add_svc=click('+ Add Service',self._add_user_service_to_fp,'outlined','Add selected systemd --user service to this freeze profile')
        ar1.addWidget(self.btn_fp_reload_svc);ar1.addWidget(self.btn_fp_add_svc)
        fp.addWidget(add_row1)

        add_row2,ar2=frame('',False,0,8)
        self.fp_custom_edit=QLineEdit()
        self.fp_custom_edit.setPlaceholderText('Add custom process name (e.g. blender, chrome, steam) or systemd user service (e.g. my-worker.service)…')
        self.fp_custom_edit.returnPressed.connect(self._add_custom_target_to_fp)
        ar2.addWidget(self.fp_custom_edit,1)
        self.fp_custom_kind=QComboBox()
        self.fp_custom_kind.addItem('App / Process','process')
        self.fp_custom_kind.addItem('User Service','service')
        ar2.addWidget(self.fp_custom_kind)
        self.btn_fp_add_custom=click('+ Add Custom',self._add_custom_target_to_fp,'outlined')
        self.btn_fp_rem_target=click('Remove Selected Item',self._remove_selected_fp_target)
        ar2.addWidget(self.btn_fp_add_custom);ar2.addWidget(self.btn_fp_rem_target)
        fp.addWidget(add_row2)
        outer.addWidget(fp_panel,1)

        # Card 2: Original Saved Timed Turbo Setups (100% preserved)
        panel,g=frame('panel',True,15,9)
        strip,s=frame();s.addWidget(label('Saved Timed Turbo Setups','cardTitle'),1)
        self.save_btn=self.iconbutton('  Save current setup',self.save_profile,'save','outlined','Save this selection, power mode and restore timer on this computer')
        s.addWidget(self.save_btn);g.addWidget(strip)
        g.addWidget(label('Save a mode, restore timer and selected units on this computer. Loading a profile shows a preview before anything changes.','muted',True))
        self.profile_pick=QComboBox();self.profile_pick.setAccessibleName('Saved profiles')
        self.profile_pick.currentIndexChanged.connect(self.describe_profile);g.addWidget(self.profile_pick)
        self.profile_doc=label('','profile',True);self.profile_doc.setAlignment(Qt.AlignmentFlag.AlignLeft|Qt.AlignmentFlag.AlignTop)
        self.profile_doc.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        sc=QScrollArea();sc.setWidgetResizable(True);sc.setMinimumHeight(88);sc.setWidget(self.profile_doc);g.addWidget(sc)
        buttons,b=frame()
        self.remove_btn=click('Delete profile',self.delete_profile)
        self.pick_btn=click('Load for review',self.load_profile,'outlined')
        b.addWidget(self.remove_btn);b.addStretch();b.addWidget(self.pick_btn);g.addWidget(buttons)
        g.addWidget(label('An app that restarts can receive a new unit name. Check the pause list after loading. Missing or protected units are skipped.','small',True))
        outer.addWidget(panel)
        self._refresh_freeze_profile_ui(reload_combo=True)
    def extended_pages(self):
        self.cpu_tab=SystemCpuTab()
        self.gpu_tab=GpuCoolingTab()
        self.storage_tab=StorageTab()
        self.network_tab=NetworkTab()
        self.processes_tab=ProcessesTab(
            terminate_fn=self.terminate_process,
            process_history=self.process_history,
            freeze_pid_fn=self.toggle_freeze_process,
            freeze_manager=self.freeze_manager,
            on_profiles_changed=self._on_freeze_profiles_modified,
            on_open_profiles_tab=self._open_freeze_profile_editor,
        )
        self.alerts_tab=AlertsDiagnosticsTab(
            alert_engine=self.alert_engine,
            ai_manager=self.ai_manager,
            freeze_manager=self.freeze_manager,
            ask_ai_callback=self._ask_ai_from_diagnostics,
        )
        for btn in (self.alerts_tab.btn_ack_all,self.alerts_tab.btn_clear_hist,self.alerts_tab.btn_save_thresh):
            btn.clicked.connect(lambda _=False:self._update_alert_badge())
        self.ai_tab=LocalAiTab(ai_manager=self.ai_manager)
        self.extended_tabs=[
            self.cpu_tab,
            self.gpu_tab,
            self.storage_tab,
            self.network_tab,
            self.processes_tab,
            self.alerts_tab,
            self.ai_tab,
        ]
        for w in (
            self.cpu_tab,
            self.gpu_tab,
            self.storage_tab,
            self.network_tab,
            self.processes_tab,
            self.alerts_tab,
            self.ai_tab,
        ):
            self.stack.addWidget(w)
    def terminate_process(self,pid:int,force:bool=False):
        res=self.system_monitor.terminate_process(int(pid),force=bool(force))
        self.note(res.message,not res.success)
        if self.telemetry_worker is not None:self.telemetry_worker.wake()
        return res
    def toggle_freeze_process(self,pid:int,freeze:bool=True):
        res=self.system_monitor.toggle_freeze_pid(int(pid),freeze=bool(freeze))
        self.note(res.message,not res.success)
        if self.telemetry_worker is not None:self.telemetry_worker.wake()
        return res
    def _ask_ai_from_diagnostics(self,prompt:str):
        self.page(9)
        if hasattr(self,'ai_tab'):
            self.ai_tab.question_edit.setText(prompt)
            self.ai_tab._on_ask_clicked()
    def _open_freeze_profile_editor(self,profile_name=None):
        self.page(2)
        if profile_name:self._select_freeze_profile_by_name(profile_name)
    def _on_freeze_profiles_modified(self,profile_name=None):
        self._refresh_freeze_profile_ui(reload_combo=True,select_name=profile_name)
    def _selected_fp_name(self)->str:
        return self.fp_combo.currentText().strip() if hasattr(self,'fp_combo') and self.fp_combo.currentIndex()>=0 else 'Studio'
    def _select_freeze_profile_by_name(self,name:str):
        idx=self.fp_combo.findText(name,Qt.MatchFlag.MatchFixedString)
        if idx<0:
            self.freeze_manager.reset_defaults()
            self._refresh_freeze_profile_ui(reload_combo=True,select_name=name)
            return
        self.fp_combo.setCurrentIndex(idx)
    def _reload_fp_services_combo(self):
        if not hasattr(self,'fp_service_combo'):return
        self.fp_service_combo.clear()
        svcs=self.freeze_manager.list_user_services() if self.auto_telemetry else []
        for s in svcs:
            if s.get('protected'):continue
            u_name=str(s['unit'])
            desc=str(s.get('description') or u_name)
            lbl=f"{u_name}  —  {desc[:44]}" if desc!=u_name else u_name
            self.fp_service_combo.addItem(lbl,u_name)
        if self.fp_service_combo.count()==0:
            for fallback_svc in ('app-org.kde.discover.notifier@autostart.service','tracker-miner-fs-3.service'):
                self.fp_service_combo.addItem(fallback_svc,fallback_svc)
        self._fp_services_loaded=True
    def _reload_fp_running_apps_combo(self):
        if not hasattr(self,'fp_running_combo'):return
        prev=self.fp_running_combo.currentData()
        my_user=os.environ.get('USER') or ''
        seen_names={}
        for p in self.latest_processes:
            if p.pid<=2 or p.pid==os.getpid() or p.status.lower()=='zombie':continue
            if my_user and p.username not in (my_user,'—'):continue
            prot,_why=is_target_freeze_protected('process',p.name,cmdline=p.cmdline,pid=p.pid)
            if prot:continue
            bucket=seen_names.setdefault(p.name,[0,0.0,0])
            bucket[0]+=1;bucket[1]+=p.cpu_percent;bucket[2]+=p.memory_rss_bytes
        self.fp_running_combo.blockSignals(True)
        self.fp_running_combo.clear()
        for pname in sorted(seen_names,key=lambda k:(-seen_names[k][1],-seen_names[k][2],k.lower())):
            cnt,cpu_sum,rss_sum=seen_names[pname]
            mib=rss_sum/(1024*1024)
            self.fp_running_combo.addItem(f"{pname}  ({cnt} proc · {cpu_sum:.1f}% CPU · {mib:.0f} MiB)",pname)
        if prev:
            p_idx=self.fp_running_combo.findData(prev)
            if p_idx>=0:self.fp_running_combo.setCurrentIndex(p_idx)
        self.fp_running_combo.blockSignals(False)
    def _refresh_freeze_profile_ui(self,*,reload_combo:bool=False,select_name=None):
        if not hasattr(self,'fp_combo'):return
        profs=self.freeze_manager.list_profiles()
        wanted=select_name or self._selected_fp_name()
        if reload_combo or self.fp_combo.count()!=len(profs):
            self.fp_combo.blockSignals(True)
            self.fp_combo.clear()
            for p in profs:self.fp_combo.addItem(p.name)
            idx=self.fp_combo.findText(wanted,Qt.MatchFlag.MatchFixedString)
            if idx>=0:self.fp_combo.setCurrentIndex(idx)
            self.fp_combo.blockSignals(False)
        cur_prof=self.freeze_manager.get_profile(self._selected_fp_name())
        if cur_prof is None and profs:cur_prof=profs[0]
        sess=self.freeze_manager.active_session_summary()
        act_name=sess.get('active_profile')
        tot_frz=int(sess.get('total_frozen') or 0)
        c=getattr(self,'colors',DARK)
        if act_name:
            set_text(self.fp_status_badge,f"ACTIVE: {act_name} · {tot_frz} frozen")
            set_css(self.fp_status_badge,_badge_css(c,'ok'))
        else:
            set_text(self.fp_status_badge,'Idle · All apps running')
            set_css(self.fp_status_badge,_badge_css(c,'muted'))
        self.btn_fp_thaw.setEnabled(bool(act_name))
        if cur_prof is None:return
        set_text(self.fp_desc_lbl,cur_prof.description or f"Freeze profile '{cur_prof.name}'.")
        self.fp_power_combo.blockSignals(True)
        pm_idx=self.fp_power_combo.findData(cur_prof.power_mode)
        if pm_idx>=0:self.fp_power_combo.setCurrentIndex(pm_idx)
        self.fp_power_combo.blockSignals(False)

        running_by_name={}
        stopped_by_name=set()
        for p in self.latest_processes:
            low=p.name.lower()
            running_by_name[low]=running_by_name.get(low,0)+1
            if p.status.lower()=='stopped':stopped_by_name.add(low)
        frozen_units_set={str(u).lower() for u in (sess.get('frozen_units') or ())}

        rows=[]
        row_cols=[]
        for t in cur_prof.targets:
            t_low=t.identifier.lower()
            if t.kind=='service':
                kind_lbl='User Service'
                if t_low in frozen_units_set:
                    st_txt='FROZEN (cgroup)';col_hex=c['amber']
                else:
                    st_txt='Configured service';col_hex=None
            else:
                kind_lbl='App / Process'
                cnt=running_by_name.get(t_low,0)
                if t_low in stopped_by_name:
                    st_txt=f'FROZEN ({cnt} PID)';col_hex=c['amber']
                elif cnt>0:
                    st_txt=f'Running ({cnt} PID)';col_hex=c['accent']
                else:
                    st_txt='Not currently running';col_hex=c['muted']
            rows.append(((t.display_label(),f"{t.kind}:{t.identifier}"),kind_lbl,t.identifier,st_txt))
            row_cols.append(col_hex)
        sync_table(self.fp_table,rows,col_alignments=(ALIGN_L,ALIGN_C,ALIGN_L,ALIGN_L),row_colors=row_cols,key_col=0)
        self._reload_fp_running_apps_combo()
        if not self._fp_services_loaded:
            self._reload_fp_services_combo()
    def _on_fp_power_changed(self,_idx:int=0):
        pm=self.fp_power_combo.currentData()
        if isinstance(pm,str):
            self.freeze_manager.set_profile_power_mode(self._selected_fp_name(),pm)
    def _create_new_freeze_profile(self):
        name,ok=QInputDialog.getText(self,'New Freeze Profile','Profile name (e.g. Streaming, Local AI, Focus):')
        if not ok or not name.strip():return
        created,msg=self.freeze_manager.create_profile(name.strip())
        self.note(msg,not created)
        if created:self._refresh_freeze_profile_ui(reload_combo=True,select_name=name.strip())
    def _delete_selected_freeze_profile(self):
        pname=self._selected_fp_name()
        if not pname:return
        if not self.confirm('Delete Freeze Profile',f'Remove freeze profile "{pname}"? Any frozen items in it will be thawed first.','Delete'):return
        ok,msg=self.freeze_manager.delete_profile(pname)
        self.note(msg,not ok)
        self._refresh_freeze_profile_ui(reload_combo=True)
    def _add_running_app_to_fp(self):
        pname=self.fp_running_combo.currentData()
        if not isinstance(pname,str) or not pname:
            self.note('No eligible running user process selected.',True);return
        ok,msg=self.freeze_manager.add_target(self._selected_fp_name(),'process',pname,pname)
        self.note(msg,not ok)
        self._refresh_freeze_profile_ui(reload_combo=False)
    def _add_user_service_to_fp(self):
        sname=self.fp_service_combo.currentData()
        if not isinstance(sname,str) or not sname:
            self.note('Select a user service first.',True);return
        ok,msg=self.freeze_manager.add_target(self._selected_fp_name(),'service',sname,sname)
        self.note(msg,not ok)
        self._refresh_freeze_profile_ui(reload_combo=False)
    def _add_custom_target_to_fp(self):
        ident=self.fp_custom_edit.text().strip()
        if not ident:return
        kind=self.fp_custom_kind.currentData() or 'process'
        if ident.endswith('.service') or ident.endswith('.scope'):kind='service'
        ok,msg=self.freeze_manager.add_target(self._selected_fp_name(),str(kind),ident,ident)
        self.note(msg,not ok)
        if ok:self.fp_custom_edit.clear()
        self._refresh_freeze_profile_ui(reload_combo=False)
    def _remove_selected_fp_target(self):
        row=self.fp_table.currentRow()
        if row<0:
            self.note('Select an app or service row in the profile table to remove.',True);return
        item=self.fp_table.item(row,0)
        raw=item.data(ROLE) if item is not None else None
        if not isinstance(raw,str) or ':' not in raw:return
        kind,ident=raw.split(':',1)
        ok,msg=self.freeze_manager.remove_target(self._selected_fp_name(),kind,ident)
        self.note(msg,not ok)
        self._refresh_freeze_profile_ui(reload_combo=False)
    def _activate_selected_freeze_profile(self):
        pname=self._selected_fp_name()
        prof=self.freeze_manager.get_profile(pname)
        if prof is None:return
        ok,msg=self.freeze_manager.activate_profile(pname)
        if ok and prof.power_mode in ('performance','balanced','power-saver') and self.capable and not self.active() and not self.job:
            avail=self.data.get('profiles') or []
            if prof.power_mode in avail and self.data.get('profile')!=prof.power_mode:
                if prof.power_mode!='performance' or not self.performance_block():
                    self.request(['profile',prof.power_mode])
        self.note(msg,not ok)
        if self.telemetry_worker is not None:self.telemetry_worker.wake()
        self._refresh_freeze_profile_ui(reload_combo=False)
    def _deactivate_freeze_profile(self):
        ok,msg=self.freeze_manager.deactivate_all()
        self.note(msg,not ok)
        if self.telemetry_worker is not None:self.telemetry_worker.wake()
        self._refresh_freeze_profile_ui(reload_combo=False)
    def power_summary(self)->str:
        prof=mode_name(self.data.get('profile')) if self.data else '—'
        ac=self.data.get('ac') if self.data else None
        ac_txt='AC power' if ac is True else ('Battery' if ac is False else 'Power source unknown')
        if self.active():
            rem=self.data.get('remaining_s')
            mins=max(0,int(rem)//60) if numeric(rem) else 0
            return f'Linux profile: {prof} · {ac_txt} · Turbo active ({mins} min remaining, {len(self.paused_units())} paused)'
        return f'Linux profile: {prof} · {ac_txt} · Turbo inactive'
    def power_cache_extra(self)->dict:
        if not self.data:return {}
        return {
            'power_profile':self.data.get('profile'),
            'available_profiles':self.data.get('profiles') or [],
            'ac_power':self.data.get('ac'),
            'turbo_active':bool(self.data.get('turbo')),
            'turbo_remaining_s':self.data.get('remaining_s'),
            'paused_units':list(self.data.get('paused') or []),
        }
    def ingest_telemetry(self,snapshot,processes=None):
        if self.closing or snapshot is None:return
        self.latest_snapshot=snapshot
        self.telemetry_history.record(snapshot)
        if processes is not None:
            self.latest_processes=list(processes)
            self.process_history.record(self.latest_processes)
        self.latest_alerts=self.alert_engine.evaluate(snapshot)
        now_m=time.monotonic()
        if self.auto_telemetry and (now_m-self._last_cache_write>=1.8):
            self._last_cache_write=now_m
            try:write_live_telemetry_cache(snapshot,self.latest_alerts,extra=self.power_cache_extra())
            except Exception:pass
        self._update_overview_io(snapshot)
        if self.auto_telemetry and self.capable and self.data and getattr(snapshot,'gpu',None) and snapshot.gpu.available:
            cur_g=self.data.get('gpu')
            if not cur_g or cur_g.get('util_pct') is None:
                self._refresh_overview_gpu_from_snapshot(snapshot.gpu)
        self._update_alert_badge()
        idx=self.stack.currentIndex()
        if idx==2:self._refresh_freeze_profile_ui(reload_combo=False)
        elif idx>=3:self._refresh_extended_tab(idx)
        if self.hud_overlay is not None and self.hud_overlay.isVisible():
            self.hud_overlay.update_telemetry(snapshot,self.telemetry_history)
    def _update_overview_io(self,snapshot):
        dio=getattr(snapshot,'disk_io',None)
        net=getattr(snapshot,'network',None)
        sysinfo=getattr(snapshot,'system',None)
        d_txt=(f'{format_rate(dio.read_bytes_per_sec)} R / {format_rate(dio.write_bytes_per_sec)} W'
               if dio is not None else '—')
        n_txt=(f'{format_rate(net.download_bytes_per_sec)} ↓ / {format_rate(net.upload_bytes_per_sec)} ↑'
               if net is not None else '—')
        lat=getattr(net,'latency',None) if net is not None else None
        rtt=getattr(lat,'rtt_ms',None) if lat is not None else None
        rtt_txt=f'{rtt:.1f} ms' if numeric(rtt) else (getattr(lat,'status','—') if lat is not None else '—')
        up_txt=format_uptime(getattr(sysinfo,'uptime_seconds',None) if sysinfo is not None else None)
        set_text(
            self.io_summary,
            f'Disk I/O   {d_txt}     ·     Network   {n_txt}     ·     Gateway RTT   {rtt_txt}     ·     Uptime   {up_txt}',
        )
    def _update_alert_badge(self):
        unack=self.alert_engine.unacknowledged_count()
        prefs=self.alert_engine.store.load() if hasattr(self.alert_engine,'store') else None
        show_banner=True if prefs is None else (bool(prefs.in_app_banner) and not bool(prefs.muted))
        if unack>0 and show_banner:
            has_crit=any(getattr(a,'severity','')=='CRIT' for a in self.latest_alerts)
            txt=f'⚠ {unack} alert'+('s' if unack!=1 else '')
            set_text(self.alert_btn,txt)
            fg=self.colors['warn'] if has_crit else self.colors['amber']
            bg=self.colors['badbg'] if has_crit else self.colors['raised']
            set_css(self.alert_btn,f'background:{bg};color:{fg};border:1px solid {fg};padding:5px 10px;border-radius:8px;font-weight:650;')
            if not self.alert_btn.isVisible():self.alert_btn.show()
        else:
            if self.alert_btn.isVisible():self.alert_btn.hide()
    def _refresh_extended_tab(self,idx:int):
        snap=self.latest_snapshot
        if idx==3:self.cpu_tab.update_data(snap,self.telemetry_history)
        elif idx==4:self.gpu_tab.update_data(snap,self.telemetry_history)
        elif idx==5:self.storage_tab.update_data(snap,self.telemetry_history)
        elif idx==6:self.network_tab.update_data(snap,self.telemetry_history)
        elif idx==7:self.processes_tab.update_data(self.latest_processes,self.process_history)
        elif idx==8:
            self.alerts_tab.update_data(
                snap,
                self.alert_engine,
                processes=self.latest_processes,
                power_profile=self.data.get('profile') if self.data else None,
            )
            self._update_alert_badge()
        elif idx==9:
            self.ai_tab.update_data(
                snap,
                processes=self.latest_processes,
                alerts=self.latest_alerts,
                power_summary=self.power_summary(),
            )
    def _ensure_hud(self):
        if self.hud_overlay is None:
            self.hud_overlay=HudOverlay(
                prefs_store=OverlayPreferencesStore(),
                colors=self.colors,
                on_close_callback=self._on_hud_closed,
                on_state_changed=self._on_hud_state_changed,
                on_open_main_callback=self.restore_from_hud,
            )
            self.hud_overlay.set_refresh_mode(self._refresh_mode)
        return self.hud_overlay
    def toggle_hud(self):
        hud=self._ensure_hud()
        if hud.isVisible():
            hud.hide()
            self.hud_btn.setChecked(False)
            self._hud_only_mode=False
        else:
            hud.apply_theme(self.colors)
            hud.set_refresh_mode(self._refresh_mode)
            if self.latest_snapshot is not None:
                hud.update_telemetry(self.latest_snapshot,self.telemetry_history)
            hud.show_and_restore()
            self.hud_btn.setChecked(True)
        self._sync_polling_interval()
    def enter_hud_only(self):
        hud=self._ensure_hud()
        hud.apply_theme(self.colors)
        hud.set_refresh_mode(self._refresh_mode)
        if self.latest_snapshot is not None:
            hud.update_telemetry(self.latest_snapshot,self.telemetry_history)
        self._hud_only_mode=True
        hud.set_main_app_button_visible(True)
        if not hud.isVisible():
            hud.show_and_restore()
        self.hud_btn.setChecked(True)
        self.hide()
        self._sync_polling_interval()
    def restore_from_hud(self):
        self._hud_only_mode=False
        if self.hud_overlay is not None:
            self.hud_overlay.set_main_app_button_visible(False)
        self.showNormal()
        if QApplication.platformName()!='offscreen':
            self.raise_();self.activateWindow()
        self._sync_polling_interval()
    def _on_hud_state_changed(self):
        if self.hud_overlay is not None:
            hud_mode=normalize_refresh_mode(self.hud_overlay.prefs.refresh_mode)
            if hud_mode!=self._refresh_mode:
                self._refresh_mode=hud_mode
                self.pref['refresh_mode']=hud_mode
                self.save_settings()
                self.rate_combo.blockSignals(True)
                idx=self.rate_combo.findData(hud_mode)
                if idx>=0:self.rate_combo.setCurrentIndex(idx)
                self.rate_combo.blockSignals(False)
        self._sync_polling_interval()
    def _on_rate_combo_changed(self,_idx:int=0):
        chosen=normalize_refresh_mode(self.rate_combo.currentData())
        self._refresh_mode=chosen
        self.pref['refresh_mode']=chosen
        self.save_settings()
        if self.hud_overlay is not None:
            self.hud_overlay.set_refresh_mode(chosen)
        self._sync_polling_interval()
    def _sync_polling_interval(self):
        main_active=self.isVisible() and not self.isMinimized() and not self._hud_only_mode
        hud_vis=bool(self.hud_overlay is not None and self.hud_overlay.isVisible())
        hud_full=bool(hud_vis and self.hud_overlay.is_expanded_fullscreen())
        if self.hud_overlay is not None:
            self.hud_overlay.set_main_app_button_visible(not main_active)
        if self._refresh_mode=='auto':
            if main_active or hud_full:
                telem_s,ctrl_ms,low_res,tag=1.0,3200,False,'1.0s Live'
            elif hud_vis:
                telem_s,ctrl_ms,low_res,tag=3.5,10000,True,'3.5s Eco'
            else:
                telem_s,ctrl_ms,low_res,tag=6.0,15000,True,'6.0s Idle'
        else:
            telem_s=float(self._refresh_mode)
            low_res=(not main_active and not hud_full and telem_s>=3.0)
            ctrl_ms=max(3200,int(round(telem_s*3200)))
            tag=f'{telem_s:.1f}s'
        self._active_interval_s=telem_s
        if self.telemetry_worker is not None:
            self.telemetry_worker.set_rate(telem_s,low_resource=low_res)
        if hasattr(self,'timer') and self.auto_telemetry:
            if self.timer.interval()!=ctrl_ms:
                self.timer.setInterval(ctrl_ms)
        if self.hud_overlay is not None:
            self.hud_overlay.set_active_rate_badge(tag)
    def changeEvent(self,e):
        super().changeEvent(e)
        if e.type()==QEvent.Type.WindowStateChange:
            self._sync_polling_interval()
    def showEvent(self,e):
        super().showEvent(e)
        self._hud_only_mode=False
        self._sync_polling_interval()
    def hideEvent(self,e):
        super().hideEvent(e)
        self._sync_polling_interval()
    def _on_hud_closed(self):
        if hasattr(self,'hud_btn'):
            self.hud_btn.blockSignals(True)
            self.hud_btn.setChecked(False)
            self.hud_btn.blockSignals(False)
        if self._hud_only_mode and not self.closing:
            self.restore_from_hud()
        else:
            self._sync_polling_interval()
    def bottom(self):
        self.bar,b=frame('panel',False,13,9)
        left,l=frame('',True,0,1)
        self.session=label('Reading current settings…','cardTitle',True)
        self.timer_info=label('No changes requested','muted',True)
        l.addWidget(self.session);l.addWidget(self.timer_info);b.addWidget(left,1)
        self.edit_btn=click('Edit pause list',self.edit_pause)
        self.apply=click('Apply',self.run_mode,'primary')
        self.restore_btn=self.iconbutton('  Restore now',self.restore,'restore','primary','End Turbo and return paused items to their previous state')
        b.addWidget(self.edit_btn);b.addWidget(self.apply);b.addWidget(self.restore_btn);self.layout_main.addWidget(self.bar)
        status,p=frame();self.message=label('Ready','small',True);self.message.setMinimumHeight(22)
        self.message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        p.addWidget(self.message,1)
        self.busy=QProgressBar();self.busy.setAccessibleName('Reading controller state');self.busy.setRange(0,0)
        self.busy.setFixedSize(94,6);self.busy.hide();p.addWidget(self.busy);self.layout_main.addWidget(status)
    def page(self,i):
        if i<0 or i>=self.stack.count():return
        self.stack.setCurrentIndex(i)
        for j,b in enumerate(self.nav):b.setChecked(j==i)
        if self.telemetry_worker is not None:
            self.telemetry_worker.fast_processes=(i in (7,9))
            if i in (7,9) and not self.latest_processes:self.telemetry_worker.wake()
        if i==1:self.populate()
        elif i==2:
            self.update_profiles()
            self._refresh_freeze_profile_ui(reload_combo=False)
        elif i>=3:self._refresh_extended_tab(i)
        self.update_controls()
    def filter_focus(self):
        if self.stack.currentIndex()==7:
            self.processes_tab.search_edit.setFocus();self.processes_tab.search_edit.selectAll();return
        self.page(1);self.query.setFocus();self.query.selectAll()
    def edit_pause(self):
        if not self.active():self.select_mode('turbo')
        self.page(1)
    def review_turbo(self):
        if not self.active():self.select_mode('turbo')
        self.page(0)
    def ai_focus(self):
        if self.job or self.active():return
        self.select_mode('turbo');self.query.clear();self.view.setCurrentIndex(1);self.page(1)
        self.note('AI focus prepared. Check only items you can pause during inference, then review the timer. Nothing has changed.')
    def select_mode(self,key):
        if self.job or self.active():return
        self.mode=key;self.controls[key].setChecked(True);self.update_controls()
    def mode_selected(self):
        return self.mode or 'balanced'
    def switch_theme(self):
        self.light=not self.light;self.pref['theme']='light' if self.light else 'dark';self.save_settings();self.style_ui()
    def style_ui(self):
        c=self.colors=LIGHT if self.light else DARK
        self.setStyleSheet("""
         QWidget{background:%(bg)s;color:%(ink)s;font:14px "Noto Sans";}
         QFrame {border:none;background:transparent;}
         QFrame#panel {background:%(panel)s;border:1px solid %(border)s;border-radius:14px;}
         QLabel {background:transparent;}
         QLabel#brand {font-size:22px;font-weight:800;letter-spacing:1px;}
         QLabel#cardTitle {font-size:16px;font-weight:650;}
         QLabel#metric {font-size:27px;font-weight:700;}
         QLabel#muted {color:%(muted)s;font-size:13px;}
         QLabel#data {font-size:14px;font-weight:550;}
         QLabel#small {font-size:13px;color:%(muted)s;}
         QLabel#badge {color:%(accent)s;background:%(soft)s;padding:6px 10px;font-size:13px;border-radius:8px;font-weight:600;}
         QLabel#warning {color:%(amber)s;font-size:13px;}
         QLabel#profile {background:%(field)s;border-radius:8px;padding:18px;}
         QPushButton,QLineEdit,QComboBox,QSpinBox,QDoubleSpinBox {padding:7px 11px;min-height:20px;background:%(field)s;border:1px solid %(border)s;border-radius:8px;}
         QPlainTextEdit {padding:8px 10px;background:%(field)s;color:%(ink)s;border:1px solid %(border)s;border-radius:8px;}
         QPushButton {font-weight:550;}
         QPushButton:hover,QPushButton#soft:hover,QPushButton#outlined:hover,QPushButton#mode:hover {background:%(raised)s;}
         QPushButton#soft,QPushButton#tab {background:transparent;border-color:transparent;}
         QPushButton#tab {padding:5px 9px;font-size:13px;color:%(muted)s;}
         QPushButton#tab:hover {color:%(ink)s;background:%(raised)s;}
         QPushButton#tab:checked,QPushButton#outlined{background:%(soft)s;color:%(accent)s;}
         QPushButton#outlined {border:1px solid %(accent)s;padding:5px 10px;font-size:13px;}
         QPushButton#mode {background:%(field)s;padding:12px 6px;font-size:15px;font-weight:600;}
         QPushButton#mode:checked {background:%(raised)s;border:1px solid %(accent)s;color:%(accent)s;}
         QPushButton#primary{background:%(accent)s;color:%(bg)s;font-weight:700;border:1px solid %(accent)s;padding:10px 16px;}
         QPushButton#primary:hover{background:%(blue)s;border:1px solid %(blue)s;}
         QPushButton:disabled,QPushButton#primary:disabled,QPushButton#outlined:disabled,QPushButton#mode:disabled,
         QComboBox:disabled,QSpinBox:disabled,QDoubleSpinBox:disabled {background:transparent;color:%(muted)s;border:1px solid %(border)s;}
         QPushButton#mode:checked:disabled{background:%(soft)s;}
         QCheckBox {background:transparent;spacing:8px;}
         QCheckBox::indicator:unchecked, QTableWidget::indicator:unchecked {background:%(field)s;border:1px solid %(muted)s;border-radius:3px;}
         QCheckBox::indicator:unchecked:hover, QTableWidget::indicator:unchecked:hover {background:%(raised)s;border-color:%(accent)s;}
         QCheckBox:disabled {color:%(muted)s;}
         QPushButton:focus,QLineEdit:focus,QComboBox:focus,QSpinBox:focus,QDoubleSpinBox:focus,QPlainTextEdit:focus {border:1px solid %(blue)s;}
         QTableWidget {background:%(field)s;border-radius:8px;padding:5px;selection-background-color:%(raised)s;selection-color:%(ink)s;}
         QTableWidget::item {padding:4px;}
         QHeaderView::section {background:%(field)s;color:%(muted)s;font-size:13px;border:none;border-bottom:1px solid %(border)s;padding:8px;}
         QComboBox QAbstractItemView {background:%(panel)s;color:%(ink)s;selection-background-color:%(raised)s;}
         QProgressBar {background:%(border)s;border-radius:3px;}
         QProgressBar::chunk {background:%(accent)s;border-radius:3px;}
         QScrollArea {background:transparent;border:none;}
         QScrollBar:vertical {background:transparent;width:9px;}
         QScrollBar:horizontal {background:transparent;height:9px;}
         QScrollBar::handle {background:%(border)s;border-radius:4px;min-height:28px;min-width:28px;}
         QScrollBar::add-line,QScrollBar::sub-line {width:0;height:0;}
         QToolTip {padding:5px;color:%(ink)s;background:%(panel)s;border:1px solid %(border)s;}
        """%c)
        self.symbols[self.theme_btn]='dark' if self.light else 'light'
        for widget,key in self.symbols.items():
            col=MODE_COLORS[MODES.index(key)] if key in MODES else ('bg' if key=='restore' else 'accent' if key in ('focus','hud') else 'ink')
            sz=17 if widget in self.nav or widget in (self.ai,self.hud_btn) else 20
            widget.setIcon(sym(key,c[col],sz));widget.setIconSize(QSize(sz,sz))
        for card in self.cards:card.theme(c)
        for tab in getattr(self,'extended_tabs',()):tab.apply_theme(c)
        if hasattr(self,'fp_status_badge'):self._refresh_freeze_profile_ui(reload_combo=False)
        if self.hud_overlay is not None:self.hud_overlay.apply_theme(c)
        self._update_alert_badge()
        self.update_controls()
    def resizeEvent(self,e):
        super().resizeEvent(e)
        if not hasattr(self,'when'):return
        compact=self.width()<950
        self.when.setVisible(not compact)
        if hasattr(self,'hud_btn'):
            set_text(self.hud_btn,'' if compact else '  HUD')
        if hasattr(self,'hud_only_btn'):
            self.hud_only_btn.setVisible(not compact)
        if hasattr(self,'rate_combo'):
            self.rate_combo.setVisible(not compact)
        if hasattr(self,'sensor_row'):
            self.sensor_row.setDirection(QHBoxLayout.Direction.TopToBottom if compact else QHBoxLayout.Direction.LeftToRight)
        self.layout_main.setContentsMargins(*(4*[10 if compact else 18]))
        self.layout_main.setSpacing(6 if compact else 10)
        self.brand_elide()
    def brand_elide(self):
        self.host.setMaximumWidth(max(150,self.width()-470))
    def note(self,text,bad=False):
        self.message.setToolTip(str(text)[:2000])
        msg=' '.join(str(text).split())
        set_text(self.message,msg[:230]+('…' if len(msg)>230 else ''))
        set_css(self.message,'color:'+self.colors['warn'] if bad else '')
    def active(self):
        return self.data.get('turbo') is True
    def paused_units(self):
        return set(self.data.get('paused') or [])
    def eligible(self):
        return {u['unit'] for u in self.units() if u.get('eligible') is True and not u.get('paused')}
    def units(self):
        return [u for u in self.data.get('units',[]) if isinstance(u,dict) and isinstance(u.get('unit'),str)]
    def current_name(self):
        return self.profile_pick.currentText() if self.profile_pick.currentIndex()>=0 else ''
    def presets(self):
        return self.pref.get('presets',{})
    def update_profiles(self,selected=None):
        wanted=selected or self.current_name()
        names=sorted(self.presets(),key=str.casefold)
        self.profile_pick.blockSignals(True);self.profile_pick.clear();self.profile_pick.addItems(names)
        if wanted in names:self.profile_pick.setCurrentText(wanted)
        self.profile_pick.blockSignals(False);self.describe_profile()
    def describe_profile(self,*_):
        name=self.current_name();preset=self.presets().get(name)
        self.profile_pick.setEnabled(bool(preset))
        self.remove_btn.setEnabled(bool(preset) and not self.job and not self.active())
        self.pick_btn.setEnabled(self.remove_btn.isEnabled() and self.capable)
        if not preset:
            set_text(self.profile_doc,'No saved profiles yet.\n\nChoose a power mode on Overview. For Turbo, check apps in Pause list and set a timer. Then use Save current setup.')
            return
        fields=[mode_name(preset['mode'])]
        if preset['mode']=='turbo':
            fields+=['Restore after '+str(preset['minutes'])+' minutes',
                     'Keep current power profile' if preset.get('keep') else 'Request Performance when available',
                     '','Pause list',*('•  '+n for n in preset['units'])]
            if not preset['units']:fields.append('No apps selected.')
        fields+=['',DESCRIBE[preset['mode']]]
        set_text(self.profile_doc,'\n'.join(fields))
    def save_profile(self):
        if self.active() or not self.capable:return
        name,ok=QInputDialog.getText(self,'Save a profile','Name this setup')
        name=' '.join(name.split())
        if not ok:return
        if not name or len(name)>55:return self.note('Choose a name between 1 and 55 characters.',True)
        rows=self.pref.setdefault('presets',{})
        if name in rows:return self.note('Choose a new name to keep your previous profile.',True)
        rows[name]=dict(mode=self.mode_selected(),minutes=self.minutes.value(),keep=self.no_boost(),units=sorted(self.picks) if self.mode=='turbo' else [])
        if not self.save_settings():rows.pop(name);return
        self.update_profiles(name);self.note('Profile saved on this computer.')
    def load_profile(self):
        data=self.presets().get(self.current_name())
        if not data or self.active() or not self.capable:return
        self.select_mode(data['mode']);self.minutes.setValue(data['minutes'])
        self.keep.setChecked(bool(data.get('keep')));self.picks=set(data['units'])&self.eligible()
        skipped=len(set(data['units'])-self.picks)
        self.page(0);self.note('Profile loaded for review. No changes applied.'+(' Skipped '+str(skipped)+' unavailable items.' if skipped else ''))
    def delete_profile(self):
        name=self.current_name()
        if not name or not self.confirm('Delete saved profile','Remove “'+name+'” from this computer?','Delete'):return
        data=self.pref['presets'].pop(name)
        if self.save_settings():self.update_profiles();self.note('Saved profile deleted.')
        else:self.pref['presets'][name]=data
    def filtered(self):
        q=self.query.text().strip().casefold();view=self.view.currentIndex();paused=self.paused_units()
        for u in self.units():
            key=u['unit'];taken=key in paused or u.get('paused')
            if q and q not in (' '.join(str(u.get(k) or '') for k in ('unit','name','reason','kind'))).casefold():continue
            if not (True,u.get('eligible') and not taken,key in self.picks,not u.get('eligible') and not taken,taken)[view]:continue
            yield u
    def populate(self,*_):
        rows=list(self.filtered())
        previous={self.table.item(i,0).data(ROLE):i for i in range(self.table.rowCount()) if self.table.item(i,0)}
        rows.sort(key=lambda u:(not u.get('paused'),not u.get('eligible'),previous.get(u['unit'],1000000)))
        table=self.table
        self.list_stack.setCurrentIndex(0 if rows else 1)
        if not rows:
            if not self.capable:msg='Waiting for current readings…'
            elif not self.units():msg='No user applications or services were reported.'
            elif self.view.currentIndex()==1 and not self.eligible():
                msg='No running items are eligible to pause. Choose All items to see which apps are protected.'
                if not self.no_boost() and not self.active():msg+=' You can still use Turbo without pausing anything.'
            else:msg='No matching items. Clear the filter or choose All items.'
            set_text(self.empty,msg)
        select_key=None
        if table.currentRow()>=0:
            item=table.item(table.currentRow(),0);select_key=item.data(ROLE) if item else None
        vpos=table.verticalScrollBar().value();hpos=table.horizontalScrollBar().value()
        paused=self.paused_units();allow=self.eligible()
        table.blockSignals(True);table.setUpdatesEnabled(False)
        try:
            table.setRowCount(len(rows));selected=None
            for i,u in enumerate(rows):
                unit=u['unit'];checked=unit in self.picks;name=str(u.get('name') or unit)
                can=unit in allow;stopped=unit in paused or u.get('paused')
                reason=str(u.get('reason') or ('May be paused during a timed session.' if can else 'Kept running by the controller.'))
                state='Paused' if stopped else 'Checked' if checked and can else 'Eligible' if can else 'Protected'
                row=[name,'App' if u.get('kind')=='app' else 'Service',fmt(u.get('cpu_pct'),'%'),fmt(u.get('memory_mib'),' MiB'),state]
                for j,text in enumerate(row):
                    item=table.item(i,j)
                    if item is None:
                        item=QTableWidgetItem(text);table.setItem(i,j,item)
                    elif item.text()!=text:
                        item.setText(text)
                    tip_txt=unit+'\n'+reason
                    if item.toolTip()!=tip_txt:item.setToolTip(tip_txt)
                    item.setData(ROLE,unit)
                    flags=Qt.ItemFlag.ItemIsEnabled|Qt.ItemFlag.ItemIsSelectable
                    if j==0 and can:
                        if self.capable and not self.active() and not self.job:flags|=Qt.ItemFlag.ItemIsUserCheckable
                        item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                    elif j==0:
                        item.setData(Qt.ItemDataRole.CheckStateRole,None)
                    item.setFlags(flags)
                    if j==4 or (not can and not stopped):
                        item.setForeground(QColor(self.colors['accent' if stopped or (can and checked) else 'muted']))
                    else:
                        item.setForeground(QColor(self.colors['ink']))
                if select_key==unit:selected=i
            if selected is not None:table.setCurrentCell(selected,0)
            elif rows:table.clearSelection();table.setCurrentCell(-1,-1)
            table.verticalScrollBar().setValue(vpos);table.horizontalScrollBar().setValue(hpos)
        finally:table.blockSignals(False);table.setUpdatesEnabled(True)
        self.reason()
        self.choose_all.setEnabled(bool(self.capable and not self.active() and not self.job and any(v['unit'] in allow for v in rows)))
        set_text(self.counts,f'{len(rows)} shown    ·    {len(allow)} eligible    ·    {len(self.picks)} checked')
    def reason(self):
        item=self.table.item(self.table.currentRow(),0)
        if not item:
            set_text(self.reason_label,'Select a row to see why it can or cannot pause.')
            return
        msg=item.toolTip();self.reason_label.setToolTip(msg)
        set_text(self.reason_label,'   ·   '.join(msg.splitlines())[:150])
    def check_changed(self,item):
        if item.column()!=0 or self.job or self.active() or not self.capable:return
        unit=item.data(ROLE)
        if unit not in self.eligible():return
        if item.checkState()==Qt.CheckState.Checked:
            if len(self.picks)>=8 and unit not in self.picks:
                self.note('A session can pause up to eight items. Clear a check before adding another.',True)
            else:self.picks.add(unit)
        else:self.picks.discard(unit)
        self.update_controls();QTimer.singleShot(0,self.populate)
    def all_eligible(self):
        if self.job or self.active() or not self.capable:return
        allow=self.eligible()
        choices={v['unit'] for v in self.filtered() if v['unit'] in allow}
        if len(choices|self.picks)>8:
            self.note('There are more than eight eligible items. Filter the list or choose up to eight individually.',True);return
        self.picks.update(choices)
        self.update_controls();self.populate()
    def clear_all(self):
        if self.job or self.active():return
        self.picks.clear();self.update_controls();self.populate()
    def performance_block(self):
        if self.data.get('performance_reason'):return str(self.data['performance_reason'])
        if 'performance' not in (self.data.get('profiles') or []):return 'Performance is unavailable on this computer.'
        return ''
    def no_boost(self):
        return bool(self.performance_block()) or self.keep.isChecked()
    def tick(self):
        if self.seen and self.capable and not self.job and time.monotonic()-self.seen>22:
            self.cpu_sample({});self.capable=False;set_text(self.when,'Readings are stale');self.update_controls()
            self.note('Readings are stale. Refresh before applying a change.',True)
        if not self.active():return
        remaining=self.data.get('remaining_s')
        if numeric(remaining):
            t=max(0,int(remaining)-int(time.monotonic()-self.seen))
            clock=f'{t//60:02d}:{t%60:02d}' if t>0 else 'Checking restore…'
        else:clock='—'
        n=len(self.paused_units())
        set_text(self.session,'Turbo   ·   '+clock)
        set_text(self.timer_info,f'{n} paused   ·   '+('Restores on expiry or close' if self.owns else 'Managed by another window'))
    def update_controls(self,*_):
        busy=bool(self.job) or self.closing
        active=self.active();fresh=self.capable and not busy
        enabled=fresh and not active;mode=self.mode_selected();turbo=mode=='turbo'
        current=self.data.get('profile');available=self.data.get('profiles') or []
        block=self.performance_block() if self.capable else ''
        set_text(self.actual,'Linux profile   ·   '+mode_name(current))
        set_text(self.nav[1],' Pause list'+(f' ({len(self.picks)})' if self.picks else ''))
        self.minutes.setEnabled(enabled);self.keep.setEnabled(enabled and not block)
        self.keep.setVisible(not block);self.session_choices.setVisible(turbo and not active)
        for key,b in self.controls.items():
            b.setEnabled(enabled and (key=='turbo' or (key in available and (key!='performance' or not block))))
            b.setToolTip(block if key=='performance' and block else DESCRIBE[key])
        self.ai.setEnabled(enabled);self.clear_btn.setEnabled(bool(enabled and self.picks))
        self.choose_all.setEnabled(bool(enabled and any(u.get('eligible') for u in self.filtered())))
        set_text(self.review_btn,'Overview  →' if active else 'Review Turbo  →')
        self.review_btn.setEnabled(not busy and self.capable)
        self.edit_btn.setVisible(self.stack.currentIndex()!=1)
        set_text(self.edit_btn,'View paused' if active else 'Edit pause list')
        self.edit_btn.setEnabled(fresh)
        self.save_btn.setEnabled(enabled);self.describe_profile()
        self.restore_btn.setVisible(active or self.owns);self.restore_btn.setEnabled(not busy)
        self.apply.setVisible(not active and not self.owns);self.apply.setEnabled(False)
        if hasattr(self,'bar'):
            self.bar.setVisible(self.stack.currentIndex() in (0,1,2) or active or self.owns)
        self.ref.setEnabled(not busy and not self.poll_job)
        self.busy.setVisible(busy or (self.poll_job is not None and not self.data))
        if active:
            self.tick()
            set_text(self.explainer,'Turbo is active. The controller restores the previous power profile and resumes items it paused.')
        elif not self.capable:
            set_text(self.session,'Waiting for live status');set_text(self.timer_info,'Apply is disabled until readings return.')
            set_text(self.explainer,'Connect to the local controller to manage power modes.')
            set_text(self.apply,'Apply')
        elif turbo:
            n=len(self.picks & self.eligible());pause=self.no_boost()
            set_text(self.apply,'Review session');self.apply.setEnabled(bool(enabled and (n>0 or not pause)))
            set_text(self.session,'Turbo   ·   '+str(self.minutes.value())+' min')
            set_text(self.timer_info,str(n)+' checked   ·   '+('Current profile' if pause else 'Performance')+'   ·   Restore on close')
            text=DESCRIBE[mode]
            if pause:text='Pause only. The Linux power profile stays unchanged. '+('Check at least one eligible item.' if not n else 'Checked items resume automatically.')
            elif current=='performance' and not n:text='Performance is already active. With no checked items, Turbo only monitors the session.'
            set_text(self.explainer,text)
        else:
            ok=mode in available and not (mode=='performance' and block)
            same=current==mode
            set_text(self.session,'Linux   ·   '+mode_name(current))
            set_text(self.timer_info,'Profile already active' if same else ('Ready to apply '+mode_name(mode) if ok else 'Selected mode is unavailable'))
            set_text(self.apply,'Apply '+mode_name(mode));self.apply.setEnabled(bool(enabled and ok and not same))
            set_text(self.explainer,DESCRIBE[mode])
        warning=list(self.data.get('warnings') or [])
        if block and block not in warning:warning.insert(0,block)
        text='\n'.join(map(str,warning))
        self.tips.setVisible(bool(text));self.tips.setToolTip(text)
        set_text(self.tips,text[:340]+('…' if len(text)>340 else ''))
    def cpu_sample(self,d):
        now=time.monotonic();old=self.cpu_base
        nums=tuple(d.get(k) for k in ('cpu_throttle_count','cpu_throttle_ms'))
        nums=tuple(n if type(n) is int and n>=0 else None for n in nums)
        self.cpu_base=(now,d.get('host'),nums) if any(x is not None for x in nums) else None
        self.cpu_thermal.hide();self.cpu_thermal.clear()
        if old is None or old[1]!=d.get('host') or now-old[0]>22:return
        change=[b-a if a is not None and b is not None else None for a,b in zip(old[2],nums)]
        if any(v is not None and v<0 for v in change):return
        count,ms=change;detail=[]
        if count is not None:detail.append(str(count)+(' event' if count==1 else ' events'))
        if ms is not None:detail.append(str(ms)+' ms')
        if detail:
            set_text(self.cpu_thermal,'CPU throttling   ·   '+'   ·   '.join(detail))
            set_css(self.cpu_thermal,'background:'+self.colors['badbg']+';color:'+self.colors['warn'] if any(change) else '')
            self.cpu_thermal.show()
    def _merge_snapshot_gpu(self,gpu_dict:dict)->dict:
        snap=self.latest_snapshot
        if not self.auto_telemetry or snap is None or not getattr(snap,'gpu',None) or not snap.gpu.available:
            return gpu_dict
        sg=snap.gpu
        if not gpu_dict:
            return dict(
                name=sg.name,
                temp_c=sg.temperature_c,
                util_pct=sg.utilization_percent,
                used_mib=sg.memory_used_mb,
                total_mib=sg.memory_total_mb,
                clock_mhz=sg.clock_graphics_mhz,
                watts=sg.power_draw_watts,
                sw_throttle=bool(sg.thermal_throttling) if sg.thermal_throttling is not None else None,
                hw_throttle=bool(sg.thermal_throttling) if sg.thermal_throttling is not None else None,
                hw_thermal=bool(sg.thermal_throttling) if sg.thermal_throttling is not None else None,
                shared_ram=(sg.memory_total_mb is None),
            )
        merged=dict(gpu_dict)
        if merged.get('util_pct') is None and sg.utilization_percent is not None:
            merged['util_pct']=sg.utilization_percent
        if merged.get('temp_c') is None and sg.temperature_c is not None:
            merged['temp_c']=sg.temperature_c
        if merged.get('watts') is None and sg.power_draw_watts is not None:
            merged['watts']=sg.power_draw_watts
        if merged.get('clock_mhz') is None and sg.clock_graphics_mhz is not None:
            merged['clock_mhz']=sg.clock_graphics_mhz
        if merged.get('total_mib') is None and sg.memory_total_mb is None:
            merged['shared_ram']=True
        return merged
    def _refresh_overview_gpu_from_snapshot(self,sg):
        vram_line=('VRAM   '+gb(sg.memory_used_mb)+' / '+gb(sg.memory_total_mb)) if sg.memory_total_mb is not None else 'Memory   Shared RAM'
        self.cards[1].display(sg.utilization_percent,fmt(sg.temperature_c,' °C')+'   ·   '+fmt(sg.power_draw_watts,' W'),vram_line)
        fans='Max fan   '+fmt(self.data.get('fan_rpm'),' RPM')
        set_text(self.sensors,str(sg.name or 'GPU')+'     ·     '+fmt(sg.clock_graphics_mhz,' MHz')+'     ·     '+fans)
    def show_readings(self,d):
        self.cpu_sample(d)
        gpu=self._merge_snapshot_gpu(d.get('gpu') or {});ac=d.get('ac')
        host=str(d.get('host') or 'Local').upper()
        if os.environ.get('DEV_UTILITIES_PORTABLE')!='1':
            host={'BOX':'DEV-BRAIN','BOX99-PC':'DEV-HEART','DEVNAS-PC':'DEV-NAS'}.get(host,host)
        set_text(self.host,host+('   ·   AC' if ac is True else '   ·   Battery' if ac is False else ''))
        rate_tag=f'{self._active_interval_s:.1f}s' if getattr(self,'_active_interval_s',None) else '1.0s'
        set_text(self.when,f'Live ({rate_tag})   ·   '+time.strftime('%H:%M:%S'))
        self.cards[0].display(d.get('cpu_pct'),'Temperature   '+fmt(d.get('cpu_temp_c'),' °C'),'Clock   '+fmt(d.get('cpu_mhz'),' MHz'))
        vram_txt='Memory   Shared RAM' if gpu.get('shared_ram') else ('VRAM   '+gb(gpu.get('used_mib'))+' / '+gb(gpu.get('total_mib')))
        self.cards[1].display(gpu.get('util_pct'),fmt(gpu.get('temp_c'),' °C')+'   ·   '+fmt(gpu.get('watts'),' W'),vram_txt)
        self.cards[2].display(share(d.get('ram_used_mib'),d.get('ram_total_mib')),
            gb(d.get('ram_used_mib'))+' / '+gb(d.get('ram_total_mib')),'Swap   '+gb(d.get('swap_used_mib')))
        hw,sw=gpu.get('hw_thermal'),gpu.get('sw_throttle')
        hot=hw is True or sw is True
        set_text(self.thermal,'GPU thermal slowdown   ·   SW '+('—' if sw is None else yesno(sw))+'   HW '+('—' if hw is None else yesno(hw)))
        set_css(self.thermal,'background:'+self.colors['badbg']+';color:'+self.colors['warn'] if hot else '')
        name=str(gpu.get('name') or 'GPU unavailable')
        fans='Max fan   '+fmt(d.get('fan_rpm'),' RPM')
        set_text(self.sensors,name+'     ·     '+fmt(gpu.get('clock_mhz'),' MHz')+'     ·     '+fans)
        self.thermal.setToolTip('GPU thermal slowdown\nHW (hardware)   '+yesno(hw)+'\nSW (software)   '+yesno(sw)+'\nAll hardware slowdown reasons   '+yesno(gpu.get('hw_throttle'))+
            '\nUnsupported readings are unavailable. This app never changes thermal limits.')
        self.sensors.setToolTip('GPU clock and highest reported fan speed. A dash means the reading is unavailable.')
    def refresh(self):
        if self.telemetry_worker is not None:self.telemetry_worker.wake()
        if self.job or self.poll_job or self.closing or self.confirming or QApplication.mouseButtons()!=Qt.MouseButton.NoButton:return
        self.poll_job=Controller(self,self.controller,['status'],self.on_status)
        self.ref.setEnabled(False);self.busy.setVisible(not bool(self.data));self.poll_job.start()
    def on_status(self,d):
        obsolete=getattr(self.poll_job,'obsolete',False)
        self.poll_job=None
        if self.job:return
        if self.closing:
            self.ready_to_close();return
        if obsolete:
            self.refresh();return
        if not d.get('ok') or not all(k in d for k in ('host','profile','profiles','turbo','units')):
            self.capable=False;set_text(self.when,'No current readings');set_text(self.host,'Offline')
            self.note(d.get('error','The controller did not return a complete status.'),True)
            for card in self.cards:card.display(None,'—','—')
            self.cpu_sample({})
            set_text(self.sensors,'Readings unavailable');set_text(self.thermal,'—');set_css(self.thermal,'')
        else:
            if self.when.text() in ('No current readings','Readings are stale'):self.note('Live readings restored.')
            was=self.active();held=self.owns;previous=self.data.get('profile')
            self.data=d;self.capable=True;self.seen=time.monotonic()
            if self.active():
                self.owns=d.get('owner_pid')==os.getpid() or (held and d.get('owner_pid') is None)
                self.mode='turbo'
            else:
                self.owns=False
                if was:self.note('Session ended. The latest readings show Turbo is off.')
                if was or self.mode is None or (self.mode==previous and previous!=d.get('profile')):
                    self.mode=d['profile'] if d['profile'] in MODES else 'balanced'
                missing=self.picks-self.eligible()
                self.picks&=self.eligible()
                if missing:self.note('Skipped '+str(len(missing))+' items that are no longer eligible.')
            self.controls[self.mode_selected()].setChecked(True)
            self.show_readings(d)
        self.populate();self.update_controls()
    def confirm(self,title,details,verb):
        self.confirming=True
        try:
            dlg=QMessageBox(self);dlg.setWindowTitle(title);dlg.setTextFormat(Qt.TextFormat.PlainText)
            dlg.setText(title);dlg.setInformativeText(details)
            yes=dlg.addButton(verb,QMessageBox.ButtonRole.AcceptRole)
            stop=dlg.addButton(QMessageBox.StandardButton.Cancel);dlg.setDefaultButton(stop);dlg.exec()
            return dlg.clickedButton() is yes
        finally:self.confirming=False
    def run_mode(self):
        if not self.apply.isEnabled() or self.job or not self.capable:return
        mode=self.mode_selected()
        if mode!='turbo':
            self.request(['profile',mode]);return
        selected=sorted(self.picks&self.eligible())
        duration=self.minutes.value();keep=self.no_boost()
        if keep and not selected:
            self.note('Check an eligible item for a pause-only session.',True);return
        names=[str(u.get('name') or u['unit']) for u in self.units() if u['unit'] in selected]
        details=(('Keep the current power profile.' if keep else 'Use the Linux Performance profile.')+
            '\n\n'+('Pause '+str(len(names))+' selected items\n'+'\n'.join('• '+x for x in names[:8])+
                (f'\n…and {len(names)-8} more.' if len(names)>8 else '') if names else 'No apps or services will pause.')+
            f'\n\nRestore after {duration} minutes or when this window closes. Thermal protections stay enabled.')
        if not self.confirm('Start Turbo?',details,'Start session'):return
        if not self.capable or set(selected)!=self.picks&self.eligible() or keep!=self.no_boost() or self.active():
            self.note('The available options changed. Review the latest list first.',True);return
        args=['turbo','--owner',str(os.getpid()),'--minutes',str(duration)]
        if keep:args.append('--no-boost')
        for u in selected:args.extend(['--unit',u])
        self.request(args)
    def restore(self):
        if self.job:return
        if self.active() and not self.owns and not self.confirm('Restore another session?','Another window started this session. End Turbo now and resume the items it paused?','Restore now'):return
        self.request(['restore'])
    def request(self,args):
        if self.job:return
        if self.poll_job:self.poll_job.obsolete=True
        self.last=args[0]
        self.job=Controller(self,self.controller,args,self.done)
        self.note({'turbo':'Starting timed session…','restore':'Restoring the previous state…','profile':'Applying the Linux profile…'}[self.last])
        self.update_controls();self.populate();self.job.start()
    def done(self,d):
        self.job=None
        if d.get('ok'):
            self.note(d.get('message') or 'Controller confirmed. Refreshing readings…')
            if self.last=='turbo':self.owns=True
            if self.last=='restore':
                self.owns=False
                if self.closing:
                    self.ready_to_close();return
        else:
            self.closing=False
            self.note(d.get('error') or 'The controller could not finish. Check current readings.',True)
        self.capable=False;self.update_controls()
        if self.closing:
            if self.owns:self.request(['restore'])
            else:self.ready_to_close()
        elif not self.poll_job:self.refresh()
    def ready_to_close(self):
        if self.poll_job:return
        self.exit_ok=True;self.close()
    def _cleanup_aux_windows(self):
        self.stop_telemetry_worker()
        if self.auto_telemetry and hasattr(self,'freeze_manager'):
            try:self.freeze_manager.deactivate_all()
            except Exception:pass
        if hasattr(self,'ai_tab') and hasattr(self.ai_tab,'shutdown_workers'):
            try:self.ai_tab.shutdown_workers()
            except Exception:pass
        if self.hud_overlay is not None:
            try:self.hud_overlay.close()
            except Exception:pass
    def closeEvent(self,e):
        if getattr(self,'exit_ok',False):
            self.timer.stop();self.clock.stop();self._cleanup_aux_windows();e.accept();return
        if self.job or self.owns or self.poll_job:
            e.ignore();self.closing=True;self.update_controls()
            if not self.job and self.owns:self.request(['restore'])
            return
        self.timer.stop();self.clock.stop();self._cleanup_aux_windows();e.accept()

def main():
    os.umask(0o077)
    if os.environ.get('DISPLAY') and not os.environ.get('QT_QPA_PLATFORM'):
        os.environ['QT_QPA_PLATFORM']='xcb;wayland'
    app=QApplication(sys.argv);app.setStyle('Fusion');app.setApplicationDisplayName('DEV UTILITIES')
    app.setDesktopFileName('dev-utilities')
    window=Utilities()
    if app.primaryScreen():
        size=app.primaryScreen().availableGeometry()
        target_w=min(window.width(),max(660,size.width()-28))
        target_h=min(window.height(),max(535,size.height()-56))
        window.resize(target_w,target_h)
        window.move(size.x()+max(0,(size.width()-target_w)//2),size.y()+max(0,(size.height()-target_h)//2))
    window.show()
    return app.exec()

if __name__=='__main__':sys.exit(main())
