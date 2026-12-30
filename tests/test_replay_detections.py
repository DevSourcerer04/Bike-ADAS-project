"""Replay contract checks only: no detector, training, codec or hardware required."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('replay_detections', ROOT / 'scripts/replay_detections.py')
replay = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(replay)


class ReplayTests(unittest.TestCase):
    def test_custom_and_coco_map_to_actual_scorer_ids(self):
        custom = replay.class_mapping(list(replay.NAMES))
        self.assertEqual(custom[4], (4, 5, 'Bus'))
        self.assertEqual(custom[5], (5, 7, 'Truck'))
        self.assertEqual(custom[0], (0, 0, 'Pedestrian'))
        coco = [f'other_{i}' for i in range(80)]
        for idx, name in zip(replay.SCORER_IDS, replay.NAMES):
            coco[idx] = name
        mapping = replay.class_mapping(coco)
        self.assertEqual(mapping[7], (5, 7, 'Truck'))
        self.assertNotIn(4, mapping)
        with self.assertRaisesRegex(ValueError, 'expected six-class order'):
            replay.class_mapping(['car', 'van', 'bus', 'person', 'bike', 'auto', 'animal'])

    def test_detection_record_and_safety_unavailability(self):
        result = replay.detection_record(4, [1, 2, 10, 20], .9,
                                         replay.class_mapping(replay.NAMES))
        self.assertEqual(result['class_id'], 5)
        self.assertEqual(result['bbox'], [1., 2., 10., 20.])
        for bad in ([0, 0, float('nan'), 5], [0, 0, 0, 1]):
            with self.assertRaises(ValueError):
                replay.detection_record(0, bad, .9, replay.class_mapping(replay.NAMES))
        status = replay.safety_unavailable()
        self.assertIsNone(status['safety_score'])
        self.assertIsNone(status['risk_label'])
        self.assertEqual(status['status'], 'unavailable')
        self.assertTrue(status['missing_inputs'])

    def test_pi_raw_video_and_log_discovery(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'run_raw.avi').write_bytes(b'fixture only, not decoded')
            info = root / 'run_run_info.json'
            info.write_text(json.dumps({'raw_video': 'run_raw.avi'}))
            row = {'frame_index': 1, 'elapsed_s': .5, 'ts_utc': '2026-11-26T00:00:00Z',
                   'width_px': 32, 'height_px': 32}
            (root / 'run_camera.jsonl').write_text(json.dumps(row) + '\n')
            video, camera, rows, sensors = replay.discover_recording(root)
            self.assertEqual(video.name, 'run_raw.avi')
            self.assertEqual(rows[0]['elapsed_s'], .5)
            self.assertEqual(sensors['tfmini'], [])
            info.write_text(json.dumps({'raw_video': None}))
            with self.assertRaisesRegex(ValueError, 'no raw_video'):
                replay.discover_recording(root)

    def test_dry_run_has_no_heavy_imports_or_output(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            video, checkpoint, output = root / 'clip.mp4', root / 'model.pt', root / 'out'
            video.write_bytes(b'dry-run fixture only')
            checkpoint.write_bytes(b'not a model; dry-run does not load weights')
            args = replay.parser().parse_args(['--video', str(video), '--checkpoint', str(checkpoint),
                                               '--output', str(output), '--dry-run'])
            result = replay.replay(args)
            self.assertFalse(result['model_loaded'])
            self.assertFalse(result['video_decoded'])
            self.assertFalse(output.exists())
            code = ("import runpy,sys; m=runpy.run_path(sys.argv[1]); "
                    "assert not any(x in sys.modules for x in ['cv2','torch','ultralytics','numpy'])")
            subprocess.run([sys.executable, '-c', code, str(ROOT / 'scripts/replay_detections.py')],
                           check=True, capture_output=True, text=True)


if __name__ == '__main__':
    unittest.main()
