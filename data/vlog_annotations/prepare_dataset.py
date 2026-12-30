"""Build the Bike ADAS annotation kit from the extracted vlog_pilot folder."""
import argparse
import bisect
import csv
import hashlib
import json
import math
import shutil
import subprocess
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


FRAME_LABELS = ('person', 'bicycle', 'car', 'motorcycle', 'bus', 'truck')
FFMPEG = ('ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-xerror')
FFPROBE = ('ffprobe', '-v', 'error', '-of', 'json')


def execute(cmd, **kwargs):
    return subprocess.run(cmd, check=True, **kwargs)


def probe(path, *args):
    result = execute((*FFPROBE, *args, str(path)), capture_output=True)
    return json.loads(result.stdout)


def write_csv(path, rows, fields=None):
    with path.open('w', newline='', encoding='utf-8') as target:
        w = csv.DictWriter(target, fieldnames=fields or list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def hms(seconds):
    return f'{seconds:.3f}'


def prepare_one(task):
    root, out, item = task
    rid = item['ride_id']
    group = item['suggested_split']
    source = (root / item['file']).resolve()
    if not source.is_relative_to(root) or not source.is_file():
        raise ValueError(f'{rid}: invalid source path')
    if hashlib.sha256(source.read_bytes()).hexdigest() != item['sha256']:
        raise ValueError(f'{rid}: video differs from source manifest')
    duration = float(item['duration_s'])
    source_offset = float(item['source_start_s'])
    pts = [
        float(f['best_effort_timestamp_time'])
        for f in probe(source, '-select_streams', 'v:0', '-show_frames',
                       '-show_entries', 'frame=best_effort_timestamp_time')['frames']
    ]
    if not pts or pts != sorted(set(pts)):
        raise ValueError(f'{rid}: expected a monotonic video timeline')
    pts = [t - pts[0] for t in pts]
    ordinals = [bisect.bisect_left(pts, t - 1e-6)
                for t in range(math.ceil(min(duration, float(item['source_end_s_exclusive']) - source_offset)))]
    ordinals = [i for i in ordinals if i < len(pts)]
    select = "select='" + '+'.join(f'eq(n,{i})' for i in ordinals) + "'"
    frame_dir = out / 'frames' / group / rid
    frame_dir.mkdir(parents=True)
    execute((*FFMPEG, '-threads', '2', '-i', str(source), '-an', '-vf', select,
             '-fps_mode', 'passthrough', '-threads', '1', '-q:v', '5',
             '-start_number', '0', str(frame_dir / f'{rid}_f%04d.jpg')))
    files = sorted(frame_dir.glob('*.jpg'))
    if len(files) != len(ordinals) or len(files) < 1:
        raise ValueError(f'{rid}: unexpected JPEG count')
    frames = [
        dict(frame_id=file.stem, ride_id=rid, split=group,
             image_path=file.relative_to(out).as_posix(), pilot_video=item['file'],
             frame_index_0based=index, clip_time_s=hms(pts[index]),
             approx_youtube_time_s=hms(source_offset + pts[index]),
             width_px=item['width_px'], height_px=item['height_px'])
        for file, index in zip(files, ordinals)
    ]

    risk_dir = out / 'risk_clips' / group / rid
    risk_dir.mkdir(parents=True)
    execute((*FFMPEG, '-threads', '2', '-i', str(source), '-map', '0:v:0', '-an',
             '-vf', 'setpts=PTS-STARTPTS,fps=15,scale=-2:360', '-c:v', 'libx264', '-preset', 'veryfast',
             '-threads', '2', '-pix_fmt', 'yuv420p', '-crf', '25',
             '-maxrate', '360k', '-bufsize', '500k', '-bf', '0',
             '-force_key_frames', 'expr:gte(t,n_forced*3)', '-f', 'segment',
             '-segment_time', '3', '-reset_timestamps', '1', '-segment_list', 'segments.csv',
             '-segment_list_type', 'csv', f'{rid}_w%03d.mp4'), cwd=risk_dir)
    windows = []
    with (risk_dir / 'segments.csv').open(newline='') as handle:
        for filename, start, end in csv.reader(handle):
            a, b = float(start), min(float(end), duration)
            path = risk_dir / filename
            if b - a < 2:
                path.unlink()
                continue
            windows.append(dict(window_id=path.stem, ride_id=rid, split=group,
                                video_path=path.relative_to(out).as_posix(),
                                pilot_video=item['file'], clip_start_s=hms(a), clip_end_s=hms(b),
                                approx_youtube_start_s=hms(source_offset + a),
                                approx_youtube_end_s=hms(source_offset + b),
                                risk_label='', visible_cue='', reviewer=''))
    (risk_dir / 'segments.csv').unlink()
    if not windows:
        raise ValueError(f'{rid}: no complete risk windows')
    return frames, windows


def build(source, out, jobs):
    manifest = json.loads((source / 'manifest.json').read_text(encoding='utf-8'))
    records = manifest['records']
    if (len({r['ride_id'] for r in records}) != len(records)
            or len({r['source_id'] for r in records}) != len(records)
            or any(r['suggested_split'] not in ('train','test')
                   or not r['ride_id'].startswith('ride_') or not r['ride_id'][5:].isdigit()
                   for r in records)):
        raise ValueError('Duplicate source or invalid ride/split in the source manifest')
    creators = {s: {r['creator'] for r in records if r['suggested_split'] == s}
                for s in ('train', 'test')}
    if not creators['train'] or not creators['test'] or creators['train'] & creators['test']:
        raise ValueError('Both splits are required and creators must not overlap')
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        groups = list(pool.map(prepare_one, ((source, out, r) for r in records)))
    frames = [f for batch, _ in groups for f in batch]
    windows = [w for _, batch in groups for w in batch]
    write_csv(out / 'frame_index.csv', frames)
    for split in ('train', 'test'):
        box_rows = [dict(frame_id=f['frame_id'], image_path=f['image_path'],
                         frame_review='', reviewer='') for f in frames if f['split'] == split]
        write_csv(out / f'frame_review_{split}.csv', box_rows)
        write_csv(out / f'risk_labels_{split}.csv', [w for w in windows if w['split'] == split])
    write_csv(out / 'split_manifest.csv', [
        dict(ride_id=r['ride_id'], split=r['suggested_split'], creator=r['creator'],
             source_id=r['source_id'], source_url=r['youtube_url']) for r in records])
    (out / 'classes.txt').write_text('\n'.join(FRAME_LABELS)+'\n', encoding='utf-8')
    for original, new in [('manifest.json','source_manifest.json'), ('ATTRIBUTION.md','ATTRIBUTION.md')]:
        shutil.copyfile(source / original, out / new)
    counts = {kind: dict(Counter(r['split'] for r in rows)) for kind, rows in (
        ('rides', [{'split': r['suggested_split']} for r in records]),
        ('frames', frames), ('risk_windows', windows))}
    (out / 'annotation_summary.json').write_text(json.dumps(
        {'label_status': 'pending', 'split_status': 'provisional', **counts},
        indent=2)+'\n', encoding='utf-8')
    return counts


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('source', type=Path, help='Extracted vlog_pilot folder')
    cli.add_argument('output', type=Path, help='New folder to create; must not already exist')
    cli.add_argument('--jobs', type=int, choices=range(1, 9), default=4)
    a = cli.parse_args()
    output = a.output.resolve()
    if output.exists():
        cli.error(f'output already exists: {output}')
    for tool in ('ffmpeg', 'ffprobe'):
        if not shutil.which(tool):
            cli.error(f'{tool} must be on PATH')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='adas-prep-', dir=output.parent) as staging:
        kit = Path(staging) / 'kit'
        kit.mkdir()
        print(json.dumps(build(a.source.resolve(), kit, a.jobs), indent=2))
        kit.rename(output)


if __name__ == '__main__':
    main()
