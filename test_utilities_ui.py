"""Fixture tests for DEV UTILITIES. No real controller, services, model calls or power changes."""
import sys,os,time,json,tempfile
from pathlib import Path
from unittest.mock import patch
HERE=Path(__file__).resolve().parent
os.umask(0o077)
FIXTURE=r'''
from pathlib import Path
import json,sys,time
root=Path(__file__).parent;db=root/'state.json';a=sys.argv[1:];state=json.loads(db.read_text())
with (root/'events.jsonl').open('a') as f:print(json.dumps(a),file=f)
if state.pop('fail',False):
    db.write_text(json.dumps(state));print(json.dumps(dict(ok=False,error='Simulated failure')));exit(1)
if a==['status']:
    if state.get('slow'):time.sleep(.28)
    print(json.dumps(state));exit()
if a[0]=='profile':
    assert a[1] in state['profiles']
    state['profile']=a[1]
elif a[0]=='turbo':
    assert not state['turbo']
    paused=[a[i+1] for i,v in enumerate(a) if v=='--unit']
    assert len(paused)<=8 and all(k in [u['unit'] for u in state['units'] if u['eligible']] for k in paused)
    assert not state['performance_reason'] or '--no-boost' in a
    assert paused or '--no-boost' not in a
    state.update(turbo=True,owner_pid=int(a[a.index('--owner')+1]),remaining_s=int(a[a.index('--minutes')+1])*60,
        original=state['profile'],paused=paused)
    if '--no-boost' not in a:state['profile']='performance'
    for u in state['units']:
        if u['unit'] in paused:u.update(paused=True,eligible=False)
elif a==['restore']:
    for u in state['units']:
        if u.get('paused'):u.update(paused=False,eligible=True)
    state.update(turbo=False,paused=[],remaining_s=0,owner_pid=None,profile=state['original'])
else:raise RuntimeError('unexpected request')
db.write_text(json.dumps(state));print(json.dumps(dict(ok=True,message='Fixture request accepted.')))
'''
def unit(i):
    allow=i<2
    return dict(unit=f'unit-{i}.scope',name=['Music player','Calculator','Local model runtime','Desktop session','System settings','File manager'][i] if i<6 else 'User app '+str(i),
        kind='service' if i in (2,3) else 'app',paused=False,eligible=allow,memory_mib=432 if allow else 600,
        cpu_pct=.1 if allow else None,reason='Dedicated player' if allow else 'Protected by test policy')
def sample():
    return dict(ok=True,host='DEV-TEST',ac=True,turbo=False,remaining_s=0,profile='balanced',
        profiles=['balanced','power-saver','performance'],units=[unit(i) for i in range(6)],paused=[],owner_pid=None,
        warnings=[],cpu_throttle_count=773,cpu_throttle_ms=5514,cpu_pct=23,cpu_temp_c=56,cpu_mhz=3430,fan_rpm=2400,performance_reason='',
        ram_used_mib=26800,ram_total_mib=65536,swap_used_mib=0,
        gpu=dict(name='Fixture GPU',temp_c=59,util_pct=42,used_mib=8100,total_mib=16384,clock_mhz=1870,watts=68,
                 sw_throttle=False,hw_throttle=False,hw_thermal=False))
def test():
    with tempfile.TemporaryDirectory(dir=HERE) as tmp:
        root=Path(tmp)
        os.environ.update(QT_QPA_PLATFORM='offscreen',XDG_RUNTIME_DIR=tmp,XDG_CACHE_HOME=tmp,XDG_CONFIG_HOME=tmp,TMPDIR=tmp)
        import utilities_ui as u
        from PyQt6.QtTest import QTest
        app=u.QApplication([]);app.setStyle('Fusion')
        controller=root/'fixture.py';controller.write_text(FIXTURE)
        path=root/'state.json';path.write_text(json.dumps(sample()))
        pref=root/'profiles.json'
        def state():return json.loads(path.read_text())
        def change(**kw):path.write_text(json.dumps(dict(state(),**kw)))
        def events():return [json.loads(x) for x in (root/'events.jsonl').read_text().splitlines()]
        def pump(ms=12):app.processEvents();QTest.qWait(ms);app.processEvents()
        def wait(fn=lambda:not (w.job or w.poll_job)):
            until=time.monotonic()+5
            while not fn() and time.monotonic()<until:pump()
            assert fn(),w.message.text()
        shots=HERE/'screens';shots.mkdir(exist_ok=True)
        receipts=[]
        def mark(msg):receipts.append(msg);print('PASS',msg,flush=True)
        def grab(name):
            pump();im=w.grab();p=u.QPainter(im);p.setPen(u.QColor('#bb6541' if w.light else '#ffc891'))
            p.drawText(im.rect().adjusted(0,0,-22,-18),u.Qt.AlignmentFlag.AlignRight|u.Qt.AlignmentFlag.AlignBottom,'SIMULATED TEST')
            p.end();assert im.save(str(shots/(name+'.png')))
        def refresh(**kw):
            change(**kw);w.refresh();wait()
        w=u.Utilities(controller,pref,False);w.show();w.refresh();wait()
        assert w.host.text().startswith('DEV-TEST') and w.mode=='balanced' and not w.picks and w.capable
        assert w.cpu_thermal.isHidden()
        refresh(cpu_throttle_count=774,cpu_throttle_ms=5548)
        assert w.cpu_thermal.isVisible() and w.cpu_thermal.text().endswith('1 event   ·   34 ms')
        assert 'GPU thermal' in w.thermal.text() and 'CPU' not in w.thermal.text()
        w.resize(660,535);pump();assert not w.over_scroll.horizontalScrollBar().maximum();grab('cpu-throttle-small')
        w.resize(1190,809);refresh();assert w.cpu_thermal.text().endswith('0 events   ·   0 ms')
        refresh(cpu_throttle_count=3);assert w.cpu_thermal.isHidden()
        refresh(cpu_throttle_count=10,cpu_throttle_ms=None)
        assert w.cpu_thermal.text().endswith('7 events')
        refresh(cpu_throttle_count=None,cpu_throttle_ms=67);assert w.cpu_thermal.isHidden()
        refresh(cpu_throttle_ms=107);assert w.cpu_thermal.text().endswith('40 ms')
        refresh(cpu_throttle_ms=0);assert not w.cpu_thermal.text()
        refresh(fail=True);assert w.cpu_base is None and w.cpu_thermal.isHidden()
        refresh(fail=False,cpu_throttle_count=773,cpu_throttle_ms=5514);assert w.cpu_thermal.isHidden()
        mark('CPU thermal deltas, independent counters, reset, first poll and compact layout')
        for k,v in enumerate([24,32,26,15,19,35,34,18,23,45,30,25,19,16,23,29,26,21,23]):
            d=sample();d['cpu_pct']=v;d['gpu']['util_pct']=round(51+16*u.math.sin(k*.69))
            d['ram_used_mib']=24500+3000*u.math.sin(k*.45)
            w.show_readings(d)
        grab('overview');mark('Startup, telemetry and zero default checkmarks')
        for mode in ('performance','power-saver','balanced'):
            w.controls[mode].click();assert w.apply.isEnabled() and state()['profile']!=mode
            w.apply.click();wait();assert state()['profile']==mode
        mark('Preview before changes and all three Linux power profiles')
        w.ai.click();assert w.mode=='turbo' and w.stack.currentIndex()==1 and w.table.rowCount()==2
        w.view.setCurrentIndex(0);assert w.table.rowCount()==6
        assert not (w.table.item(2,0).flags() & u.Qt.ItemFlag.ItemIsUserCheckable)
        w.table.item(0,0).setCheckState(u.Qt.CheckState.Checked);pump()
        assert w.picks=={'unit-0.scope'}
        refresh(units=list(reversed(state()['units'])))
        assert w.picks=={'unit-0.scope'} and w.table.item(0,0).checkState()==u.Qt.CheckState.Checked
        w.query.setText('calculator');w.choose_all.click();w.query.clear()
        assert len(w.picks)==2;grab('pause-list');w.clear_btn.click();assert not w.picks
        w.choose_all.click();w.review_btn.click();w.minutes.setValue(45);grab('turbo')
        mark('Protected rows, filter, stable selection, clear and eligible checkboxes')
        w.page(2)
        with patch.object(u.QInputDialog,'getText',return_value=('My local setup',True)):w.save_btn.click()
        assert pref.is_file() and w.current_name()=='My local setup'
        w.page(0);w.select_mode('balanced');w.minutes.setValue(15);w.clear_all()
        w.page(2);w.pick_btn.click();assert w.mode=='turbo' and len(w.picks)==2 and w.minutes.value()==45
        mark('Saving and loading a timed local profile without applying it')
        w.confirm=lambda *a:False;w.apply.click();assert not w.job and not state()['turbo']
        w.confirm=lambda *a:True;w.apply.click();wait()
        assert w.owns and w.active() and len(state()['paused'])==2 and state()['remaining_s']==2700
        assert state()['owner_pid']==os.getpid() and state()['profile']=='performance'
        grab('active');w.restore_btn.click();wait()
        assert state()['profile']=='balanced' and not w.active() and not w.owns
        mark('Cancel before changes, Turbo owner, timed activation and restore')
        w.select_mode('turbo');refresh(ac=False,performance_reason='AC power required')
        assert not w.controls['performance'].isEnabled() and w.no_boost()
        w.picks.clear();w.update_controls();assert not w.apply.isEnabled()
        w.page(1);w.choose_all.click();w.review_btn.click();w.apply.click();wait()
        assert state()['profile']=='balanced' and '--no-boost' in [e for e in events() if e[0]=='turbo'][-1]
        w.close();wait(lambda:not w.isVisible())
        assert not state()['turbo'] and events()[-1]==['restore']
        mark('AC interlock, pause-only session and automatic restore on close')
        w=u.Utilities(controller,pref,False);w.show();refresh(ac=True,performance_reason='')
        w.theme_btn.click();w.resize(740,548);w.page(2);grab('profiles-small')
        assert w.current_name()=='My local setup';w.page(0);grab('overview-small')
        w.resize(1480,925);w.page(1);w.view.setCurrentIndex(1)
        refresh(units=[u for u in state()['units'] if not u['eligible']])
        assert 'eligible to pause' in w.empty.text() and not w.choose_all.isEnabled()
        w.view.setCurrentIndex(0);refresh(units=[])
        assert w.list_stack.currentWidget()==w.empty and not w.choose_all.isEnabled()
        w.page(0);refresh(gpu=None,cpu_temp_c=None,fan_rpm=None)
        assert w.cards[1].figure.text()=='—' and '—' in w.sensors.text()
        mark('Profile persistence, light theme, empty inventory, missing readings, compact and large displays')
        refresh(fail=True);assert not w.capable and not w.apply.isEnabled() and 'failure' in w.message.text()
        change(slow=True);counts=[];w.refresh();u.QTimer.singleShot(30,lambda:counts.append(w.poll_job is not None))
        wait();assert counts==[True] and w.capable
        mark('Controller failure handling and responsive asynchronous polling')
        many=[dict(unit(i),eligible=True) for i in range(10)]
        refresh(slow=False,units=many);w.page(1);w.choose_all.click();assert not w.picks and 'eight' in w.message.text()
        w.close()
        mark('Eight-item guard and no unintended changes on close')
        (shots/'test-report.json').write_text(json.dumps(dict(backend='local simulated controller',passed=receipts),indent=2))
if __name__=='__main__':test()

