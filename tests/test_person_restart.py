"""Person/reopen sequencing and USB attribution without SSH or real hardware."""
import importlib.util
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT=Path(__file__).resolve().parents[1]


def load(name,path):
    spec=importlib.util.spec_from_file_location(name,ROOT/path)
    module=importlib.util.module_from_spec(spec)
    with mock.patch.object(sys,'path',[str(ROOT/'scripts')]+sys.path):
        spec.loader.exec_module(module)
    return module


class PersonRestartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.remote=load('person_remote_test','scripts/pi_phase2d_deploy.py')
        cls.local=load('person_local_test','scripts/Inspect-PersonRestartTest.py')

    def sequence(self,fail_first=False,bad_power=False):
        r=self.remote
        with tempfile.TemporaryDirectory(dir=ROOT/'data') as tmp:
            base=Path(tmp).resolve()
            root=base/'sequence'
            installed=base/'installed'
            root.mkdir()
            installed.mkdir()
            (installed/'main.py').write_bytes(b'preserve installed source')
            def fake_bench(folder,state,**options):
                self.assertEqual(options,{'seconds':30,'usb_diagnostics':True})
                run_id='20000101_000000_'+('000001' if folder.name=='first' else '000002')
                state.update(run_id=run_id,bench_exit=1 if fail_first and folder.name=='first' else 0)
                diagnostics={'protected_unchanged':True,'power_samples':[{'mask':0},{'mask':1 if bad_power else 0}],
                             'kernel_after':{'stdout':'cp210x ttyUSB1: failed set request 0x12 status: -110'}}
                (folder/'bench_evidence.json').write_text(json.dumps(diagnostics))
                manifest={'final_status':{s:{'status':'ok'} for s in ('camera','rplidar','tfmini','mpu6050')}}
                (installed/(run_id+'_run_info.json')).write_text(json.dumps(manifest))
            with mock.patch.object(r,'INSTALLED',installed), \
                 mock.patch.object(r,'prepare_installed_test',side_effect=lambda *a:{'mode':'test_only'}), \
                 mock.patch.object(r,'bench',side_effect=fake_bench) as bench, \
                 mock.patch.object(r,'deploy',side_effect=AssertionError('must not deploy')) as deploy:
                r.person_restart_sequence(root,{'reviewed':'hashes'})
                sequence=json.loads((root/'sequence.json').read_text())
                self.assertEqual((installed/'main.py').read_bytes(),b'preserve installed source')
                deploy.assert_not_called()
                return sequence,bench.call_count

    def test_timeout_does_not_hide_next_run_test(self):
        result,calls=self.sequence()
        self.assertEqual(calls,2)
        self.assertEqual([r['label'] for r in result['runs']],['first','reopen'])
        self.assertEqual(result['status'],'two_captures_finished_review_pending')

    def test_failed_first_capture_is_not_retried(self):
        result,calls=self.sequence(fail_first=True)
        self.assertEqual(calls,1)
        self.assertEqual(result['status'],'incomplete')
        self.assertTrue(result['ended_utc'])

    def test_power_warning_stops_followup(self):
        result,calls=self.sequence(bad_power=True)
        self.assertEqual(calls,1)
        self.assertIn('power',result['error'])

    def test_error_is_attributed_to_recorded_port_not_assumed_sensor(self):
        device={'idVendor':'10c4','idProduct':'ea60','usb_device':'/sys/devices/usb/1-2',
                'product':'CP2102 USB to UART Bridge Controller','serial':'0001'}
        evidence={'kernel_after':{'stdout':'2026-10-16T05:11:41+05:30 bikepi kernel: cp210x ttyUSB1: failed set request 0x12 status: -110'},
                  'usb_before':{'serial_devices':{'ttyUSB1':device}},'usb_after':{'serial_devices':{'ttyUSB1':device}}}
        result=self.local.usb_events(evidence,{'settings':{'lidar_port':'/dev/ttyUSB1','tfmini_port':'/dev/ttyUSB0'}})
        self.assertEqual(result[0]['logged_sensor_role'],'rplidar')
        self.assertEqual(result[0]['usb_before']['idVendor'],'10c4')
        self.assertEqual(result[0]['status'],-110)
        result=self.local.usb_events(evidence,{'settings':{'lidar_port':'/dev/ttyUSB2','tfmini_port':'/dev/ttyUSB0'}})
        self.assertEqual(result[0]['logged_sensor_role'],'unmapped')

    def test_missing_usb_identity_is_not_treated_as_verified(self):
        self.assertIsNone(self.local.usb_identity({}))
        self.assertIsNone(self.local.usb_identity({'product':'CP2102'}))

    def test_usb_identity_snapshot_reads_without_changing_fixture(self):
        r=self.remote
        with tempfile.TemporaryDirectory(dir=ROOT/'data') as tmp:
            base=Path(tmp).resolve()
            dev=base/'dev'
            dev.mkdir()
            (dev/'ttyUSB1').write_bytes(b'fake device node')
            sysfs=base/'sys/class/tty'
            device=sysfs/'ttyUSB1/device'
            device.mkdir(parents=True)
            (device/'idVendor').write_text('10c4\n')
            (device/'idProduct').write_text('ea60\n')
            (device/'product').write_text('CP2102\n')
            def files():
                return {str(p):p.read_bytes() for p in base.rglob('*') if p.is_file()}
            before=files()
            paths={'/dev':dev,'/sys/class/tty':sysfs}
            with mock.patch.object(r,'Path',side_effect=lambda n:paths[n]), \
                 mock.patch.object(r.support,'command',return_value={'returncode':0,'stdout':'ID_USB_DRIVER=cp210x'}) as command:
                result=r.usb_snapshot()
            self.assertEqual(result['serial_devices']['ttyUSB1']['idVendor'],'10c4')
            self.assertEqual(before,files())
            self.assertTrue(all(c.args[0][:2]==['udevadm','info'] for c in command.call_args_list))

    def test_local_person_selection_and_failed_reopen_reporting(self):
        local=self.local
        for failed_reopen in (False,True):
            with self.subTest(failed_reopen=failed_reopen), tempfile.TemporaryDirectory(dir=ROOT/'data') as tmp:
                base=Path(tmp).resolve()
                transaction='20000101_000000_000000'
                folder=base/'data'/transaction
                folder.mkdir(parents=True)
                runs=[{'label':label,'run_id':'20000101_000000_'+number}
                      for label,number in [('first','000001'),('reopen','000002')]]
                (folder/'sequence.json').write_text(json.dumps({'transaction_id':transaction,'runs':runs}))
                device={'idVendor':'10c4','idProduct':'ea60','usb_device':'/sys/usb/1-2','serial':'0001'}
                machine_reports={}
                for run in runs:
                    run_id=run['run_id']
                    directory=folder/run_id
                    directory.mkdir()
                    manifest={'settings':{'lidar_port':'/dev/ttyUSB1'},'files':{'camera':run_id+'_camera.jsonl'},
                              'video':run_id+'_annotated.avi','raw_video':run_id+'_raw.avi'}
                    (directory/(run_id+'_run_info.json')).write_text(json.dumps(manifest))
                    evidence={'usb_before':{'serial_devices':{'ttyUSB1':device}},
                              'usb_after':{'serial_devices':{'ttyUSB1':device}},
                              'kernel_after':{'stdout':'cp210x ttyUSB1: failed set request 0x12 status: -110'}}
                    (directory/'bench_evidence.json').write_text(json.dumps(evidence))
                    rows=[{'frame_index':i,'detections':([{'class':'person'}] if i in (2,4) else [{'class':'car'}])}
                          for i in range(1,5)]
                    (directory/manifest['files']['camera']).write_text(''.join(json.dumps(r)+'\n' for r in rows))
                    machine_reports[run_id]={'manifest':manifest,'machine_checks_passed':True,
                        'bench_checks_passed_except_visual_review':True,'bench_diagnostics':{},
                        'streams':{n:{'records':4} for n in ('camera','rplidar','tfmini','mpu6050')}}
                def inspect(directory,hashes):
                    if failed_reopen and directory.name.endswith('000002'):
                        raise ValueError('empty RPLIDAR log after reopen')
                    output=base/'outputs/raw_video_bench'/directory.name
                    output.mkdir(parents=True)
                    (output/'comparison.json').write_text(json.dumps(machine_reports[directory.name]))
                    return 0
                checker=SimpleNamespace(inspect_run=inspect,
                        save_preview_frames=mock.Mock(side_effect=lambda p,indices,out,role:[{'frame_index':i} for i in sorted(indices)]))
                with mock.patch.object(local,'ROOT',base), mock.patch.object(local,'load_checker',return_value=checker), \
                     mock.patch.object(local.subprocess,'run',return_value=SimpleNamespace(returncode=0)), \
                     redirect_stdout(io.StringIO()):
                    result=local.inspect_sequence(folder)
                report=json.loads((base/'outputs/person_restart'/transaction/'person_restart_summary.json').read_text())
                self.assertEqual(report['runs'][0]['selected_person_frames'],[2,4])
                self.assertIn('Pending',report['visual_review'])
                self.assertEqual(result,1 if failed_reopen else 0)
                if failed_reopen:
                    self.assertIn('empty RPLIDAR',report['runs'][1]['inspection_error'])
                    self.assertFalse(report['checks']['two_complete_captures'])
                else:
                    self.assertIn('next 30-second capture succeeded',report['reopen_finding'])


if __name__=='__main__':
    unittest.main()
