"""Build a read-only, host-stamp session index from hash-verified Pi captures."""
import argparse
from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / 'docs/PI_CAPTURE_EVIDENCE.md'
VERSION = 1
SENSORS = ('camera', 'rplidar', 'tfmini', 'mpu6050')
UNAVAILABLE = dict.fromkeys(('gps', 'absolute_speed_mps', 'camera_to_person_distance_m',
                             'road_geometry_3d', 'overall_safety_score'))


class InputError(ValueError):
    """An input cannot support a trustworthy index."""


def require(condition, message):
    if not condition:
        raise InputError(message)


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def pairs(items):
    obj = {}
    for key, value in items:
        require(key not in obj, 'duplicate JSON key: ' + key)
        obj[key] = value
    return obj


def reject_constant(value):
    raise InputError('non-finite JSON number: ' + value)


def parse_json(text, location):
    try:
        return json.loads(text, parse_float=Decimal, parse_constant=reject_constant,
                          object_pairs_hook=pairs)
    except (ValueError, TypeError) as exc:
        raise InputError(f'{location}: {exc}') from exc


def numeric(value):
    return (type(value) is int or isinstance(value, Decimal)) and Decimal(value).is_finite()


def utc(value):
    require(isinstance(value, str), 'ts_utc must be a string')
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as exc:
        raise InputError('invalid UTC timestamp: ' + value) from exc
    require(parsed.utcoffset() == timedelta(0), 'timestamp must be timezone-aware UTC: ' + value)
    return parsed


def encode(value, indent=None):
    def convert(number):
        if isinstance(number, Decimal):
            result = float(number)
            require(math.isfinite(result), 'number cannot be represented in output JSON')
            return result
        raise TypeError(type(number).__name__)
    return json.dumps(value, ensure_ascii=True, allow_nan=False, default=convert, sort_keys=True, indent=indent)


@dataclass(frozen=True)
class Sample:
    file: str
    line: int
    ts_utc: str
    elapsed_s: Decimal
    extra: dict

    def reference(self, camera_time):
        return {'file': self.file, 'line': self.line, 'ts_utc': self.ts_utc,
                'elapsed_s': self.elapsed_s, 'age_ms': (camera_time - self.elapsed_s) * 1000}


def validate_payload(role, obj, ordinal):
    expected = {
        'camera': {'ts_utc', 'elapsed_s', 'frame_index', 'width_px', 'height_px', 'detections'},
        'rplidar': {'ts_utc', 'elapsed_s', 'point_count', 'point_fields', 'points', 'closest_m_360'},
        'tfmini': {'ts_utc', 'elapsed_s', 'distance_cm_raw', 'strength', 'valid', 'distance_m'},
        'mpu6050': {'ts_utc', 'elapsed_s', 'accel_g', 'gyro_dps', 'chip_temperature_c'},
    }
    require(set(obj) == expected[role], f'{role}: missing or unsupported fields')
    require(numeric(obj['elapsed_s']) and obj['elapsed_s'] >= 0, 'elapsed_s must be finite, numeric and nonnegative')
    utc(obj['ts_utc'])
    if role == 'camera':
        require(type(obj['frame_index']) is int and obj['frame_index'] == ordinal,
                f'camera frame_index must be contiguous from 1; expected {ordinal}')
        require(all(type(obj[k]) is int and obj[k] > 0 for k in ('width_px', 'height_px')),
                'camera dimensions must be positive integers')
        require(isinstance(obj['detections'], list), 'detections must be an array')
        for det in obj['detections']:
            require(isinstance(det, dict) and set(det) == {'class', 'confidence', 'box_xyxy_px'}, 'invalid detection fields')
            require(isinstance(det['class'], str) and bool(det['class']), 'invalid detection class')
            require(numeric(det['confidence']) and 0 <= det['confidence'] <= 1, 'invalid confidence')
            box = det['box_xyxy_px']
            require(isinstance(box, list) and len(box) == 4 and all(numeric(x) for x in box), 'invalid pixel box')
            require(0 <= box[0] <= box[2] < obj['width_px'] and 0 <= box[1] <= box[3] < obj['height_px'], 'box outside image')
        return {k: obj[k] for k in ('frame_index', 'width_px', 'height_px')}
    if role == 'rplidar':
        require(obj['point_fields'] == ['quality', 'angle_deg', 'distance_mm'], 'unsupported RPLIDAR point fields')
        points = obj['points']
        require(isinstance(points, list) and type(obj['point_count']) is int
                and obj['point_count'] == len(points) and bool(points), 'invalid RPLIDAR point_count')
        for p in points:
            require(isinstance(p, list) and len(p) == 3 and type(p[0]) is int and p[0] >= 0
                    and numeric(p[1]) and 0 <= p[1] <= 360 and numeric(p[2]) and p[2] > 0, 'invalid RPLIDAR point')
        require(numeric(obj['closest_m_360']) and obj['closest_m_360'] > 0, 'invalid closest_m_360')
        return {}
    if role == 'tfmini':
        require(all(type(obj[k]) is int and 0 <= obj[k] <= 65535 for k in ('distance_cm_raw', 'strength')), 'invalid TFmini raw values')
        valid = 10 <= obj['distance_cm_raw'] <= 1200 and obj['strength'] >= 100
        require(type(obj['valid']) is bool and obj['valid'] == valid, 'TFmini validity disagrees with recorded rule')
        require((not valid and obj['distance_m'] is None) or
                (valid and numeric(obj['distance_m']) and obj['distance_m'] == Decimal(obj['distance_cm_raw']) / 100),
                'TFmini distance must match centimetres when valid and be null when invalid')
        return {'valid': obj['valid'], 'distance_m': obj['distance_m']}
    for key in ('accel_g', 'gyro_dps'):
        require(isinstance(obj[key], list) and len(obj[key]) == 3 and all(numeric(x) for x in obj[key]), 'invalid MPU vector: ' + key)
    require(numeric(obj['chip_temperature_c']), 'invalid MPU temperature')
    return {}


def read_samples(path, role):
    result = []
    last_utc = None
    with path.open(encoding='utf-8') as stream:
        for line, text in enumerate(stream, 1):
            try:
                require(bool(text.strip()), 'blank JSONL line')
                obj = parse_json(text, f'{path.name}:{line}')
                require(isinstance(obj, dict), 'record must be a JSON object')
                extra = validate_payload(role, obj, len(result) + 1)
                elapsed = Decimal(obj['elapsed_s'])
                stamp = utc(obj['ts_utc'])
                if result:
                    require(elapsed > result[-1].elapsed_s if role == 'camera' else elapsed >= result[-1].elapsed_s,
                            'elapsed timestamps out of order (camera times must strictly increase)')
                    require(stamp >= last_utc, 'UTC timestamps out of order')
                result.append(Sample(path.name, line, obj['ts_utc'], elapsed, extra))
                last_utc = stamp
            except (InputError, TypeError, KeyError) as exc:
                raise InputError(f'{path.name}:{line}: {exc}') from exc
    require(bool(result), path.name + ': empty sensor log')
    return result


def verified_inputs(run_dir, evidence_path):
    run_id = run_dir.name
    require(bool(re.fullmatch(r'\d{8}_\d{6}_\d{6}', run_id)), 'run directory name must be YYYYMMDD_HHMMSS_microseconds')
    rows = re.findall(r'^\| `([^`]+)` \| (\d+) \| `([0-9a-f]{64})` \|$', evidence_path.read_text(encoding='utf-8'), re.M)
    trusted = {}
    for name, size, sha in rows:
        if name.startswith(run_id + '_'):
            require(name not in trusted, 'duplicate evidence hash entry: ' + name)
            trusted[name] = {'bytes': int(size), 'sha256': sha}
    names = {role: f'{run_id}_{role}.jsonl' for role in SENSORS}
    names.update(manifest=f'{run_id}_run_info.json', video=f'{run_id}_annotated.avi')
    require(set(trusted) == set(names.values()), 'evidence must contain exactly the six original run filenames and hashes')
    for name, info in trusted.items():
        path = run_dir / name
        require(path.name == name and '/' not in name and '\\' not in name and not path.is_symlink(), 'unsafe input filename: ' + name)
        require(path.is_file() and path.stat().st_size == info['bytes'], 'missing file or byte-length mismatch: ' + name)
        require(digest(path) == info['sha256'], 'SHA-256 mismatch against PI_CAPTURE_EVIDENCE.md: ' + name)
    manifest = parse_json((run_dir / names['manifest']).read_text(encoding='utf-8'), names['manifest'])
    require(isinstance(manifest, dict) and isinstance(manifest.get('files'), dict), 'invalid manifest/files object')
    require(manifest['files'] == {k: names[k] for k in SENSORS}, 'manifest sensor filenames disagree with verified inventory')
    require(manifest.get('video') == names['video'], 'manifest video filename disagrees with verified inventory')
    require(utc(manifest.get('ended_utc')) > utc(manifest.get('started_utc')), 'manifest is not a completed positive-duration run')
    require(isinstance(manifest.get('settings'), dict) and manifest['settings'].get('save_video') is True,
            'manifest must declare recorded annotated video')
    statuses = manifest.get('final_status')
    require(isinstance(statuses, dict) and set(statuses) == set(SENSORS), 'manifest final_status must cover all sensors')
    for role in SENSORS:
        require(isinstance(statuses[role], dict) and statuses[role].get('status') == 'ok'
                and statuses[role].get('error') is None, 'manifest sensor did not finalize ok: ' + role)
        utc(statuses[role].get('last_utc'))
    return names, trusted, manifest


def distribution(values):
    fields = ('min', 'median', 'p95', 'p99', 'max', 'mean')
    if not values:
        return dict(count=0, **dict.fromkeys(fields))
    values = sorted(values)
    def quantile(part):
        pos = Decimal(len(values) - 1) * part
        lo = int(pos)
        hi = min(lo + 1, len(values) - 1)
        return values[lo] + (values[hi] - values[lo]) * (pos - lo)
    return dict(count=len(values), min=values[0], median=quantile(Decimal('.5')),
                p95=quantile(Decimal('.95')), p99=quantile(Decimal('.99')),
                max=values[-1], mean=sum(values) / len(values))


def usage(samples, used, first_time, last_time):
    unused = [s for s in samples if s.line not in used]
    startup = sum(s.elapsed_s <= first_time for s in unused)
    end = sum(s.elapsed_s > last_time for s in unused)
    return {'source_records': len(samples), 'referenced_unique_records': len(used),
            'unreferenced_records': len(unused), 'unmatched_startup_records': startup,
            'unmatched_end_records': end, 'unreferenced_between_camera_frames': len(unused) - startup - end}


def associate(streams, video_file):
    camera = streams['camera']
    times = {role: [s.elapsed_s for s in streams[role]] for role in SENSORS}
    used = {role: set() for role in SENSORS[1:]}
    ages = {role: [] for role in SENSORS[1:]}
    matched = {'rplidar': 0, 'tfmini': 0}
    invalid_matches = 0
    imu_cursor = 0
    batches, frames = [], []
    for ordinal, cam in enumerate(camera):
        frame = {'schema_version': VERSION, **cam.extra, 'ts_utc': cam.ts_utc, 'elapsed_s': cam.elapsed_s,
                 'annotated_video': True, 'camera_source': {'file': cam.file, 'line': cam.line},
                 'video_source': {'file': video_file, 'frame_offset_zero_based': ordinal},
                 'unavailable': UNAVAILABLE.copy()}
        for role in ('rplidar', 'tfmini'):
            index = bisect_right(times[role], cam.elapsed_s) - 1
            ref = None
            if index >= 0:
                sample = streams[role][index]
                ref = sample.reference(cam.elapsed_s)
                ref.update(sample.extra)
                used[role].add(sample.line)
                ages[role].append(ref['age_ms'])
                matched[role] += 1
                invalid_matches += int(role == 'tfmini' and not sample.extra['valid'])
            frame[role] = ref
        end = bisect_right(times['mpu6050'], cam.elapsed_s)
        batch = streams['mpu6050'][imu_cursor:end]
        lower = camera[ordinal - 1].elapsed_s if ordinal else Decimal(0)
        imu = {'file': streams['mpu6050'][0].file, 'line_start': batch[0].line if batch else None,
               'line_end': batch[-1].line if batch else None, 'sample_count': len(batch),
               'window_start_elapsed_s': lower, 'window_start_inclusive': ordinal == 0,
               'window_end_elapsed_s': cam.elapsed_s, 'window_end_inclusive': True,
               'first_sample': batch[0].reference(cam.elapsed_s) if batch else None,
               'last_sample': batch[-1].reference(cam.elapsed_s) if batch else None}
        for sample in batch:
            require(sample.line not in used['mpu6050'], 'internal error: reused MPU sample')
            used['mpu6050'].add(sample.line)
            ages['mpu6050'].append((cam.elapsed_s - sample.elapsed_s) * 1000)
        imu_cursor = end
        batches.append(len(batch))
        frame['mpu6050'] = imu
        frames.append(frame)
    associations = {}
    for role in SENSORS[1:]:
        item = usage(streams[role], used[role], camera[0].elapsed_s, camera[-1].elapsed_s)
        item['age_ms'] = distribution(ages[role])
        if role != 'mpu6050':
            item.update(matched_frames=matched[role], unmatched_frames=len(camera) - matched[role])
        else:
            item.update(assigned_samples=len(used[role]), empty_frame_windows=sum(n == 0 for n in batches),
                        samples_per_frame=distribution([Decimal(n) for n in batches]))
            first = frames[0]['mpu6050']
            item['first_frame_window'] = {
                'sample_count': first['sample_count'],
                'window_start_elapsed_s': first['window_start_elapsed_s'],
                'window_end_elapsed_s': first['window_end_elapsed_s'],
                'oldest_sample_age_ms': first['first_sample']['age_ms'] if first['first_sample'] else None,
                'newest_sample_age_ms': first['last_sample']['age_ms'] if first['last_sample'] else None,
                'interpretation': 'Retained startup history; samples keep their original times and are not fresh measurements at the camera time.',
            }
        associations[role] = item
    associations['tfmini'].update(source_invalid_records=sum(not s.extra['valid'] for s in streams['tfmini']),
                                  frames_referencing_invalid_record=invalid_matches)
    return frames, associations


def build(run_dir, out_dir, evidence_path=EVIDENCE):
    run_dir, out_dir, evidence_path = run_dir.resolve(), out_dir.resolve(), evidence_path.resolve()
    require(run_dir.is_relative_to(ROOT), 'run-dir must be inside this repository')
    require(out_dir.is_relative_to(ROOT / 'outputs') and out_dir != ROOT / 'outputs', 'out-dir must be a subdirectory of repository outputs/')
    require(out_dir != run_dir and not out_dir.is_relative_to(run_dir), 'out-dir cannot overlap the original run')
    for name in ('session_summary.json', 'session_index.jsonl'):
        require(not (out_dir / name).is_symlink(), 'output file cannot be a symlink')
    evidence_hash = digest(evidence_path)
    names, inventory, manifest = verified_inputs(run_dir, evidence_path)
    streams = {role: read_samples(run_dir / names[role], role) for role in SENSORS}
    for role, samples in streams.items():
        require(samples[-1].ts_utc == manifest['final_status'][role]['last_utc'], 'last timestamp disagrees with manifest: ' + role)
    frames, associations = associate(streams, names['video'])
    # Recheck original bytes after parsing/association; never accept a live-changing capture.
    for name, info in inventory.items():
        require(digest(run_dir / name) == info['sha256'], 'input changed during indexing: ' + name)
    require(digest(evidence_path) == evidence_hash, 'evidence changed during indexing')
    summary = {
        'schema': 'bike_adas.session_summary', 'schema_version': VERSION, 'bridge_version': '1.0.0',
        'run_id': run_dir.name, 'frame_records': len(frames),
        'evidence': {'file': evidence_path.relative_to(ROOT).as_posix(), 'sha256': evidence_hash},
        'input_files': inventory, 'input_hashes_verified_before_and_after': True,
        'manifest': {'file': names['manifest'], 'started_utc': manifest['started_utc'], 'ended_utc': manifest['ended_utc']},
        'video': {'file': names['video'], 'annotated': True, 'validation_here': 'original SHA-256; decode evidence belongs to Phase 2A'},
        'streams': {role: {'file': names[role], 'records': len(samples), 'first_ts_utc': samples[0].ts_utc,
                           'last_ts_utc': samples[-1].ts_utc, 'first_elapsed_s': samples[0].elapsed_s,
                           'last_elapsed_s': samples[-1].elapsed_s} for role, samples in streams.items()},
        'association_policy': {'clock': 'logged_elapsed_s', 'range': 'latest time <= camera; equal-time ties use last source line',
                               'maximum_age_filter_ms': None, 'imu_first_frame': 'all samples in [0, first_camera_time]',
                               'imu_later_frames': '(previous_camera_time, current_camera_time]; each sample at most once',
                               'timestamp_interpretation': 'host stamps; exposure-level synchronization unproven',
                               'unmatched_startup_definition': 'unreferenced source records at or before first camera time',
                               'unmatched_end_definition': 'unreferenced source records after last camera time'},
        'associations': associations, 'unavailable': UNAVAILABLE.copy(),
        'limitations': ['No calibration, fusion, GPS, speed, person-distance, 3D-road or safety inference.',
                        'TFmini distance is original independent single-beam range, never person distance.',
                        'Unreferenced intermediate records are not evidence of hardware drops.'],
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    pending = []
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n', dir=out_dir, delete=False) as temp:
            pending.append(Path(temp.name))
            for frame in frames:
                temp.write(encode(frame) + '\n')
        summary['session_index'] = {'file': 'session_index.jsonl', 'records': len(frames), 'sha256': digest(pending[0])}
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n', dir=out_dir, delete=False) as temp:
            pending.append(Path(temp.name))
            temp.write(encode(summary, indent=2) + '\n')
        os.replace(pending[0], out_dir / 'session_index.jsonl')
        os.replace(pending[1], out_dir / 'session_summary.json')
    finally:
        for path in pending:
            path.unlink(missing_ok=True)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir', required=True, type=Path)
    parser.add_argument('--out-dir', required=True, type=Path)
    args = parser.parse_args()
    try:
        summary = build(args.run_dir, args.out_dir)
    except (InputError, OSError, UnicodeError) as exc:
        parser.exit(2, f'error: {exc}\n')
    print(encode({'frame_records': summary['frame_records'], 'associations': summary['associations'],
                  'summary_file': str(args.out_dir / 'session_summary.json')}))


if __name__ == '__main__':
    main()
