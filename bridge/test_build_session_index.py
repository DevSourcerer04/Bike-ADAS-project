"""Focused boundary/corruption tests; all fixtures live in ignored outputs/."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import build_session_index as bridge


class SessionIndexTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='session-index-test-', dir=bridge.ROOT / 'outputs')
        self.work = Path(temporary.name).resolve()
        if not self.work.is_relative_to((bridge.ROOT / 'outputs').resolve()):
            raise RuntimeError('Test cleanup path escaped ignored outputs')
        self.addCleanup(temporary.cleanup)
        self.run_id = '20261015_172011_118055'
        self.run = self.work / self.run_id
        self.run.mkdir()
        self.out = self.work / 'index'
        self.evidence = self.work / 'evidence.md'
        def stamp(t):
            return (datetime(2026, 10, 15, tzinfo=timezone.utc) + timedelta(seconds=t)).isoformat(timespec='milliseconds')
        self.stamp = stamp
        self.rows = {
            'camera': [dict(ts_utc=stamp(t), elapsed_s=t, frame_index=i, width_px=640, height_px=480, detections=[])
                       for i,t in enumerate([.1,.2,.3],1)],
            'rplidar': [dict(ts_utc=stamp(t), elapsed_s=t, point_count=1,
                            point_fields=['quality','angle_deg','distance_mm'], points=[[15,0,1000]], closest_m_360=1)
                        for t in [.15,.2,.2,.4]],
            'tfmini': [dict(ts_utc=stamp(t), elapsed_s=t, distance_cm_raw=65535 if t==.2 else 100,
                           strength=200, valid=t!=.2, distance_m=None if t==.2 else 1)
                       for t in [.01,.05,.2,.4]],
            'mpu6050': [dict(ts_utc=stamp(t), elapsed_s=t, accel_g=[0,0,1], gyro_dps=[0,0,0], chip_temperature_c=40)
                        for t in [0,.1,.15,.2,.25,.3,.35]],
        }
        self.manifest = dict(started_utc=stamp(0), ended_utc=stamp(1), settings={'save_video':True},
                             files={s:f'{self.run_id}_{s}.jsonl' for s in bridge.SENSORS},
                             video=f'{self.run_id}_annotated.avi')
        self.save()

    def save(self):
        for role,rows in self.rows.items():
            (self.run/self.manifest['files'][role]).write_text(''.join(json.dumps(r)+'\n' for r in rows), encoding='utf-8')
        self.manifest['final_status'] = {s:dict(status='ok',error=None,last_utc=rows[-1]['ts_utc']) for s,rows in self.rows.items()}
        (self.run/f'{self.run_id}_run_info.json').write_text(json.dumps(self.manifest),encoding='utf-8')
        (self.run/self.manifest['video']).write_bytes(b'index-test fixture; video validated by hash only')
        self.trust_fixture()

    def trust_fixture(self):
        self.evidence.write_text('\n'.join(f'| `{p.name}` | {p.stat().st_size} | `{hashlib.sha256(p.read_bytes()).hexdigest()}` |'
                                           for p in sorted(self.run.iterdir())),encoding='utf-8')

    def build(self):
        return bridge.build(self.run,self.out,self.evidence)

    def frames(self):
        return [json.loads(line) for line in (self.out/'session_index.jsonl').read_text().splitlines()]

    def test_causal_ties_invalid_and_exclusive_imu_windows(self):
        summary=self.build()
        a,b,c=self.frames()
        self.assertIsNone(a['rplidar'])
        self.assertEqual(b['rplidar']['line'],3)  # Last equal-time line, not a future scan.
        self.assertEqual(b['rplidar']['age_ms'],0)
        self.assertEqual(c['rplidar']['age_ms'],100)
        self.assertFalse(b['tfmini']['valid'])
        self.assertIsNone(b['tfmini']['distance_m'])
        self.assertFalse(c['tfmini']['valid'])  # Never fall back to older valid range.
        self.assertEqual([(f['mpu6050']['line_start'],f['mpu6050']['line_end']) for f in (a,b,c)],[(1,2),(3,4),(5,6)])
        self.assertTrue(a['mpu6050']['window_start_inclusive'])
        self.assertFalse(b['mpu6050']['window_start_inclusive'])
        self.assertEqual(a['mpu6050']['first_sample']['elapsed_s'],0)
        imu=summary['associations']['mpu6050']
        self.assertEqual(imu['assigned_samples'],6)
        self.assertEqual(imu['first_frame_window']['sample_count'],2)
        self.assertEqual(imu['first_frame_window']['oldest_sample_age_ms'],100)
        self.assertEqual(imu['first_frame_window']['newest_sample_age_ms'],0)
        self.assertEqual(imu['unmatched_end_records'],1)
        self.assertEqual(summary['associations']['tfmini']['unmatched_startup_records'],1)
        self.assertEqual(summary['associations']['tfmini']['frames_referencing_invalid_record'],2)
        self.assertTrue(all(v is None for f in (a,b,c) for v in f['unavailable'].values()))
        self.assertEqual(a['ts_utc'],self.rows['camera'][0]['ts_utc'])

    def test_empty_imu_windows_and_deterministic_rebuild(self):
        self.rows['mpu6050']=[self.rows['mpu6050'][0],self.rows['mpu6050'][-1]]
        self.save()
        first=self.build()
        old={p.name:p.read_bytes() for p in self.out.iterdir()}
        self.build()
        self.assertEqual(old,{p.name:p.read_bytes() for p in self.out.iterdir()})
        self.assertEqual(first['associations']['mpu6050']['empty_frame_windows'],2)
        self.assertIsNone(self.frames()[1]['mpu6050']['line_start'])

    def test_hash_tamper_is_rejected(self):
        p=self.run/self.manifest['files']['camera']
        data=p.read_bytes()
        p.write_bytes(b'x'+data[1:])
        with self.assertRaisesRegex(bridge.InputError,'SHA-256 mismatch'):
            self.build()
        self.assertFalse(self.out.exists())

    def test_manifest_path_traversal_rejected(self):
        self.manifest['files']['camera']='../escape.jsonl'
        p=self.run/f'{self.run_id}_run_info.json'
        p.write_text(json.dumps(self.manifest),encoding='utf-8')
        self.trust_fixture()
        with self.assertRaisesRegex(bridge.InputError,'manifest sensor filenames'):
            self.build()

    def test_camera_gap_and_boolean_dimension_rejected(self):
        self.rows['camera'][1]['frame_index']=3
        self.save()
        with self.assertRaisesRegex(bridge.InputError,'frame_index'):
            self.build()
        self.rows['camera'][1]['frame_index']=2
        self.rows['camera'][1]['width_px']=True
        self.save()
        with self.assertRaisesRegex(bridge.InputError,'positive integers'):
            self.build()

    def test_corrupt_json_does_not_replace_existing_outputs(self):
        self.build()
        old={p.name:p.read_bytes() for p in self.out.iterdir()}
        p=self.run/self.manifest['files']['tfmini']
        p.write_text(p.read_text()+'{bad json}\n',encoding='utf-8')
        self.trust_fixture()
        with self.assertRaisesRegex(bridge.InputError,'tfmini.jsonl:5'):
            self.build()
        self.assertEqual(old,{p.name:p.read_bytes() for p in self.out.iterdir()})

    def test_unsorted_sensor_nonfinite_and_duplicate_keys_rejected(self):
        self.rows['mpu6050'][1]['elapsed_s']=-1
        self.save()
        with self.assertRaisesRegex(bridge.InputError,'nonnegative'):
            self.build()
        self.rows['mpu6050'][1]['elapsed_s']=0.2
        self.save()
        with self.assertRaisesRegex(bridge.InputError,'out of order'):
            self.build()
        with self.assertRaisesRegex(bridge.InputError,'non-finite'):
            bridge.parse_json('{"v":NaN}','fixture')
        with self.assertRaisesRegex(bridge.InputError,'duplicate JSON key'):
            bridge.parse_json('{"v":1,"v":2}','fixture')

    def test_output_cannot_target_source(self):
        with self.assertRaisesRegex(bridge.InputError,'out-dir'):
            bridge.build(self.run,bridge.ROOT/'pi_recorder',self.evidence)


if __name__=='__main__':
    unittest.main()
