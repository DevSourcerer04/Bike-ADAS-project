"""Transaction/rollback safeguards and launcher defaults, without SSH/hardware."""
from contextlib import nullcontext
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
QUIET = {'service': {'returncode': 0, 'stdout':
         'ExecStart={ path=/bin/bash ; argv[]=/bin/bash /home/bikepi/bike_adas/record.sh 600 ; }'}}


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, 'path', [str(ROOT/'scripts')] + sys.path):
        spec.loader.exec_module(module)
    return module


class DeploymentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.remote = load('phase2d_test', 'scripts/pi_phase2d_deploy.py')
        cls.checker = load('phase2d_checker_test', 'scripts/Inspect-RawVideoBench.py')

    def fixture(self, folder):
        remote = self.remote
        installed = folder/'installed'
        installed.mkdir()
        root = folder/'transaction'
        candidate = root/'candidate'
        candidate.mkdir(parents=True)
        for name in remote.SOURCE_BACKUPS:
            (installed/name).write_bytes(('original '+name).encode())
        (installed/'mobilenet_iter_73000.caffemodel').write_bytes(b'unit-test fake model; not weights')
        old = installed/'20000101_000000_000000_camera.jsonl'
        old.write_bytes(b'original capture must stay untouched\n')
        unit = folder/'systemd_unit'
        unit.write_bytes((installed/'bike-adas.service').read_bytes())
        (candidate/'main.py').write_bytes(b'print("candidate")\n')
        (candidate/'record.sh').write_bytes(b'#!/bin/bash\nexit 0\n')
        expected = {n: remote.support.sha(candidate/n) for n in remote.TARGETS}
        baseline = {n: remote.support.sha(installed/n) for n in remote.BASELINE}
        return installed, root, unit, expected, baseline

    def mocks(self, installed, unit, baseline):
        r = self.remote
        return mock.patch.multiple(r, INSTALLED=installed, UNIT=unit, BASELINE=baseline,
                                   installed_lock=lambda: nullcontext())

    @staticmethod
    def portable_replace(source, target, metadata):
        # Stand in for Linux atomic replacement; transaction/backup logic stays real.
        target.write_bytes(source.read_bytes())

    def test_successful_backup_deployment_and_explicit_rollback(self):
        r = self.remote
        with tempfile.TemporaryDirectory(dir=ROOT/'data') as tmp:
            installed, root, unit, expected, baseline = self.fixture(Path(tmp))
            original = {p.name:p.read_bytes() for p in installed.iterdir()}
            with self.mocks(installed,unit,baseline), \
                 mock.patch.object(r.support,'PYTHON',Path(sys.executable)), \
                 mock.patch.object(r.support,'command',return_value={'returncode':0,'stdout':'','stderr':''}), \
                 mock.patch.object(r.support,'power_sample',return_value={'mask':0}), \
                 mock.patch.object(r.support,'quiet_snapshot',return_value=QUIET), \
                 mock.patch.object(r,'replace_source',side_effect=self.portable_replace):
                state = r.deploy(root,expected)
                self.assertEqual(state['status'],'deployed_test_pending')
                self.assertEqual(len(state['backups']),8)
                r.verify_backups(root,state)
                r.verify_protected(state)
                self.assertEqual(unit.read_bytes(),original['bike-adas.service'])
                self.assertEqual((installed/'run_recording.py').read_bytes(),original['run_recording.py'])
                self.assertFalse((root/'backup/mobilenet_iter_73000.caffemodel').exists())
                result = r.rollback(root)
                self.assertEqual(result['status'],'rolled_back')
                self.assertEqual({p.name:p.read_bytes() for p in installed.iterdir()},original)

    def test_second_replacement_failure_restores_both_originals(self):
        r = self.remote
        with tempfile.TemporaryDirectory(dir=ROOT/'data') as tmp:
            installed, root, unit, expected, baseline = self.fixture(Path(tmp))
            originals = {n:(installed/n).read_bytes() for n in r.TARGETS}
            def replace(source,target,metadata):
                if source.parent.name=='candidate' and target.name=='record.sh':
                    raise OSError('simulated second replacement failure')
                self.portable_replace(source,target,metadata)
            with self.mocks(installed,unit,baseline), \
                 mock.patch.object(r.support,'PYTHON',Path(sys.executable)), \
                 mock.patch.object(r.support,'command',return_value={'returncode':0}), \
                 mock.patch.object(r.support,'power_sample',return_value={'mask':0}), \
                 mock.patch.object(r.support,'quiet_snapshot',return_value=QUIET), \
                 mock.patch.object(r,'replace_source',side_effect=replace):
                with self.assertRaisesRegex(OSError,'second replacement'):
                    r.deploy(root,expected)
            self.assertEqual({n:(installed/n).read_bytes() for n in r.TARGETS},originals)
            self.assertEqual(json.loads((root/'transaction.json').read_text())['status'],'automatically_rolled_back')

    def test_tampered_candidate_stops_before_backup_or_installed_write(self):
        r = self.remote
        with tempfile.TemporaryDirectory(dir=ROOT/'data') as tmp:
            installed, root, unit, expected, baseline = self.fixture(Path(tmp))
            (root/'candidate/main.py').write_bytes(b'tampered')
            with self.mocks(installed,unit,baseline), mock.patch.object(r,'replace_source') as replace:
                with self.assertRaisesRegex(RuntimeError,'Candidate hash mismatch'):
                    r.deploy(root,expected)
                replace.assert_not_called()
            self.assertFalse((root/'backup').exists())

    def test_corrupt_backup_prevents_any_rollback_replacement(self):
        r = self.remote
        with tempfile.TemporaryDirectory(dir=ROOT/'data') as tmp:
            folder=Path(tmp)
            (folder/'backup').mkdir()
            (folder/'backup/main.py').write_bytes(b'corrupt')
            state={'backups':{'main.py':{'sha256':'0'*64}}}
            (folder/'transaction.json').write_text(json.dumps(state),encoding='utf-8')
            with mock.patch.object(r,'installed_lock',return_value=nullcontext()), \
                 mock.patch.object(r.support,'quiet_snapshot'), \
                 mock.patch.object(r,'replace_source') as replace:
                with self.assertRaisesRegex(RuntimeError,'Backup hash mismatch'):
                    r.rollback(folder)
                replace.assert_not_called()

    def test_unexpected_loaded_service_command_refused(self):
        self.remote.verify_service_workflow(QUIET)
        with self.assertRaisesRegex(RuntimeError,'Loaded service'):
            self.remote.verify_service_workflow({'service':{'returncode':0,'stdout':
                'ExecStart={ argv[]=/bin/bash /home/bikepi/other/record.sh 600 ; }'}})

    def test_raw_is_default_for_600_and_60_seconds_with_explicit_opt_out(self):
        bash=Path('C:/Program Files/Git/bin/bash.exe')
        bash=str(bash) if bash.is_file() else shutil.which('bash')
        if not bash:
            self.skipTest('No Bash available; no installation attempted')
        # Execute the real launcher argument parsing up to the hardware preflight.
        prefix=(ROOT/'pi_recorder/record.sh').read_text().split('if [[ ! -x "$PYTHON" ]]')[0]
        with tempfile.TemporaryDirectory(dir=ROOT/'data') as tmp:
            script=Path(tmp)/'argument_probe.sh'
            script.write_text(prefix+'printf "%s\\n" "$SECONDS_TO_RECORD" "${raw_video_args[*]}"\n',encoding='utf-8',newline='\n')
            for args,expected in [([],['600','--save-raw-video']),(['60'],['60','--save-raw-video']),
                                  (['600','--save-raw-video'],['600','--save-raw-video']),
                                  (['60','--no-raw-video'],['60',''])]:
                result=subprocess.run([bash,str(script),*args],capture_output=True,text=True)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertEqual(result.stdout.splitlines(),expected)

    def test_installed_bench_requires_protected_files_and_stationary_confirmation(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'data') as tmp:
            folder=Path(tmp)
            evidence=dict(phase='2D',recorder_exit_code=0,official_power_supply_user_confirmed=True,
                          installed_unchanged=True,quiet_after={},protected_unchanged=True,
                          stationary_user_confirmed=True,power_samples=[{'utc':'before','mask':0},{'utc':'after','mask':0}],
                          kernel_after={'returncode':0,'stdout':'','stderr':''})
            def inspect():
                (folder/'bench_evidence.json').write_text(json.dumps(evidence),encoding='utf-8')
                return self.checker.inspect_power(folder)[1]
            self.assertTrue(inspect())
            evidence['protected_unchanged']=False
            self.assertFalse(inspect())
            evidence['protected_unchanged']=True
            evidence['stationary_user_confirmed']=False
            self.assertFalse(inspect())

    def test_installed_test_preparation_preserves_all_source_and_creates_no_backup(self):
        r=self.remote
        with tempfile.TemporaryDirectory(dir=ROOT/'data') as tmp:
            installed,root,unit,_,baseline=self.fixture(Path(tmp).resolve())
            original={p.name:p.read_bytes() for p in installed.iterdir()}
            expected={str(p):r.support.sha(p) for p in [installed/n for n in r.SOURCE_BACKUPS]+[unit]}
            with self.mocks(installed,unit,baseline), \
                 mock.patch.object(r.support,'PYTHON',Path(sys.executable)), \
                 mock.patch.object(r.support,'command',return_value={'returncode':0}), \
                 mock.patch.object(r.support,'quiet_snapshot',return_value=QUIET), \
                 mock.patch.object(r,'deploy') as deploy, mock.patch.object(r,'replace_source') as replace:
                state=r.prepare_installed_test(root,expected)
                self.assertEqual(state['mode'],'test_only')
                self.assertEqual(len(state['protected']),9)
                self.assertFalse((root/'backup').exists())
                self.assertEqual({p.name:p.read_bytes() for p in installed.iterdir()},original)
                deploy.assert_not_called()
                replace.assert_not_called()
                with self.assertRaisesRegex(RuntimeError,'rollback is not applicable'):
                    r.rollback(root)

    def test_installed_test_refuses_drift_from_reviewed_snapshot(self):
        r=self.remote
        with tempfile.TemporaryDirectory(dir=ROOT/'data') as tmp:
            installed,root,unit,_,baseline=self.fixture(Path(tmp).resolve())
            expected={str(p):r.support.sha(p) for p in [installed/n for n in r.SOURCE_BACKUPS]+[unit]}
            (installed/'record.sh').write_bytes(b'another change after inspection')
            with self.mocks(installed,unit,baseline), mock.patch.object(r.support,'quiet_snapshot',return_value=QUIET):
                with self.assertRaisesRegex(RuntimeError,'changed since reviewed inspection'):
                    r.prepare_installed_test(root,expected)
            self.assertFalse((root/'transaction.json').exists())
            self.assertEqual((installed/'record.sh').read_bytes(),b'another change after inspection')

    def test_installed_test_dispatch_cannot_call_deployment(self):
        r=self.remote
        with tempfile.TemporaryDirectory(dir=ROOT/'data') as tmp:
            root=Path(tmp).resolve()
            installed=root/'installed'
            installed.mkdir()
            with mock.patch.object(r,'INSTALLED',installed), \
                 mock.patch.object(r,'__file__',str(root/'candidate/pi_phase2d_deploy.py')), \
                 mock.patch.object(r,'location',return_value=root), \
                 mock.patch.object(r.os,'getuid',return_value=1000,create=True), \
                 mock.patch.object(Path,'home',return_value=Path('/home/bikepi')), \
                 mock.patch.object(r,'prepare_installed_test',return_value={'mode':'test_only'}) as prepare, \
                 mock.patch.object(r,'bench') as bench, mock.patch.object(r,'collect',return_value={'mode':'test_only'}), \
                 mock.patch.object(r,'deploy',side_effect=AssertionError('must never deploy')) as deploy:
                request={'mode':'test_installed','transaction_id':'fixture','expected':{},'official_stationary':True}
                self.assertEqual(r.dispatch(request)['mode'],'test_only')
                prepare.assert_called_once()
                bench.assert_called_once()
                deploy.assert_not_called()


if __name__=='__main__':
    unittest.main()
