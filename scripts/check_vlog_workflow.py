"""Reproducible synthetic dataset demo; stdlib only, no models or source edits."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
NAMES = ('person', 'bicycle', 'car', 'motorcycle', 'bus', 'truck')


def write_csv(path, fields, rows):
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def png_bytes():
    """A real 16x16 RGB PNG, generated without an image dependency."""
    def chunk(kind, data):
        return (struct.pack('>I', len(data)) + kind + data
                + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff))
    pixels = (b'\x00' + bytes((40, 100, 140)) * 16) * 16
    return (b'\x89PNG\r\n\x1a\n'
            + chunk(b'IHDR', struct.pack('>IIBBBBB', 16, 16, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(pixels)) + chunk(b'IEND', b''))


def make_fixture(source):
    """Ten synthetic source rides, fixed 7/3 split, one pending and one excluded."""
    source.mkdir(parents=True)
    (source / 'classes.txt').write_text('\n'.join(NAMES) + '\n', encoding='utf-8')
    (source / 'data.yaml').write_text(
        'names:\n' + ''.join(f'  {i}: {name}\n' for i, name in enumerate(NAMES)),
        encoding='utf-8')
    rides, frames = [], []
    reviews = {'train': [], 'test': []}
    for i in range(1, 11):
        ride = f'ride_{i:02}'
        split = 'train' if i <= 7 else 'test'
        rides.append(dict(ride_id=ride, split=split, creator=f'Creator {i}',
                          source_id=f'synthetic_source_{i}', source_url='synthetic'))
        statuses = ['labeled', 'background', '', 'exclude'] if i == 1 else ['labeled']
        for j, status in enumerate(statuses):
            frame_id = f'{ride}_f{j:04}'
            image_path = f'frames/{split}/{ride}/{frame_id}.png'
            image = source / image_path
            image.parent.mkdir(parents=True, exist_ok=True)
            image.write_bytes(png_bytes())
            frames.append(dict(frame_id=frame_id, ride_id=ride, split=split,
                               image_path=image_path))
            reviews[split].append(dict(frame_id=frame_id, image_path=image_path,
                                       frame_review=status, reviewer='fixture' if status else ''))
            if status == 'labeled':
                label = source / 'labels' / split / ride / f'{frame_id}.txt'
                label.parent.mkdir(parents=True, exist_ok=True)
                label.write_text(f'{(i - 1) % 6} 0.5 0.5 0.25 0.25\n', encoding='utf-8')
    write_csv(source / 'split_manifest.csv',
              ['ride_id', 'split', 'creator', 'source_id', 'source_url'], rides)
    write_csv(source / 'frame_index.csv',
              ['frame_id', 'ride_id', 'split', 'image_path'], frames)
    for split, rows in reviews.items():
        write_csv(source / f'frame_review_{split}.csv',
                  ['frame_id', 'image_path', 'frame_review', 'reviewer'], rows)
    (source / 'source_manifest.json').write_text(json.dumps({'records': [
        {**r, 'suggested_split': r['split']} for r in rides]}, indent=2), encoding='utf-8')
    return source


def snapshot(source):
    return {p.relative_to(source).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(source.rglob('*')) if p.is_file()}


def run_cli(script, *arguments, expected=0):
    command = [sys.executable, str(ROOT / 'scripts' / script), *map(str, arguments)]
    result = subprocess.run(command, capture_output=True, text=True, cwd=ROOT)
    print('COMMAND:', subprocess.list2cmdline(command))
    print('EXIT:', result.returncode)
    if result.returncode != expected:
        print(result.stdout)
        print(result.stderr)
        raise AssertionError(f'expected exit {expected}, got {result.returncode}')
    return result


def check(work):
    source = make_fixture(work / 'source')
    before = snapshot(source)
    staged = work / 'staged'
    audit = work / 'audit.json'
    run_cli('vlog_dataset.py', 'audit', '--source', source, '--report', audit)
    run_cli('vlog_dataset.py', 'build', '--source', source, '--output', staged,
            '--val-rides', 'ride_07')
    manifest = json.loads((staged / 'dataset_manifest.json').read_text(encoding='utf-8'))
    entries = manifest['entries']
    assert len(entries) == 11, f'expected 11 reviewed staged frames, got {len(entries)}'
    assert not any(e['frame_id'] in ('ride_01_f0002', 'ride_01_f0003') for e in entries)
    assert {e['status'] for e in entries} == {'labeled', 'background'}
    ride_splits = {}
    for entry in entries:
        ride_splits.setdefault(entry['ride_id'], set()).add(entry['split'])
    assert all(len(splits) == 1 for splits in ride_splits.values())
    assert ride_splits['ride_07'] == {'val'}
    assert all(ride_splits[f'ride_{i:02}'] == {'test'} for i in (8, 9, 10))
    background = next(e for e in entries if e['status'] == 'background')
    assert (staged / background['label']).read_text(encoding='utf-8') == ''
    assert snapshot(source) == before, 'staging modified source data'
    print('PASS: 11 reviewed frames staged; pending and exclude omitted; ride grouping preserved; source hashes unchanged.')
    print('Staged split counts:', json.dumps({key: value['images'] for key, value in manifest['splits'].items()}))
    run_cli('detector_workflow.py', 'train', '--dataset', staged,
            '--model', ROOT / 'weights/yolov8x.pt', '--output', work / 'train', '--dry-run')
    run_cli('detector_workflow.py', 'test', '--dataset', staged,
            '--checkpoint', ROOT / 'weights/later_best.pt',
            '--output', work / 'test', '--dry-run')
    print('PASS: train/test dry-run planning; no training or inference executed.')
    malformed = make_fixture(work / 'malformed')
    with (malformed / 'frame_review_train.csv').open('a', encoding='utf-8') as stream:
        stream.write('unexpected,frames/train/unexpected.png,,labeled,extra\n')
    bad = work / 'malformed_audit.json'
    run_cli('vlog_dataset.py', 'audit', '--source', malformed, '--report', bad, expected=2)
    report = json.loads(bad.read_text(encoding='utf-8'))
    assert report['errors'], 'malformed CSV did not produce an error'
    print('PASS: malformed five-column review row rejected. First error:', report['errors'][0])
    print('PASS: synthetic workflow complete. No weights, datasets or packages downloaded.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path,
                        help='Keep synthetic artifacts in this NEW directory; default uses an automatically cleaned temporary directory.')
    args = parser.parse_args()
    if args.output:
        work = args.output.resolve()
        if work.exists():
            parser.error(f'output already exists: {work}')
        work.mkdir(parents=True)
        check(work)
        print('Synthetic artifacts:', work)
    else:
        with tempfile.TemporaryDirectory(prefix='bike-adas-workflow-') as temporary:
            check(Path(temporary))


if __name__ == '__main__':
    main()
