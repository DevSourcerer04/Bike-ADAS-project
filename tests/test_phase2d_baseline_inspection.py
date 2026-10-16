"""Read-only inspection safeguards and verified-baseline consistency."""
import base64
from contextlib import redirect_stdout
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


class BaselineInspectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec=importlib.util.spec_from_file_location('baseline_inspection_test', ROOT/'scripts/Inspect-Phase2DBaseline.py')
        cls.helper=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.helper)

    def test_expected_deployment_hashes_match_documented_and_verified_git_bytes(self):
        expected=self.helper.literal_baseline((ROOT/'scripts/pi_phase2d_deploy.py').read_bytes())
        docs=(ROOT/'docs/PI_CAPTURE_EVIDENCE.md').read_text(encoding='utf-8')
        documented=dict(re.findall(r'\| `pi_recorder/([^`]+)` \| \d+ \| `([0-9a-f]{64})` \|',docs))
        for name,digest in expected.items():
            data=subprocess.check_output(['git','-C',str(ROOT),'show','6ebc6f1:pi_recorder/'+name])
            self.assertEqual(digest,documented[name],name)
            self.assertEqual(digest,hashlib.sha256(data).hexdigest(),name)

    def test_snapshot_bytes_require_hash_and_stability(self):
        data=b'preserve this Pi change\n'
        entry=dict(path='/fixture/main.py',exists=True,bytes=len(data),stable_during_read=True,
                   sha256=hashlib.sha256(data).hexdigest(),base64=base64.b64encode(data).decode())
        self.assertEqual(self.helper.decode_snapshot(entry),data)
        with self.assertRaisesRegex(ValueError,'unstable'):
            self.helper.decode_snapshot(dict(entry,stable_during_read=False))
        with self.assertRaisesRegex(ValueError,'hash/size'):
            self.helper.decode_snapshot(dict(entry,sha256='0'*64))

    def test_read_only_snapshot_keeps_fixture_unchanged_and_only_calls_systemctl_show(self):
        h=self.helper
        with tempfile.TemporaryDirectory(dir=ROOT/'data') as tmp:
            base=Path(tmp).resolve()
            installed=base/'installed'
            installed.mkdir()
            transactions=base/'transactions'
            root=transactions/'20261015_231739_052590'
            (root/'candidate').mkdir(parents=True)
            (installed/'main.py').write_bytes(b'original bytes\n')
            unit=base/'unit'
            unit.write_bytes(b'original service\n')
            def inventory():
                return {str(p): (p.read_bytes(),p.stat().st_mtime_ns) for p in base.rglob('*') if p.is_file()}
            before=inventory()
            paths={'/home/bikepi/bike_adas':installed,'/home/bikepi/bike_adas_phase2d':transactions,
                   '/etc/systemd/system/bike-adas.service':unit}
            with mock.patch.object(h,'Path',side_effect=lambda name:paths[name]), \
                 mock.patch.object(h.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='inactive',stderr='')) as command:
                result=h.remote_snapshot('20261015_231739_052590')
            self.assertEqual(command.call_args.args[0][:3],['systemctl','show','bike-adas.service'])
            self.assertEqual(command.call_count,1)
            self.assertEqual(inventory(),before)
            self.assertEqual(h.decode_snapshot(result['files'][str(installed/'main.py')]),b'original bytes\n')

    def test_logical_diff_does_not_hide_real_edits_or_confuse_crlf(self):
        self.assertEqual(self.helper.text_diff(b'a\n',b'a\r\n','old','new'),'\n')
        diff=self.helper.text_diff(b'a\n',b'a\n# actual Pi improvement\n','old','new')
        self.assertIn('+# actual Pi improvement',diff)

    def test_local_comparison_preserves_unreviewed_pi_change_and_reports_diff(self):
        h=self.helper
        transaction='20261015_231739_052590'
        installed='/home/bikepi/bike_adas/'
        stage=f'/home/bikepi/bike_adas_phase2d/{transaction}/candidate/'
        def entry(path,data):
            return dict(path=path,exists=True,bytes=len(data),sha256=h.sha(data),stable_during_read=True,
                        base64=base64.b64encode(data).decode())
        files={}
        for name in h.SOURCE_NAMES:
            data=subprocess.check_output(['git','-C',str(ROOT),'show','6ebc6f1:pi_recorder/'+name])
            if name=='main.py':
                data+=b'\n# actual preserved Pi change\n'
            files[installed+name]=entry(installed+name,data)
        for name in ('pi_phase2d_deploy.py','pi_phase2c_bench.py'):
            files[stage+name]=entry(stage+name,(ROOT/'scripts'/name).read_bytes())
        unit='/etc/systemd/system/bike-adas.service'
        files[unit]=entry(unit,subprocess.check_output(['git','-C',str(ROOT),'show','6ebc6f1:pi_recorder/systemd/bike-adas.service']))
        for name in ('transaction.json','bench_evidence.json','bench_console.log'):
            path=f'/home/bikepi/bike_adas_phase2d/{transaction}/{name}'
            files[path]={'path':path,'exists':False}
        snapshot={'transaction_id':transaction,'files':files,'transaction_inventory':[],
                  'service':{'returncode':0,'stdout':'inactive','stderr':''}}
        with tempfile.TemporaryDirectory(dir=ROOT/'outputs') as tmp:
            report=Path(tmp)/'snapshot.json'
            report.write_text(json.dumps(snapshot),encoding='utf-8')
            original=report.read_bytes()
            with redirect_stdout(io.StringIO()):
                h.compare_local(report)
            self.assertEqual(report.read_bytes(),original)
            result=json.loads((report.parent/'comparison.json').read_text())
            self.assertFalse(result['deployment_authorized_by_this_report'])
            self.assertTrue(result['local_expected_hashes_match_provenance'])
            self.assertIn('unreviewed',result['installed_main_identity'])
            self.assertIn('+# actual preserved Pi change',(report.parent/'source_differences.diff').read_text())


if __name__=='__main__':
    unittest.main()
