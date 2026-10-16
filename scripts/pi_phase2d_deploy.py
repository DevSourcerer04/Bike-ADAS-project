"""Reversible two-file deployment and stationary installed-path bench.

Run as bikepi, from a fresh transaction candidate/ directory with the Phase 2C
support module. Never changes service units, models, or existing recordings.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import base64
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

import pi_phase2c_bench as support

INSTALLED = Path('/home/bikepi/bike_adas')
TRANSACTIONS = Path('/home/bikepi/bike_adas_phase2d')
TARGETS = ('main.py', 'record.sh')
SOURCE_BACKUPS = ('main.py', 'record.sh', 'run_recording.py', 'deploy.prototxt',
                  'bike-adas.service', 'RUNNER_README.md', 'install-service.sh')
UNIT = Path('/etc/systemd/system/bike-adas.service')
BASELINE = {
    'main.py': 'bca0a6e7472332e08ed13048768e4786bd4c5838c97357abd332da1fa12ade3e',
    'record.sh': 'e7bb015609391c6412ee54f1ac4b6e329b97be2eebd409b27d56f599baeb9e3a',
    'run_recording.py': '8b794bed88d855b1edfa303a20bf64595de078c7807ef6e265c5ff260782813a',
    'deploy.prototxt': '2d180f723b3109e21f8287f6b3c691390d07b60eed998327cd3259ffa0e50608',
    'bike-adas.service': 'ba2039630bb49a7f07d80e77a7b6eba7494d25115dec5e60c55829e42a1ce049',
}


def location(transaction_id):
    if not re.fullmatch(r'\d{8}_\d{6}_\d{6}', transaction_id):
        raise ValueError('Invalid transaction ID')
    root = TRANSACTIONS / transaction_id
    if TRANSACTIONS.is_symlink() or root.is_symlink() or root.resolve() != root:
        raise ValueError('Refusing transaction symlink/path escape')
    return root


def save(path, value):
    if path.is_symlink():
        raise ValueError('Refusing report symlink')
    # Atomic report updates leave the last completed state available on failure.
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.state-', delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write((json.dumps(value, indent=2, allow_nan=False) + '\n').encode())
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
    os.replace(temp, path)


def regular(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('Expected regular file: ' + str(path))
    return path


def identity(path):
    regular(path)
    result = support.entry(path)
    info = path.stat()
    result.update(mode=stat.S_IMODE(info.st_mode), uid=info.st_uid, gid=info.st_gid)
    return result


@contextmanager
def installed_lock():
    import fcntl
    with regular(INSTALLED / '.recording.lock').open('rb') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def replace_source(source, target, metadata):
    """Atomic replacement of a bikepi-owned source, retaining its mode/group."""
    regular(source)
    regular(target)
    if target.name not in TARGETS or target.parent != INSTALLED:
        raise ValueError('Refusing replacement outside the two installed targets')
    if target.stat().st_uid != os.getuid() or metadata['uid'] != os.getuid():
        raise ValueError('Target is not bikepi-owned; no sudo or ownership change attempted')
    data = source.read_bytes()
    with tempfile.NamedTemporaryFile(dir=INSTALLED, prefix='.phase2d-', delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            os.fchmod(stream.fileno(), metadata['mode'])
            os.fchown(stream.fileno(), metadata['uid'], metadata['gid'])
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def recording_inventory():
    # Inventory original captures without rewriting or hashing gigabytes of video.
    return {p.name: {'bytes': p.stat().st_size, 'mtime_ns': p.stat().st_mtime_ns}
            for p in INSTALLED.iterdir() if re.fullmatch(
                r'\d{8}_\d{6}_\d{6}_(?:run_info\.json|camera\.jsonl|rplidar\.jsonl|tfmini\.jsonl|mpu6050\.jsonl|annotated\.avi|raw\.avi)', p.name)}


def verify_protected(state):
    for name, value in state['old_recordings'].items():
        p = regular(INSTALLED / name)
        if {'bytes': p.stat().st_size, 'mtime_ns': p.stat().st_mtime_ns} != value:
            raise RuntimeError('Original recording metadata changed: ' + name)
    for path, expected in state['protected'].items():
        if identity(Path(path)) != expected:
            raise RuntimeError('Protected source/unit/model changed: ' + path)


def verify_backups(root, state):
    for name, value in state['backups'].items():
        if support.sha(regular(root / 'backup' / name)) != value['sha256']:
            raise RuntimeError('Backup hash mismatch: ' + name)


def verify_service_workflow(quiet):
    service = quiet.get('service', {})
    if service.get('returncode') != 0 or not re.search(
            r'argv\[\]=/bin/bash /home/bikepi/bike_adas/record\.sh 600\s*;',
            service.get('stdout', '')):
        raise RuntimeError('Loaded service no longer uses the verified installed 600-second launcher')


def deploy(root, expected):
    if set(expected) != set(TARGETS):
        raise ValueError('Expected exactly main.py and record.sh')
    if (root / 'transaction.json').exists():
        raise RuntimeError('Transaction already used; collect/rollback it instead of redeploying')
    for name in TARGETS:
        candidate = regular(root / 'candidate' / name)
        if support.sha(candidate) != expected[name]:
            raise RuntimeError('Candidate hash mismatch: ' + name)
        if name.endswith('.sh') and b'\r' in candidate.read_bytes():
            raise RuntimeError('Candidate shell script contains CR line endings')
    source = (root / 'candidate' / 'main.py').read_text(encoding='utf-8')
    compile(source, 'candidate/main.py', 'exec')
    syntax = support.command(['bash', '-n', str(root / 'candidate' / 'record.sh')])
    if syntax['returncode'] != 0:
        raise RuntimeError('Bash syntax failed: ' + json.dumps(syntax))
    if not support.PYTHON.is_file() or not os.access(support.PYTHON, os.X_OK):
        raise RuntimeError('Existing virtual environment unavailable')
    with installed_lock():
        quiet = support.quiet_snapshot()
        verify_service_workflow(quiet)
        power = support.power_sample()
        if power['mask'] is None or power['mask'] & 0xf:
            raise RuntimeError('Power unavailable or current warning active before deployment: ' + json.dumps(power))
        for name, digest in BASELINE.items():
            if support.sha(regular(INSTALLED / name)) != digest:
                raise RuntimeError('Installed baseline drift; refusing overwrite: ' + name)
        if support.sha(regular(UNIT)) != BASELINE['bike-adas.service']:
            raise RuntimeError('Installed systemd unit differs from verified baseline')
        backup = root / 'backup'
        backup.mkdir(mode=0o700)
        state = {'schema_version': 1, 'transaction_id': root.name, 'started_utc': support.utc(),
                 'status': 'backing_up', 'expected': expected, 'quiet_before_deploy': quiet,
                 'power_before_deploy': power,
                 'backups': {}, 'old_recordings': recording_inventory(),
                 'kernel_version_at_deployment': support.command(['uname', '-a']),
                 'prior_phase2c_kernel_precise': support.command([
                     'journalctl', '-k', '--since', '@1792104527', '--until', '@1792104595',
                     '--no-pager', '-o', 'short-iso-precise'])}
        sources = {n: INSTALLED / n for n in SOURCE_BACKUPS}
        sources['systemd_bike-adas.service'] = UNIT
        for name, path in sources.items():
            original = identity(path)
            shutil.copy2(path, backup / name)
            if support.sha(backup / name) != original['sha256']:
                raise RuntimeError('Backup copy mismatch: ' + name)
            state['backups'][name] = dict(original, original_path=str(path))
        # Weights are hashed in place; their bytes never enter staging/backup/SCP.
        protected_paths = [INSTALLED / n for n in SOURCE_BACKUPS if n not in TARGETS]
        protected_paths += [UNIT, INSTALLED / 'mobilenet_iter_73000.caffemodel']
        state['protected'] = {str(p): identity(p) for p in protected_paths}
        state['status'] = 'backed_up'
        save(root / 'transaction.json', state)
        verify_backups(root, state)
        try:
            for name in TARGETS:
                replace_source(root / 'candidate' / name, INSTALLED / name, state['backups'][name])
            if any(support.sha(INSTALLED / n) != expected[n] for n in TARGETS):
                raise RuntimeError('Installed candidate hash mismatch after replacement')
            verify_protected(state)
        except BaseException as exc:
            for name in TARGETS:
                replace_source(backup / name, INSTALLED / name, state['backups'][name])
            state.update(status='automatically_rolled_back', deployment_error=str(exc))
            save(root / 'transaction.json', state)
            raise
        state.update(status='deployed_test_pending', deployed_utc=support.utc(),
                     installed_after_deploy={n: identity(INSTALLED / n) for n in TARGETS})
        save(root / 'transaction.json', state)
    return state


def prepare_installed_test(root, expected):
    """Verify the reviewed installed bytes; never deploy, back up or restore."""
    paths = [INSTALLED / n for n in SOURCE_BACKUPS] + [UNIT]
    if set(expected) != {str(p) for p in paths}:
        raise ValueError('Test-only expectations must cover all seven source/config files and installed unit')
    if (root / 'transaction.json').exists():
        raise RuntimeError('Test transaction already used; collect instead of rerunning')
    with installed_lock():
        quiet = support.quiet_snapshot()
        verify_service_workflow(quiet)
        for p in paths:
            if support.sha(regular(p)) != expected[str(p)]:
                raise RuntimeError('Installed bytes changed since reviewed inspection; refusing test: ' + str(p))
        if not support.PYTHON.is_file() or not os.access(support.PYTHON, os.X_OK):
            raise RuntimeError('Existing Pi virtual environment unavailable')
        state = {'schema_version': 1, 'mode': 'test_only', 'transaction_id': root.name,
                 'started_utc': support.utc(), 'status': 'installed_test_prepared_no_deployment',
                 'expected_reviewed_files': expected, 'quiet_before_test': quiet,
                 'old_recordings': recording_inventory(),
                 'protected': {str(p): identity(p) for p in paths + [INSTALLED / 'mobilenet_iter_73000.caffemodel']},
                 'kernel_version_at_test': support.command(['uname', '-a'])}
        save(root / 'transaction.json', state)
    return state


def usb_snapshot():
    """Read sysfs/udev identity; never reset/unbind/reconfigure a USB device."""
    devices = {}
    for port in sorted(Path('/dev').glob('ttyUSB*')) + sorted(Path('/dev').glob('ttyACM*')):
        node = Path('/sys/class/tty') / port.name / 'device'
        item = {'port': str(port), 'sysfs': str(node.resolve()),
                'udev': support.command(['udevadm','info','--query=property','--name='+str(port)])}
        try:
            for parent in [node.resolve()] + list(node.resolve().parents):
                if (parent/'idVendor').is_file() and (parent/'idProduct').is_file():
                    item['usb_device'] = str(parent)
                    for name in ('idVendor','idProduct','manufacturer','product','serial','busnum','devnum'):
                        if (parent/name).is_file():
                            item[name] = (parent/name).read_text().strip()
                    break
        except OSError as exc:
            item['identity_read_error']=str(exc)
        devices[port.name] = item
    return {'utc':support.utc(), 'serial_devices':devices,
            'camera_udev':support.command(['udevadm','info','--query=property','--name=/dev/video0'])}


def bench(root, state, *, seconds=60, usb_diagnostics=False):
    if type(seconds) is not int or not 10 <= seconds <= 60:
        raise ValueError('Bench duration must be an integer from 10 through 60 seconds')
    report = root / 'bench_evidence.json'
    if report.exists():
        raise RuntimeError('Bench already attempted; refusing another capture')
    quiet = support.quiet_snapshot()
    verify_protected(state)
    before = support.installed_identity()
    first = support.power_sample()
    if first['mask'] is None or first['mask'] & 0xf:
        raise RuntimeError('Power unavailable or current warning active: ' + json.dumps(first))
    since = '@' + str(int(time.time()))
    evidence = {'schema_version': 1, 'phase': '2D', 'transaction_id': root.name,
                'started_utc': support.utc(), 'stage': str(INSTALLED),
                'official_power_supply_user_confirmed': True, 'stationary_user_confirmed': True,
                'python': str(support.PYTHON), 'argv': ['bash', str(INSTALLED / 'record.sh'), str(seconds)],
                'quiet_before': quiet, 'installed_before': before, 'power_samples': [first],
                'kernel_before': precise_kernel_log(since)}
    old_manifests = set(INSTALLED.glob('*_run_info.json'))
    if usb_diagnostics:
        evidence['usb_before'] = usb_snapshot()
    save(report, evidence)
    env = dict(os.environ, BIKE_PYTHON=str(support.PYTHON), PYTHONDONTWRITEBYTECODE='1')
    with (root / 'bench_console.log').open('xb') as log:
        proc = subprocess.Popen(evidence['argv'], cwd=INSTALLED, env=env, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + seconds + 40
        while proc.poll() is None:
            evidence['power_samples'].append(support.power_sample())
            if time.monotonic() > deadline:
                proc.terminate()
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                evidence['timeout'] = 'Only the bounded installed-path foreground child was terminated'
                break
            time.sleep(1)
        evidence['recorder_exit_code'] = proc.wait()
    evidence['child_exit_observed_utc'] = support.utc()
    evidence['post_exit_observation_s'] = 5
    for _ in range(5):
        time.sleep(1)
        evidence['power_samples'].append(support.power_sample())
    evidence['power_samples'].append(support.power_sample())
    evidence.update(ended_utc=support.utc(), kernel_after=precise_kernel_log(since),
                    installed_after=support.installed_identity())
    if usb_diagnostics:
        evidence['usb_after'] = usb_snapshot()
    evidence['installed_unchanged'] = evidence['installed_after'] == before  # During bench, after deployment.
    try:
        evidence['quiet_after'] = support.quiet_snapshot()
        verify_service_workflow(evidence['quiet_after'])
    except RuntimeError as exc:
        evidence['quiet_after_error'] = str(exc)
    manifests = sorted(set(INSTALLED.glob('*_run_info.json')) - old_manifests)
    evidence['new_manifests'] = [p.name for p in manifests]
    try:
        verify_protected(state)
        evidence['protected_unchanged'] = True
    except RuntimeError as exc:
        evidence['protected_unchanged'] = False
        evidence['protected_error'] = str(exc)
    save(report, evidence)
    state.update(status='bench_finished_review_pending', bench_exit=evidence['recorder_exit_code'],
                 run_id=manifests[0].name.removesuffix('_run_info.json') if len(manifests) == 1 else None)
    save(root / 'transaction.json', state)


def precise_kernel_log(since):
    return support.command(['journalctl', '-k', '--since', since, '--no-pager', '-o', 'short-iso-precise'])


def person_restart_sequence(root, expected):
    path = root/'sequence.json'
    if path.exists() or (root/'first').exists() or (root/'reopen').exists():
        raise RuntimeError('Sequence already attempted; collect instead of rerunning')
    sequence = {'schema_version':1, 'transaction_id':root.name, 'started_utc':support.utc(),
                'mode':'person_restart', 'person_in_view_user_confirmed':True,
                'requested_seconds_each':30, 'runs':[], 'status':'running'}
    save(path,sequence)
    try:
        for label in ('first','reopen'):
            folder = root/label
            folder.mkdir(mode=0o700)
            state = prepare_installed_test(folder,expected)
            bench(folder,state,seconds=30,usb_diagnostics=True)
            sequence['runs'].append({'label':label,'run_id':state.get('run_id'),
                                     'recorder_exit_code':state.get('bench_exit')})
            save(path,sequence)
            if state.get('bench_exit') != 0 or not state.get('run_id'):
                raise RuntimeError(label+' failed; no automatic retry or further capture')
            diagnostics=json.loads((folder/'bench_evidence.json').read_text())
            masks=[s.get('mask') for s in diagnostics.get('power_samples',[])]
            if (diagnostics.get('protected_unchanged') is not True or 'quiet_after_error' in diagnostics
                    or not masks or any(type(m) is not int or m & 0xf for m in masks)
                    or ((masks[-1] & 0xf0000) & ~(masks[0] & 0xf0000))):
                raise RuntimeError(label+' has protected-file/quiet/power diagnostic failure; follow-up skipped')
            manifest=json.loads((INSTALLED/(state['run_id']+'_run_info.json')).read_text())
            if any(manifest.get('final_status',{}).get(n,{}).get('status')!='ok'
                   for n in ('camera','rplidar','tfmini','mpu6050')):
                raise RuntimeError(label+' has unhealthy sensors; follow-up skipped')
        sequence['status']='two_captures_finished_review_pending'
    except Exception as exc:
        sequence.update(status='incomplete',error=type(exc).__name__+': '+str(exc))
    sequence['ended_utc']=support.utc()
    save(path,sequence)


def collect_sequence(root):
    support.quiet_snapshot()
    sequence=json.loads((root/'sequence.json').read_text())
    if not sequence.get('ended_utc'):
        raise RuntimeError('Sequence active/unfinalized; do not collect or start again')
    result={'transaction_id':root.name,'mode':'person_restart','sequence':sequence,
            'missing_artifacts':[],'files':[dict(support.entry(root/'sequence.json'),
            path=str(root/'sequence.json'),local_relative='sequence.json')]}
    for label in ('first','reopen'):
        folder=root/label
        if not (folder/'transaction.json').is_file():
            result['missing_artifacts'].append(label+': no completed preparation')
            continue
        item=collect(folder)
        result['missing_artifacts'] += [label+': '+s for s in item['missing_artifacts']]
        local_folder=item['run_id'] or label+'_diagnostics'
        for entry in item['files']:
            result['files'].append(dict(entry,local_relative=local_folder+'/'+entry['local_relative']))
    return result


def collect(root):
    support.quiet_snapshot()
    state = json.loads((root / 'transaction.json').read_text(encoding='utf-8'))
    if (root / 'bench_evidence.json').exists():
        evidence = json.loads((root / 'bench_evidence.json').read_text(encoding='utf-8'))
        if not evidence.get('ended_utc') and state.get('run_id'):
            raise RuntimeError('Unfinalized evidence conflicts with run ID; inspect before hashing')
    run_id = state.get('run_id')
    originals = [INSTALLED / (run_id + '_' + n) for n in support.ARTIFACTS] if run_id else []
    present = [p for p in originals if p.is_file() and not p.is_symlink()]
    missing = [p.name for p in originals if p not in present] if run_id else ['No single finalized run manifest']
    paths = list(present)
    if run_id:
        sidecar = root / (run_id + '_sha256.txt')
        hashes = ''.join(support.sha(p) + '  ' + p.name + '\n' for p in present)
        if sidecar.exists():
            if sidecar.read_text(encoding='utf-8') != hashes:
                raise RuntimeError('Test artifacts changed after first collection')
        else:
            with sidecar.open('x', encoding='utf-8') as stream:
                stream.write(hashes)
        paths.append(sidecar)
    paths += [root / n for n in ('bench_evidence.json', 'bench_console.log', 'transaction.json') if (root / n).is_file()]
    result = {'transaction_id': root.name, 'run_id': run_id, 'missing_artifacts': missing,
              'mode': state.get('mode','deployment'), 'status': state['status'], 'files': []}
    for p in paths:
        result['files'].append(dict(support.entry(p), path=str(p), local_relative=p.name))
    if state.get('mode') != 'test_only':
        for p in sorted((root / 'backup').iterdir()):
            result['files'].append(dict(support.entry(regular(p)), path=str(p), local_relative='backup/' + p.name))
    return result


def rollback(root):
    state = json.loads(regular(root / 'transaction.json').read_text(encoding='utf-8'))
    if state.get('mode') == 'test_only':
        raise RuntimeError('Test-only transaction changed no source; rollback is not applicable')
    with installed_lock():
        support.quiet_snapshot()
        verify_backups(root, state)
        for name in TARGETS:
            current = support.sha(regular(INSTALLED / name))
            if current not in (state['expected'][name], state['backups'][name]['sha256']):
                raise RuntimeError('Installed file drift; refusing rollback overwrite: ' + name)
        for name in TARGETS:
            replace_source(root / 'backup' / name, INSTALLED / name, state['backups'][name])
            if support.sha(INSTALLED / name) != state['backups'][name]['sha256']:
                raise RuntimeError('Rollback hash mismatch: ' + name)
        state.update(status='rolled_back', rollback_utc=support.utc())
        save(root / 'transaction.json', state)
    return {'transaction_id': root.name, 'status': state['status'],
            'restored': {n: identity(INSTALLED / n) for n in TARGETS},
            'service': support.quiet_snapshot()['service']}


def dispatch(request):
    if os.getuid() == 0 or Path.home() != Path('/home/bikepi'):
        raise RuntimeError('Connect as bikepi, not root')
    if INSTALLED.resolve() != INSTALLED:
        raise RuntimeError('Installed directory is a symlink')
    root = location(request['transaction_id'])
    if Path(__file__).resolve().parent != root / 'candidate':
        raise RuntimeError('Helper is outside the transaction candidate directory')
    if request['mode'] == 'rollback':
        return rollback(root)
    if request['mode'] == 'collect':
        if (root/'sequence.json').is_file():
            return collect_sequence(root)
        return collect(root)
    if request['mode'] == 'person_restart':
        if request.get('official_stationary') is not True or request.get('person_in_view') is not True:
            raise ValueError('Official supply, stationary setup and person-in-view confirmation required')
        person_restart_sequence(root,request['expected'])
        return collect_sequence(root)
    if request['mode'] not in ('deploy_test','test_installed') or request.get('official_stationary') is not True:
        raise ValueError('Expected a stationary test/deployment mode and official-supply confirmation')
    if request['mode'] == 'test_installed':
        state = prepare_installed_test(root, request['expected'])
    else:
        state = deploy(root, request['expected'])
    try:
        bench(root, state)
    except Exception as exc:
        state['bench_error'] = type(exc).__name__ + ': ' + str(exc)
        save(root / 'transaction.json', state)
        # Leave failed-run evidence intact and offer collection/explicit rollback.
    return collect(root)


def main():
    import fcntl
    request = json.loads(base64.b64decode(sys.argv[1], validate=True))
    root = location(request['transaction_id'])
    lock_path = root / '.operation.lock'
    if lock_path.is_symlink():
        raise ValueError('Refusing operation-lock symlink')
    with lock_path.open('a+b') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return dispatch(request)


if __name__ == '__main__':
    try:
        print(json.dumps(main(), allow_nan=False))
    except Exception as exc:
        print(json.dumps({'error': type(exc).__name__ + ': ' + str(exc)}))
        raise SystemExit(1)
