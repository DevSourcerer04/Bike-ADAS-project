"""Exercise annotation safety and source-preserving staging with real tiny PNGs."""
import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from check_vlog_workflow import make_fixture, snapshot
import vlog_dataset


class VlogDatasetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='bike-adas-test-')
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.source = make_fixture(self.work / 'source')

    def edit_review(self, split, frame_id, status):
        path = self.source / f'frame_review_{split}.csv'
        with path.open(encoding='utf-8', newline='') as stream:
            rows = list(csv.DictReader(stream))
        for row in rows:
            if row['frame_id'] == frame_id:
                row['frame_review'] = status
        with path.open('w', encoding='utf-8', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)

    def audit_errors(self):
        return '\n'.join(vlog_dataset.audit(self.source)['errors']).lower()

    def test_staging_preserves_sources_and_groups(self):
        before = snapshot(self.source)
        out = self.work / 'staged'
        vlog_dataset.stage(self.source, out, ['ride_07'])
        data = json.loads((out / 'dataset_manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(11, len(data['entries']))
        self.assertTrue(data['test_available'])
        self.assertNotIn('ride_01_f0002', [e['frame_id'] for e in data['entries']])
        self.assertNotIn('ride_01_f0003', [e['frame_id'] for e in data['entries']])
        by_ride = {}
        for entry in data['entries']:
            by_ride.setdefault(entry['ride_id'], set()).add(entry['split'])
        self.assertTrue(all(len(splits) == 1 for splits in by_ride.values()))
        self.assertEqual({'val'}, by_ride['ride_07'])
        self.assertEqual(before, snapshot(self.source))

    def test_extra_csv_fields_are_rejected(self):
        path = self.source / 'frame_review_train.csv'
        path.write_text(path.read_text(encoding='utf-8').replace(
            ',labeled,fixture', ',,labeled,fixture', 1), encoding='utf-8')
        self.assertTrue(vlog_dataset.audit(self.source)['errors'])

    def test_background_with_boxes_is_rejected(self):
        self.edit_review('train', 'ride_01_f0000', 'background')
        self.assertIn('background', self.audit_errors())

    def test_missing_label_on_labeled_frame_is_rejected(self):
        (self.source / 'labels/train/ride_01/ride_01_f0000.txt').unlink()
        self.assertTrue(vlog_dataset.audit(self.source)['errors'])

    def test_missing_image_is_rejected(self):
        (self.source / 'frames/train/ride_01/ride_01_f0000.png').unlink()
        self.assertTrue(vlog_dataset.audit(self.source)['errors'])

    def test_invalid_class_and_coordinates_are_rejected(self):
        path = self.source / 'labels/train/ride_01/ride_01_f0000.txt'
        for bad in ('6 0.5 0.5 0.2 0.2', '0 nan 0.5 0.2 0.2',
                    '0 0.99 0.5 0.2 0.2', '0 0.5 0.5 0 0.2'):
            with self.subTest(label=bad):
                path.write_text(bad + '\n', encoding='utf-8')
                self.assertTrue(vlog_dataset.audit(self.source)['errors'])

    def test_class_metadata_conflict_is_rejected(self):
        (self.source / 'data.yaml').write_text(
            'names:\n  0: car\n  1: person\n', encoding='utf-8')
        self.assertTrue(vlog_dataset.audit(self.source)['errors'])

    def test_test_rides_cannot_be_development_validation(self):
        with self.assertRaises(ValueError):
            vlog_dataset.stage(self.source, self.work / 'bad', ['ride_08'])
        self.assertFalse((self.work / 'bad').exists())

    def test_partial_test_does_not_prevent_training_stage(self):
        self.edit_review('test', 'ride_08_f0000', '')
        out = self.work / 'staged'
        vlog_dataset.stage(self.source, out, ['ride_07'])
        data = json.loads((out / 'dataset_manifest.json').read_text(encoding='utf-8'))
        self.assertFalse(data['test_available'])
        self.assertTrue(data['test_blockers'])

    def test_one_reviewed_training_ride_cannot_be_split_by_frames(self):
        for i in range(2, 8):
            self.edit_review('train', f'ride_{i:02}_f0000', '')
        with self.assertRaises(ValueError):
            vlog_dataset.stage(self.source, self.work / 'bad', ['ride_07'])
        self.assertFalse((self.work / 'bad').exists())


if __name__ == '__main__':
    unittest.main()
