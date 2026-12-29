"""Pure mock checks. No actual subprocesses, profiles, user services or real session records."""
from pathlib import Path
import sys, tempfile, unittest
from unittest.mock import patch,Mock
sys.path.insert(0,str(Path(__file__).resolve().parent))
import utilityctl as u

A='app-devutilities-demo-abc.scope'
B='dev-utilities-demo-abc.service'
OWNER=4321
SID='1'*24

def sample(profile='balanced',reason=''):
    return dict(profile=profile,profiles=list(u.PROFILES),performance_reason=reason,
                ac=True,gpu=None,cpu_temp_c=54,fan_rpm=1200)

class Backend(unittest.TestCase):
    def replace(self,obj,name,value):
        p=patch.object(obj,name,value);p.start();self.addCleanup(p.stop)
        return value

    def setUp(self):
        temp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(temp.cleanup)
        base=Path(temp.name)
        self.replace(u,'RUN',base/'runtime')
        self.replace(u,'CG',base/'cgroup')
        self.replace(u,'PROC',base/'proc')
        self.replace(u,'stop_requested',False)
        self.replace(u.sp,'run',Mock(side_effect=AssertionError("real command blocked")))
        self.replace(u.sp,'Popen',Mock(side_effect=AssertionError("real child blocked")))
        self.replace(u,'executable',lambda d,x:x=='/usr/bin/sleep')
        self.replace(u,'power',Mock(return_value=sample()))
        self.replace(u,'system',self.manager)
        self.replace(u.time,'sleep',Mock())
        self.actions=[]
        self.pids={A:24601,B:24602}
        self.inv={A:'a'*32,B:'b'*32}
        self.proc(OWNER)
        self.proc(u.os.getpid())
        for unit,pid in self.pids.items():
            d=self.group(unit)
            d.mkdir(parents=True)
            self.proc(pid)
            (d/'cgroup.procs').write_text(str(pid))
            (d/'cgroup.freeze').write_text('0')
            (d/'cgroup.events').write_text('populated 1\nfrozen 0\n')
            (d/'memory.current').write_text('1048576')
            (d/'cpu.stat').write_text('usage_usec 124')
            (u.PROC/str(pid)/'cgroup').write_text('0::'+u.BASE+'/app.slice/'+unit)
            (u.PROC/str(pid)/'cmdline').write_bytes(b'/usr/bin/sleep\000300\0')

    def proc(self,pid,stamp=111):
        p=u.PROC/str(pid)
        p.mkdir(parents=True,exist_ok=True)
        (p/'stat').write_text(str(pid)+' (unit with spaces) S '+'0 '*18+str(stamp))

    def group(self,unit):
        return u.CG/'app.slice'/unit

    def manager(self,op,*args):
        if op=='list-units':return '\n'.join(unit+' loaded active running' for unit in [A,B,'dev-tools.service'])
        unit=args[-1]
        d=self.group(unit)
        if op=='show':
            return f"InvocationID={self.inv[unit]}\nActiveState=active\nFreezerState={'frozen' if u.frozen(d) else 'running'}\nControlGroup={u.BASE}/app.slice/{unit}"
        assert op in ('freeze','thaw')
        self.actions.append((op,unit))
        (d/'cgroup.freeze').write_text(str(int(op=='freeze')))
        (d/'cgroup.events').write_text(f'populated 1\nfrozen {int(op=="freeze")}\n')
        return ''

    def queue(self,units=(A,),boost=False):
        with u.lock():
            u.save(dict(sid=SID,owner=OWNER,born=111,boost=boost,phase='queued',until=u.now()+600,
                        original='balanced',targets=[u.identify(i) for i in units],pending=[]))

    def test_allowlist(self):
        for bad in ['plasma.service','ssh.service','system.slice','init.scope','dbus.service','app-org.kde.konsole-1.scope',
          'app-org.kde.kdeconnect.daemon@autostart.service','app-Nextcloud@autostart.service','app-org.kde.kcalc-7.scope;id',
          '../org.kde.kcalc','app-libreoffice-1.scope','app-org.kde.kcalc@autostart.service','dev-utilities-watch-abc.service']:
            self.assertFalse(u.allowed(bad))
            with self.assertRaises(u.Problem):u.identify(bad)
        self.assertTrue(u.allowed('app-org.kde.kcalc-987.scope'))
        self.assertTrue(u.allowed('app-org.kde.kmines@'+'f'*32+'.service'))

    def test_reject_shared_wrong_exe_nested_and_frozen(self):
        d=self.group(A)
        self.assertEqual(u.identify(A)['start'],111)
        (d/'cgroup.procs').write_text('24601\n24602')
        with self.assertRaises(u.Problem):u.identify(A)
        (d/'cgroup.procs').write_text('24601')
        (d/'sub').mkdir()
        with self.assertRaises(u.Problem):u.identify(A)
        (d/'sub').rmdir()
        with patch.object(u,'executable',return_value=False):
            with self.assertRaises(u.Problem):u.identify(A)
        (u.PROC/'24601/cmdline').write_bytes(b'/usr/bin/sleep\00099\0')
        with self.assertRaises(u.Problem):u.identify(A)
        (d/'cgroup.events').write_text('frozen 1')
        with self.assertRaises(u.Problem):u.identify(A)
        self.assertFalse(self.actions)

    def test_thermal_and_ac(self):
        def reason(ac=True,c=61,gpu=None,options=u.PROFILES,degraded=False):
            return u.performance_reason(ac,c,gpu,options,degraded)
        good=dict(temp_c=60,hw_throttle=False,sw_throttle=False)
        self.assertFalse(reason(gpu=good))
        for opts in [dict(ac=False),dict(ac=None),dict(c=None),dict(c=88),dict(options=[]),dict(degraded=True),
                     dict(gpu=dict(good,temp_c=82)),dict(gpu=dict(good,hw_throttle=True)),dict(gpu=dict(good,sw_throttle=True))]:
            self.assertTrue(reason(**opts))

    def test_ppd_and_gpu_parse(self):
        with patch.object(u,'run',side_effect=['* performance:\n    Degraded: no\n  balanced:\n  power-saver:', 'performance',
                        'GPU, 67, 99, 2000, 8192, 2001, 61.2, Active, Not Active, Active']):
            profile,options,degraded=u.profiles()
            self.assertEqual((profile,options,degraded),('performance',list(u.PROFILES),False))
            gpu=u.gpu_status()
            self.assertTrue(gpu['hw_throttle'] and gpu['sw_throttle'] and not gpu['hw_thermal'])

    def test_unsupported_flags_are_unknown(self):
        with patch.object(u,'run',return_value='GPU, 67, 99, 2000, 8192, 2001, 61.2, N/A, N/A, Not Active'):
            gpu=u.gpu_status()
            self.assertIsNone(gpu['hw_throttle'])
            self.assertIsNone(gpu['hw_thermal'])
            self.assertIsNone(gpu['sw_throttle'])

    def test_profile_readback_and_manual_guard(self):
        with patch.object(u,'run',side_effect=['','','power-saver']) as cmd:
            u.profile('power-saver')
            self.assertEqual(cmd.call_count,3)
            self.queue()
            with self.assertRaises(u.Problem):u.profile('performance')

    def test_ineligible_turbo_and_failure_to_start(self):
        for units,mins in [([A,A],1),([A],121),([A],0),([],3),(['ssh.service'],1)]:
            with self.assertRaises(u.Problem):u.turbo(OWNER,mins,units,False)
        u.power.return_value=sample(reason='AC required')
        with self.assertRaises(u.Problem):u.turbo(OWNER,60,[A],True)
        with patch.object(u,'launch_guard',side_effect=u.Problem('missing')):
            with self.assertRaises(u.Problem):u.turbo(OWNER,60,[A],False)
        self.assertFalse(u.live(u.read_state()))
        self.assertFalse(self.actions)

    def test_rollback_on_second_freeze(self):
        self.queue((A,B))
        def fail(op,*args):
            if op=='freeze' and args[-1]==B:raise u.Problem('freeze failed')
            return self.manager(op,*args)
        with patch.object(u,'system',fail):u.watch(SID)
        self.assertEqual(self.actions,[('freeze',A),('thaw',A)])
        self.assertTrue(u.read_state()['failed'])
        self.assertFalse(u.live(u.read_state()))

    def test_pid_change_before_freeze(self):
        self.queue()
        self.proc(self.pids[A],222)
        u.watch(SID)
        self.assertFalse(self.actions)
        self.assertTrue(u.read_state()['failed'])

    def test_owner_death_restores_both(self):
        self.queue((A,B))
        u.time.sleep.side_effect=lambda t:self.proc(OWNER,333)
        u.watch(SID)
        self.assertEqual(self.actions,[('freeze',A),('freeze',B),('thaw',B),('thaw',A)])
        self.assertFalse(u.live(u.read_state()))

    def test_timer_and_hold_release_on_overheat(self):
        self.queue(boost=True)
        proc=Mock();proc.poll.return_value=None
        u.power.side_effect=[sample(),sample('performance','hot')]
        with patch.object(u,'run',side_effect=['','performance']),patch.object(u,'hold',return_value=proc):
            u.watch(SID)
        proc.stdin.close.assert_called_once()
        self.assertEqual(u.read_state()['warning'],'hot')
        self.assertEqual(self.actions,[('freeze',A),('thaw',A)])
        self.queue()
        def expire(t):
            s=u.read_state();s['until']=0;u.save(s)
        u.time.sleep.side_effect=expire
        u.watch(SID)
        self.assertIn('timer expired',u.read_state()['warning'])

    def test_stale_watchdog_recovers(self):
        self.queue()
        s=u.read_state();s.update(phase='arming');u.save(s);u.arm(SID)
        self.assertTrue(u.frozen(self.group(A)))
        u.watch(SID)
        self.assertFalse(u.frozen(self.group(A)))
        self.assertFalse(u.live(u.read_state()))

    def test_restore_never_touches_replacement(self):
        self.queue()
        s=u.read_state();s.update(phase='arming');u.save(s);u.arm(SID)
        self.inv[A]='f'*32
        u.restore()
        self.assertEqual(self.actions,[('freeze',A)])

    def test_retry_on_failed_restore(self):
        self.queue()
        s=u.read_state();s.update(phase='arming');u.save(s);u.arm(SID)
        with patch.object(u,'system',side_effect=u.Problem('session missing')):
            with self.assertRaises(u.Problem):u.unwind(SID)
        self.assertEqual(len(u.read_state()['pending']),1)
        u.restore()
        self.assertFalse(u.frozen(self.group(A)))

    def test_status_and_restore(self):
        self.queue()
        s=u.read_state();s.update(phase='arming');u.save(s);u.arm(SID)
        got=u.status()
        self.assertTrue(got['turbo'])
        self.assertEqual(got['owner_pid'],OWNER)
        self.assertEqual(got['paused'],[A])
        self.assertEqual([r['unit'] for r in got['units'] if r['eligible']],[B])
        u.restore()
        self.assertFalse(u.status()['turbo'])

    def test_foreign_profile_hold_protected(self):
        with patch.object(u,'run',return_value='Hold: Application ID: DEV-DASH') as command:
            with self.assertRaises(u.Problem):u.profile('performance')
            self.assertEqual(command.call_count,1)
            self.queue(boost=True)
            u.watch(SID)
            self.assertFalse(self.actions)
            self.assertIn('holds',u.read_state()['warning'])

    def test_transitional_freeze_not_discarded(self):
        self.queue()
        def pending(op,*args):
            if op=='freeze':
                (self.group(A)/'cgroup.freeze').write_text('1')
                raise u.Problem('freeze timed out')
            return self.manager(op,*args)
        with patch.object(u,'system',pending):u.watch(SID)
        self.assertEqual(self.actions,[('thaw',A)])
        self.assertEqual(u.freeze_state(self.group(A)),(False,False))
        self.assertFalse(u.live(u.read_state()))

    def test_readback_retry_and_stuck_request(self):
        self.queue()
        s=u.read_state();s.update(phase='arming');u.save(s);u.arm(SID)
        def pending(op,*args):
            if op=='thaw':
                (self.group(A)/'cgroup.events').write_text('frozen 0')
                return ''
            return self.manager(op,*args)
        with patch.object(u,'system',pending):
            with self.assertRaises(u.Problem):u.unwind(SID)
        self.assertEqual(u.freeze_state(self.group(A)),(True,False))
        self.assertTrue(u.live(u.read_state()))
        u.restore()
        self.assertFalse(u.live(u.read_state()))

    def test_notifier_exact_argv_only(self):
        unit=u.NOTIFIER
        self.inv[unit]='e'*32
        self.group(A).rename(self.group(unit))
        p=u.PROC/'24601'
        (p/'cgroup').write_text('0::'+u.BASE+'/app.slice/'+unit)
        with patch.object(u,'executable',return_value=True):
            with self.assertRaises(u.Problem):u.identify(unit)
            (p/'cmdline').write_bytes(u.NOTIFIER_PATH.encode()+b'\0--check-delay\x0020\0')
            self.assertEqual(u.identify(unit)['unit'],unit)
            (p/'cmdline').write_bytes(b'/usr/bin/plasma-discover\0')
            with self.assertRaises(u.Problem):u.identify(unit)
        self.assertFalse(u.allowed('app-org.kde.discover@autostart.service'))
        self.assertFalse(u.allowed('packagekit.service'))

    def test_local_media_only(self):
        p=u.PROC/'24601'
        (p/'fd').mkdir()
        (p/'fdinfo').mkdir()
        (p/'fdinfo/1').write_text('mnt_id: 22')
        (p/'fd/1').symlink_to('/music/a.mp3')
        (p/'mountinfo').write_text('22 2 0:1 / / rw - ext4 /dev/fake rw')
        ok=[b'/usr/bin/vlc',b'--started-from-file',b'file:///music/a.mp3']
        self.assertTrue(u.local_media(p,ok))
        for bad in [ok+[b'--sout'],[b'vlc',b'https://invalid/video.mp4'],[b'vlc',b'/music/b.mp3']]:
            self.assertFalse(u.local_media(p,bad))
        (p/'mountinfo').write_text('22 2 0:1 / / rw - nfs /fake rw')
        self.assertFalse(u.local_media(p,ok))

    def test_fixed_nuc_power_only_on_identified_desktop(self):
        dmi=self.replace(u,'DMI',u.RUN.parent/'board')
        supplies=self.replace(u,'SUPPLIES',u.RUN.parent/'power')
        dmi.mkdir()
        (dmi/'sys_vendor').write_text('Intel(R) Client Systems')
        (dmi/'product_name').write_text('NUC11PAHi5')
        (dmi/'chassis_type').write_text('35')
        self.assertIsNone(u.external_power())  # supply class unavailable
        supplies.mkdir()
        self.assertTrue(u.external_power())
        (dmi/'sys_vendor').write_text('Unknown')
        self.assertIsNone(u.external_power())
        (dmi/'sys_vendor').write_text('Intel(R) Client Systems')
        hid=supplies/'hidpp_battery_0'
        hid.mkdir()
        (hid/'type').write_text('Battery')
        self.assertIsNone(u.external_power())
        (hid/'scope').write_text('Device')
        self.assertTrue(u.external_power())
        for port in ('1','2'):
            usb=supplies/('ucsi-source-psy-USBC000:00'+port)
            usb.mkdir()
            (usb/'type').write_text('USB')
            (usb/'scope').write_text('System')
            self.assertIsNone(u.external_power())
            (usb/'scope').write_text('Device')
            self.assertTrue(u.external_power())
        (dmi/'product_name').write_text('NUC11PAHi7')
        self.assertIsNone(u.external_power())
        (dmi/'product_name').write_text('NUC11PAHi5')
        (dmi/'chassis_type').write_text('10')
        self.assertIsNone(u.external_power())
        (dmi/'chassis_type').write_text('35')
        bat=supplies/'BAT0'
        bat.mkdir()
        (bat/'type').write_text('Battery')
        (bat/'scope').write_text('System')
        self.assertIsNone(u.external_power())

    def test_nuc_mains_always_override_fallback(self):
        dmi=self.replace(u,'DMI',u.RUN.parent/'board')
        supplies=self.replace(u,'SUPPLIES',u.RUN.parent/'power')
        dmi.mkdir()
        (dmi/'sys_vendor').write_text('Intel(R) Client Systems')
        (dmi/'product_name').write_text('NUC11PAHi5')
        (dmi/'chassis_type').write_text('35')
        ac=supplies/'Mains'
        ac.mkdir(parents=True)
        (ac/'type').write_text('Mains')
        self.assertIsNone(u.external_power())
        (ac/'online').write_text('0')
        self.assertIs(u.external_power(),False)
        (ac/'online').write_text('1')
        self.assertIs(u.external_power(),True)

    def test_cpu0_package_counters_only(self):
        d=self.replace(u,'THROTTLE',u.RUN.parent/'cpu0'/'thermal_throttle')
        d.mkdir(parents=True)
        (d/'core_throttle_count').write_text('19')
        self.assertIsNone(u.resources()['cpu_throttle_count'])
        self.assertIsNone(u.resources()['cpu_throttle_ms'])
        (d/'package_throttle_count').write_text('0')
        (d/'package_throttle_total_time_ms').write_text('unknown')
        self.assertEqual(u.resources()['cpu_throttle_count'],0)
        self.assertIsNone(u.resources()['cpu_throttle_ms'])
        (d/'package_throttle_count').write_text('32')
        (d/'package_throttle_total_time_ms').write_text('2480')
        got=u.resources()
        self.assertEqual((got['cpu_throttle_count'],got['cpu_throttle_ms']),(32,2480))
        self.assertIs(type(got['cpu_throttle_ms']),int)

    def test_cli_safety(self):
        for argv in [['restore','--unit',A],['status','--minutes','30'],['poweroff'],['profile','bad'],
                     ['turbo','--owner','-1'],['_watch','foo']]:
            with self.assertRaises(u.Problem):u.command(argv)
        self.assertFalse(self.actions)

if __name__=='__main__':unittest.main()

