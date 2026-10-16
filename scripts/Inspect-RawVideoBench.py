"""Compare a future paired-video Pi bench capture; never changes its inputs."""
import argparse
import hashlib
import importlib.util
import json
import io
from pathlib import Path
import re
import struct
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def inspect_power(run_dir):
    path = run_dir / 'bench_evidence.json'
    if not path.is_file() or path.is_symlink():
        return {'pending': 'Missing isolated-runner diagnostics; no power/service verdict available'}, False
    evidence = json.loads(path.read_text(encoding='utf-8'))
    samples = evidence.get('power_samples', [])
    masks = [s.get('mask') for s in samples]
    known = len(masks) >= 2 and all(type(m) is int and m >= 0 for m in masks)
    current = [s['utc'] for s in samples if type(s.get('mask')) is int and s['mask'] & 0xf]
    # Historical flags already present before capture are not a new bench event.
    new_history = ((masks[-1] & 0xf0000) & ~(masks[0] & 0xf0000)) if known else None
    kernel = evidence.get('kernel_after', {})
    accessible = (kernel.get('returncode') == 0
                  and not re.search(r'permission|not seeing|no journal files',
                                    kernel.get('stderr', ''), re.I))
    warnings = [line for line in kernel.get('stdout', '').splitlines()
                if re.search(r'under.?voltage|voltage.normal|throttl|power.*warn', line, re.I)]
    result = {'recorder_exit_code': evidence.get('recorder_exit_code'),
              'official_power_supply_user_confirmed': evidence.get('official_power_supply_user_confirmed'),
              'installed_unchanged': evidence.get('installed_unchanged'),
              'sample_count': len(samples), 'first_mask': masks[0] if masks else None,
              'last_mask': masks[-1] if masks else None, 'current_warning_samples_utc': current,
              'new_historical_warning_bits': new_history,
              'historical_warning_bits_present_before': masks[0] & 0xf0000 if known else None,
              'kernel_log_accessible': accessible, 'kernel_warning_lines': warnings,
              'limitation': 'One-second host polls cannot exclude shorter events. Pre-existing history bits do not date an event to this bench.'}
    passed = (evidence.get('recorder_exit_code') == 0 and not evidence.get('timeout')
              and evidence.get('official_power_supply_user_confirmed') is True
              and evidence.get('installed_unchanged') is True and 'quiet_after' in evidence and 'quiet_after_error' not in evidence
              and known and not current and new_history == 0 and accessible and not warnings)
    result['checks_passed'] = passed
    if evidence.get('phase') == '2D':
        result['protected_sources_units_weights_and_old_recordings_unchanged'] = evidence.get('protected_unchanged')
        result['stationary_user_confirmed'] = evidence.get('stationary_user_confirmed')
        passed = passed and evidence.get('protected_unchanged') is True and evidence.get('stationary_user_confirmed') is True
        result['checks_passed'] = passed
    return result, passed


def save_preview_frames(path, ordinals, output_dir, role):
    """Copy decoded first/middle/last MJPEG frames into ignored PNGs for review."""
    from PIL import Image
    selected = []
    ordinal = 0
    with path.open('rb') as stream:
        def walk(begin, end, context=b''):
            nonlocal ordinal
            pos = begin
            while pos + 8 <= end:
                stream.seek(pos)
                kind, size = struct.unpack('<4sI', stream.read(8))
                data, limit = pos + 8, pos + 8 + size
                if limit > end:
                    raise ValueError('AVI chunk exceeds parent while extracting previews')
                if kind in (b'RIFF', b'LIST'):
                    stream.seek(data)
                    subtype = stream.read(4)
                    walk(data + 4, limit, subtype)
                elif context in (b'movi', b'rec ') and kind in (b'00dc', b'00db'):
                    ordinal += 1
                    if ordinal in ordinals:
                        stream.seek(data)
                        with Image.open(io.BytesIO(stream.read(size))) as image:
                            target = output_dir / f'frame_{ordinal:06d}_{role}.png'
                            if target.is_symlink() or not target.resolve().is_relative_to((ROOT/'outputs').resolve()):
                                raise ValueError('Preview output escaped outputs/')
                            image.save(target)
                            selected.append({'frame_index': ordinal, 'path': str(target)})
                pos = limit + (size & 1)
        walk(0, path.stat().st_size)
    return selected


def inspect_run(run_dir, pi_hashes):
    run_dir, pi_hashes = run_dir.resolve(), pi_hashes.resolve()
    if not run_dir.is_relative_to(ROOT / 'data') or not pi_hashes.is_relative_to(ROOT / 'data'):
        raise ValueError('Bench input and checksum file must be under repository data/')
    run_id = run_dir.name
    if not re.fullmatch(r'\d{8}_\d{6}_\d{6}', run_id):
        raise ValueError('run-dir must end with the original timestamp run ID')
    names = {s: f'{run_id}_{s}.jsonl' for s in ('camera','rplidar','tfmini','mpu6050')}
    names.update(manifest=f'{run_id}_run_info.json', annotated=f'{run_id}_annotated.avi', raw=f'{run_id}_raw.avi')
    trusted = {}
    hash_file_digest = hashlib.sha256(pi_hashes.read_bytes()).hexdigest()
    for line in pi_hashes.read_text(encoding='utf-8-sig').splitlines():
        match = re.fullmatch(r'([0-9a-fA-F]{64}) [ *](.+)', line)
        if not match:
            raise ValueError('Malformed Pi sha256sum line')
        name = Path(match[2]).name
        if name in trusted:
            raise ValueError('Duplicate Pi hash entry: ' + name)
        trusted[name] = match[1].lower()
    if set(trusted) != set(names.values()):
        raise ValueError('Pi checksum file must name exactly manifest + four JSONL + both AVI files')
    helper_path = ROOT / 'scripts/Inspect-PiCaptureEvidence.py'
    spec = importlib.util.spec_from_file_location('capture_inspection', helper_path)
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    for name, expected in trusted.items():
        path = run_dir/name
        if path.is_symlink() or not path.is_file() or path.stat().st_size == 0 or helper.sha256(path) != expected:
            raise ValueError('Missing/empty file or Pi/Windows hash mismatch: ' + name)
    manifest = json.loads((run_dir/names['manifest']).read_text(encoding='utf-8'))
    if (manifest.get('files') != {s: names[s] for s in ('camera','rplidar','tfmini','mpu6050')}
            or manifest.get('video') != names['annotated'] or manifest.get('raw_video') != names['raw']):
        raise ValueError('Manifest filenames disagree with run ID and paired-video inventory')
    if not manifest.get('ended_utc') or not manifest.get('settings',{}).get('save_raw_video'):
        raise ValueError('Run has not finalized or raw video was not enabled')
    report = {'run_id':run_id, 'manifest':manifest, 'files':trusted, 'streams':{}, 'videos':{},
              'visual_review':'Pending: compare first/middle/last paired scenes for overlays; counts cannot establish unannotated content.'}
    for role in ('camera','rplidar','tfmini','mpu6050'):
        report['streams'][role] = helper.scan_jsonl(run_dir/names[role],role,manifest)
    count = report['streams']['camera']['records']
    for role in ('annotated','raw'):
        report['videos'][role] = helper.inspect_avi(run_dir/names[role],count)
    camera = report['streams']['camera']
    report['checks'] = {
        'nonempty_camera_log':count > 0,
        'all_four_logs_nonempty':all(s['records'] > 0 for s in report['streams'].values()),
        'camera_indices_contiguous':camera['first_index']==1 and camera['last_index']==count
                                    and camera['duplicate_indices']==0 and not camera['non_unit_index_steps'],
        'all_logs_well_formed':all(not s['malformed'] and s['blank_lines']==0 and not any(s['missing'].values()) for s in report['streams'].values()),
        'all_timestamps_ordered':all(s['elapsed']['negative_intervals']==0 and s['utc']['negative_intervals']==0 for s in report['streams'].values()),
        'all_last_timestamps_match_manifest':all(s['last_matches_manifest_status'] for s in report['streams'].values()),
        'all_sensor_statuses_ok':all(manifest['final_status'][s].get('status')=='ok'
                                     and manifest['final_status'][s].get('error') is None for s in report['streams']),
        'raw_attempts_equal_camera_log':type(manifest.get('raw_video_attempted_frames')) is int and manifest['raw_video_attempted_frames']==count,
        'annotated_attempts_equal_camera_log':type(manifest.get('video_attempted_frames')) is int and manifest['video_attempted_frames']==count,
        'both_videos_decode_and_match_log':all(v['all_frames_decoded_and_match_camera']
                                             and v['header_matches_camera'] and not v['errors'] for v in report['videos'].values()),
        'both_video_dimensions_match_log':all(v['decoded_dimensions']==camera['dimensions'] for v in report['videos'].values()),
        'sensor_values_internally_consistent':(
            camera['bad_boxes'] == 0
            and report['streams']['tfmini']['validity_rule_mismatches'] == 0
            and report['streams']['tfmini']['range_value_mismatches'] == 0
            and report['streams']['rplidar']['count_mismatches'] == 0
            and report['streams']['rplidar']['invalid_points'] == 0
            and report['streams']['rplidar']['closest_m_mismatches'] == 0
            and report['streams']['mpu6050']['malformed_vectors'] == 0
            and report['streams']['mpu6050']['nonfinite_readings'] == 0),
    }
    report['checks']['all_original_hashes_unchanged'] = all(helper.sha256(run_dir/name)==sha for name,sha in trusted.items())
    report['checks']['pi_checksum_file_unchanged'] = hashlib.sha256(pi_hashes.read_bytes()).hexdigest()==hash_file_digest
    report['bench_diagnostics'], diagnostic_pass = inspect_power(run_dir)
    # The synthetic/video-only checker remains usable without hardware diagnostics;
    # its machine verdict explicitly does not certify a complete bench.
    report['bench_checks_passed_except_visual_review'] = all(report['checks'].values()) and diagnostic_pass
    report['machine_checks_passed'] = all(report['checks'].values())
    output = ROOT / 'outputs/raw_video_bench' / run_id / 'comparison.json'
    if subprocess.run(['git','-C',str(ROOT),'check-ignore','-q','--no-index',str(output)]).returncode != 0:
        raise ValueError('Comparison output must be ignored by Git')
    if output.is_symlink() or not output.resolve().is_relative_to((ROOT/'outputs').resolve()):
        raise ValueError('Comparison output path escaped outputs/')
    output.parent.mkdir(parents=True,exist_ok=True)
    if report['machine_checks_passed']:
        ordinals = {1, (count+1)//2, count}
        report['preview_frames'] = {role: save_preview_frames(run_dir/names[role], ordinals, output.parent, role)
                                    for role in ('raw','annotated')}
    output.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print(json.dumps({'machine_checks_passed':report['machine_checks_passed'], 'frame_count':count,
                      'checks':report['checks'], 'bench_diagnostics':report['bench_diagnostics'],
                      'bench_checks_passed_except_visual_review':report['bench_checks_passed_except_visual_review'],
                      'report':str(output), 'visual_review':report['visual_review']},indent=2))
    return 0 if report['machine_checks_passed'] and ('pending' in report['bench_diagnostics'] or diagnostic_pass) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir',type=Path,required=True)
    parser.add_argument('--pi-hashes',type=Path,required=True)
    args=parser.parse_args()
    try:
        return inspect_run(args.run_dir,args.pi_hashes)
    except (OSError,ValueError,KeyError,TypeError,IndexError,AttributeError) as exc:
        parser.exit(2,f'error: {exc}\n')


if __name__=='__main__':
    raise SystemExit(main())
