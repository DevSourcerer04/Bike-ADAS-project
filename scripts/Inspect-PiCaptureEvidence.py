"""Read-only Phase 2A inspection. Writes only an ignored JSON evidence report."""
from collections import Counter
from datetime import datetime
import hashlib
import importlib.util
import io
import json
import math
from pathlib import Path
import statistics
import struct
import subprocess

ROOT = Path(__file__).resolve().parents[1]
TRANSFER = ROOT / 'outputs/pi_capture_transfer'


def sha256(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def stats(values):
    if not values:
        return None
    ordered = sorted(values)
    def percentile(p):
        pos = (len(ordered) - 1) * p
        lo = int(pos)
        hi = min(lo + 1, len(ordered) - 1)
        return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)
    return {'count': len(values), 'min': min(values), 'max': max(values),
            'mean': statistics.fmean(values), 'median': statistics.median(values),
            'p95': percentile(.95), 'p99': percentile(.99)}


def time_info(values):
    gaps = [b - a for a, b in zip(values, values[1:])]
    span = values[-1] - values[0] if values else 0
    return {'first': values[0] if values else None, 'last': values[-1] if values else None,
            'span_s': span, 'observed_hz': (len(values) - 1) / span if span > 0 else None,
            'negative_intervals': sum(x < 0 for x in gaps),
            'zero_intervals': sum(x == 0 for x in gaps), 'interval_s': stats(gaps),
            'intervals_gt_0_5s': sum(x > .5 for x in gaps),
            'intervals_gt_1s': sum(x > 1 for x in gaps)}


def scan_jsonl(path, role, manifest):
    rows, errors, physical, blank = [], [], 0, 0
    with path.open(encoding='utf-8') as stream:
        for physical, line in enumerate(stream, 1):
            if not line.strip():
                blank += 1
                continue
            try:
                obj = json.loads(line)
                if not isinstance(obj, dict):
                    raise ValueError('not an object')
                rows.append(obj)
            except (ValueError, TypeError) as exc:
                errors.append({'line': physical, 'error': str(exc)})
    keys = sorted(set().union(*(set(r) for r in rows)))
    elapsed = [r['elapsed_s'] for r in rows if isinstance(r.get('elapsed_s'), (int, float))]
    utc = [datetime.fromisoformat(r['ts_utc']).timestamp() for r in rows]
    start = datetime.fromisoformat(manifest['started_utc']).timestamp()
    end = datetime.fromisoformat(manifest['ended_utc']).timestamp()
    result = {'physical_lines': physical, 'blank_lines': blank, 'records': len(rows),
              'malformed': errors, 'fields': keys,
              'key_sets': dict(Counter(','.join(sorted(r)) for r in rows)),
              'missing': {k: sum(k not in r for r in rows) for k in keys},
              'nulls': {k: sum(k in r and r[k] is None for r in rows) for k in keys},
              'elapsed': time_info(elapsed), 'utc': time_info(utc),
              'first_utc': rows[0]['ts_utc'], 'last_utc': rows[-1]['ts_utc'],
              'startup_s_from_manifest': utc[0] - start, 'tail_s_to_manifest_end': end - utc[-1],
              'utc_minus_manifest_start_minus_elapsed_s': stats([u-start-e for u,e in zip(utc,elapsed)]),
              'last_matches_manifest_status': rows[-1]['ts_utc'] == manifest['final_status'][role]['last_utc']}
    if role == 'camera':
        indices = [r['frame_index'] for r in rows]
        jumps = [{'previous': a, 'current': b} for a,b in zip(indices, indices[1:]) if b != a+1]
        detections = [d for r in rows for d in r['detections']]
        result.update(first_index=indices[0], last_index=indices[-1],
                      duplicate_indices=len(indices)-len(set(indices)), non_unit_index_steps=jumps,
                      dimensions=dict(Counter(f"{r['width_px']}x{r['height_px']}" for r in rows)),
                      empty_detection_frames=sum(not r['detections'] for r in rows),
                      detection_fields=sorted(set().union(*(set(d) for d in detections))),
                      detection_classes=dict(Counter(d['class'] for d in detections)),
                      confidence=stats([d['confidence'] for d in detections]),
                      detections_per_frame=stats([len(r['detections']) for r in rows]))
        result['bad_boxes'] = sum(not (0 <= d['box_xyxy_px'][0] <= d['box_xyxy_px'][2] < r['width_px']
                                                  and 0 <= d['box_xyxy_px'][1] <= d['box_xyxy_px'][3] < r['height_px'])
                                  for r in rows for d in r['detections'])
    elif role == 'tfmini':
        result.update(valid_counts=dict(Counter(str(r['valid']) for r in rows)),
                      raw_cm=stats([r['distance_cm_raw'] for r in rows]),
                      strength=stats([r['strength'] for r in rows]),
                      valid_distance_m=stats([r['distance_m'] for r in rows if r['distance_m'] is not None]),
                      low_strength=sum(r['strength'] < 100 for r in rows),
                      below_10cm=sum(r['distance_cm_raw'] < 10 for r in rows),
                      above_1200cm=sum(r['distance_cm_raw'] > 1200 for r in rows),
                      validity_rule_mismatches=sum(r['valid'] != (10 <= r['distance_cm_raw'] <= 1200 and r['strength'] >= 100) for r in rows),
                      range_value_mismatches=sum((r['valid'] and r['distance_m'] != round(r['distance_cm_raw']/100,3))
                                                or (not r['valid'] and r['distance_m'] is not None) for r in rows))
    elif role == 'rplidar':
        points = [p for r in rows for p in r['points']]
        result.update(point_fields=dict(Counter(','.join(r['point_fields']) for r in rows)),
                      points_per_scan=stats([len(r['points']) for r in rows]), total_points=len(points),
                      empty_scans=sum(not r['points'] for r in rows),
                      count_mismatches=sum(r['point_count'] != len(r['points']) for r in rows),
                      invalid_points=sum(len(p) != 3 or not all(isinstance(v,(int,float)) and math.isfinite(v) for v in p)
                                         or p[2] <= 0 or not 0 <= p[1] <= 360 for p in points),
                      quality_counts=dict(Counter(str(p[0]) for p in points)),
                      angle_deg=stats([p[1] for p in points]), distance_mm=stats([p[2] for p in points]),
                      closest_m=stats([r['closest_m_360'] for r in rows]),
                      closest_m_mismatches=sum(r['closest_m_360'] != round(min(p[2] for p in r['points'])/1000,3)
                                               for r in rows if r['points']))
    elif role == 'mpu6050':
        result.update(accel_g_axes=[stats([r['accel_g'][i] for r in rows]) for i in range(3)],
                      gyro_dps_axes=[stats([r['gyro_dps'][i] for r in rows]) for i in range(3)],
                      acceleration_magnitude_g=stats([math.sqrt(sum(v*v for v in r['accel_g'])) for r in rows]),
                      temperature_c=stats([r['chip_temperature_c'] for r in rows]),
                      malformed_vectors=sum(len(r['accel_g']) != 3 or len(r['gyro_dps']) != 3 for r in rows),
                      nonfinite_readings=sum(not all(math.isfinite(v) for v in r['accel_g']+r['gyro_dps']+[r['chip_temperature_c']]) for r in rows),
                      samples_near_accel_limit=sum(any(abs(v) >= 3.99 for v in r['accel_g']) for r in rows),
                      samples_near_gyro_limit=sum(any(abs(v) >= 499 for v in r['gyro_dps']) for r in rows))
    return result


def inspect_avi(path, camera_count):
    result = {'file_bytes': path.stat().st_size, 'errors': [], 'streams': [],
              'frame_chunks': 0, 'jpeg_decoded': 0, 'jpeg_decode_errors': [], 'decoded_dimensions': Counter()}
    decoder = None
    if importlib.util.find_spec('PIL'):
        from PIL import Image, __version__
        decoder = Image
        result['jpeg_decoder'] = 'Pillow ' + __version__
    else:
        result['pending'] = 'Pillow unavailable; no JPEG decoding performed'
    video_streams = set()
    with path.open('rb') as stream:
        def walk(begin, end, context=b''):
            pos = begin
            while pos + 8 <= end:
                stream.seek(pos)
                kind, size = struct.unpack('<4sI', stream.read(8))
                data, limit = pos + 8, pos + 8 + size
                if limit > end:
                    result['errors'].append({'offset': pos, 'kind': kind.decode('ascii','replace'), 'error': 'chunk exceeds parent'})
                    return
                if kind in (b'RIFF', b'LIST'):
                    if size < 4:
                        result['errors'].append({'offset': pos, 'error': 'short container'})
                        return
                    stream.seek(data)
                    subtype = stream.read(4)
                    walk(data + 4, limit, subtype)
                elif kind == b'avih':
                    stream.seek(data)
                    values = struct.unpack('<14I', stream.read(56))
                    result.update(microseconds_per_frame=values[0], declared_total_frames=values[4],
                                  declared_streams=values[6], width=values[8], height=values[9])
                elif kind == b'strh':
                    stream.seek(data)
                    raw = stream.read(min(size,56))
                    item = {'type': raw[:4].decode('ascii','replace'), 'handler': raw[4:8].decode('ascii','replace')}
                    item.update(zip(('scale','rate','start','length'), struct.unpack_from('<4I',raw,20)))
                    index = len(result['streams'])
                    if raw[:4] == b'vids':
                        video_streams.add(f'{index:02d}'.encode())
                    result['streams'].append(item)
                elif context in (b'movi', b'rec ') and kind[:2] in video_streams and kind[2:] in (b'dc', b'db'):
                    result['frame_chunks'] += 1
                    if decoder:
                        stream.seek(data)
                        payload = stream.read(size)
                        try:
                            with decoder.open(io.BytesIO(payload)) as image:
                                image.load()
                                result['decoded_dimensions'][f'{image.width}x{image.height}'] += 1
                            result['jpeg_decoded'] += 1
                        except Exception as exc:
                            result['jpeg_decode_errors'].append({'frame':result['frame_chunks'],'error':str(exc)})
                pos = limit + (size & 1)
            if pos != end:
                result['errors'].append({'offset': pos, 'error': 'unparsed container tail', 'bytes':end-pos})
        stream.seek(0)
        if stream.read(4) != b'RIFF':
            raise ValueError('Not RIFF AVI')
        stream.seek(8)
        if stream.read(4) != b'AVI ':
            raise ValueError('Not AVI form')
        walk(0, result['file_bytes'])
    result['decoded_dimensions'] = dict(result['decoded_dimensions'])
    result['camera_log_records'] = camera_count
    result['header_matches_camera'] = result.get('declared_total_frames') == camera_count
    result['chunks_match_camera'] = result['frame_chunks'] == camera_count
    result['all_frames_decoded_and_match_camera'] = bool(decoder) and result['jpeg_decoded'] == camera_count and not result['jpeg_decode_errors']
    return result


def main():
    before = json.loads((TRANSFER/'remote_before.json').read_text(encoding='utf-8-sig'))
    after = json.loads((TRANSFER/'remote_after.json').read_text(encoding='utf-8-sig'))
    local = {e['remote']:e for e in json.loads((TRANSFER/'local_hashes.json').read_text(encoding='utf-8-sig'))}
    post = {e['path']:e for e in after['sources']+after['run']['files']}
    inventory = []
    for entry in before['sources']+before['run']['files']:
        path = Path(local[entry['path']]['local']).resolve()
        path.relative_to(ROOT)
        actual = sha256(path)
        assert actual == entry['sha256'] == post[entry['path']]['sha256'] == local[entry['path']]['sha256'], str(path)
        assert path.stat().st_size == entry['bytes'] == post[entry['path']]['bytes']
        assert entry['mtime_ns'] == post[entry['path']]['mtime_ns']
        inventory.append({'pi_path':entry['path'], 'local':path.relative_to(ROOT).as_posix(),
                          'bytes':entry['bytes'], 'sha256':actual, 'pi_mode':entry['mode']})
    run = ROOT/'data/real_runs'/before['run']['run_id']
    manifest = json.loads((run/next(e['relative'] for e in before['run']['files'] if e['role']=='manifest')).read_text(encoding='utf-8'))
    report = {'run_id':before['run']['run_id'],'inventory':inventory,'manifest':manifest,'streams':{}}
    for role, filename in manifest['files'].items():
        report['streams'][role] = scan_jsonl(run/filename,role,manifest)
    report['video'] = inspect_avi(run/manifest['video'],report['streams']['camera']['records'])
    report['all_source_and_recording_hashes_unchanged_after_inspection'] = all(sha256(ROOT/e['local'])==e['sha256'] for e in inventory)
    assert report['all_source_and_recording_hashes_unchanged_after_inspection']
    report['head'] = subprocess.check_output(['git','-C',str(ROOT),'rev-parse','HEAD']).decode().strip()
    target = TRANSFER/'inspection.json'
    assert subprocess.run(['git','-C',str(ROOT),'check-ignore','-q','--no-index',str(target)]).returncode == 0
    target.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print('Saved read-only inspection report to '+str(target))
    print(json.dumps({'streams':{k:{'records':v['records'],'hz':v['elapsed']['observed_hz']} for k,v in report['streams'].items()},
                      'video':report['video'],'hashes_unchanged':report['all_source_and_recording_hashes_unchanged_after_inspection']},indent=2))


if __name__ == '__main__':
    main()
