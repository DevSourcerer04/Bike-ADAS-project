"""Focused bench safeguards, with fake diagnostics and no SSH/hardware."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class BenchGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.remote = load('remote_bench_test', 'pi_phase2c_bench.py')
        cls.checker = load('checker_bench_test', 'Inspect-RawVideoBench.py')

    def test_active_service_refuses_before_creating_stage(self):
        remote = self.remote
        with mock.patch.object(remote, 'command', return_value={
                'returncode': 0, 'stdout': 'ActiveState=active\nMainPID=999', 'stderr': ''}), \
                mock.patch.object(Path, 'iterdir', return_value=iter([])):
            with self.assertRaisesRegex(RuntimeError, 'Quiet-period check failed'):
                remote.quiet_snapshot()

    def test_stage_hash_mismatch_and_symlink_refused(self):
        remote = self.remote
        with tempfile.TemporaryDirectory(dir=ROOT/'data') as tmp:
            stage = Path(tmp).resolve()
            expected = {}
            for name in remote.SOURCES:
                (stage/name).write_bytes(b'candidate')
                expected[name] = remote.sha(stage/name)
            with mock.patch.object(remote, 'STAGE', stage):
                remote.verified_stage(expected)
                (stage/'main.py').write_bytes(b'changed')
                with self.assertRaisesRegex(RuntimeError, 'hash mismatch'):
                    remote.verified_stage(expected)
                # Windows may not permit symlinks; test the explicit guard itself.
                with mock.patch.object(Path, 'is_symlink', return_value=True):
                    with self.assertRaisesRegex(RuntimeError, 'symlink'):
                        remote.verified_stage(expected)

    def test_collect_refuses_unfinalized_capture(self):
        remote = self.remote
        with tempfile.TemporaryDirectory(dir=ROOT/'data') as tmp:
            stage = Path(tmp).resolve()
            (stage/'bench_evidence.json').write_text('{}', encoding='utf-8')
            with mock.patch.object(remote, 'STAGE', stage), mock.patch.object(remote, 'quiet_snapshot'):
                with self.assertRaisesRegex(RuntimeError, 'not finalized'):
                    remote.collect()
            self.assertEqual([p.name for p in stage.iterdir()], ['bench_evidence.json'])

    def test_preexisting_power_history_is_distinguished_from_new_warnings(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'data') as tmp:
            folder = Path(tmp).resolve()
            evidence = dict(recorder_exit_code=0, official_power_supply_user_confirmed=True,
                            installed_unchanged=True, quiet_after={},
                            power_samples=[{'utc':'before','mask':0x50000}, {'utc':'after','mask':0x50000}],
                            kernel_after={'returncode':0,'stdout':'','stderr':''})
            def inspect():
                (folder/'bench_evidence.json').write_text(json.dumps(evidence), encoding='utf-8')
                return self.checker.inspect_power(folder)
            report, passed = inspect()
            self.assertTrue(passed)
            self.assertEqual(report['historical_warning_bits_present_before'],0x50000)
            evidence['power_samples'][1]['mask'] = 0x50005
            self.assertFalse(inspect()[1])
            evidence['power_samples'][1]['mask'] = 0x70000
            self.assertFalse(inspect()[1])
            evidence['power_samples'][1]['mask'] = 0x50000
            evidence['kernel_after']['stderr'] = 'Hint: You are currently not seeing messages from other users'
            self.assertFalse(inspect()[1])

    def test_failed_launcher_diagnostics_can_be_collected_without_recording(self):
        remote = self.remote
        with tempfile.TemporaryDirectory(dir=ROOT/'data') as tmp:
            stage = Path(tmp).resolve()
            evidence = dict(started_utc='2026-10-16T00:00:00.123456+00:00', ended_utc='done', recorder_exit_code=1)
            (stage/'bench_evidence.json').write_text(json.dumps(evidence), encoding='utf-8')
            (stage/'bench_console.log').write_text('Missing device', encoding='utf-8')
            with mock.patch.object(remote, 'STAGE', stage), mock.patch.object(remote, 'quiet_snapshot'):
                first = remote.collect()
                second = remote.collect()
            self.assertEqual(first, second)
            self.assertEqual(len(first['missing_artifacts']), 7)
            self.assertEqual(first['run_id'], '20261016_000000_123456')


if __name__ == '__main__':
    unittest.main()
