"""Stream over SSH stdin; write only in the isolated Phase 2C staging folder.

No service control, package installation, model download, or installed-file writes.
The Windows companion supplies base64 JSON, never a password.
"""
import base64
from contextlib import ExitStack
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

STAGE = Path('/home/bikepi/bike_adas_phase2c_review')
INSTALLED = Path('/home/bikepi/bike_adas')
PYTHON = Path('/home/bikepi/bike-venv/bin/python')
SOURCES = ('main.py', 'record.sh', 'deploy.prototxt')
ARTIFACTS = ('run_info.json', 'camera.jsonl', 'rplidar.jsonl', 'tfmini.jsonl',
             'mpu6050.jsonl', 'annotated.avi', 'raw.avi')


def utc():
    return datetime.now(timezone.utc).isoformat()


def command(args, timeout=10):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return {'args': list(args), 'returncode': p.returncode,
                'stdout': p.stdout.strip(), 'stderr': p.stderr.strip()}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {'args': list(args), 'returncode': None, 'stdout': '', 'stderr': str(exc)}


def sha(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def entry(path):
    stat = path.stat()
    return {'name': path.name, 'bytes': stat.st_size, 'mtime_ns': stat.st_mtime_ns,
            'sha256': sha(path)}


def installed_identity():
    paths = [INSTALLED / n for n in SOURCES]
    paths += [INSTALLED / 'bike-adas.service', Path('/etc/systemd/system/bike-adas.service')]
    return {str(p): entry(p) for p in paths}


def quiet_snapshot():
    """Conservative service/process check: never stop somebody else's recorder."""
    service = command(['systemctl', 'show', 'bike-adas.service', '--no-pager',
                       '-p', 'ActiveState', '-p', 'MainPID', '-p', 'ExecStart',
                       '-p', 'FragmentPath', '-p', 'UnitFileState'])
    values = dict(line.split('=', 1) for line in service['stdout'].splitlines() if '=' in line)
    matches, unreadable = [], []
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit() or int(proc.name) == os.getpid():
            continue
        try:
            args = (proc / 'cmdline').read_bytes().decode(errors='replace').split('\0')
        except FileNotFoundError:
            continue
        except PermissionError:
            unreadable.append(proc.name)
            continue
        if any(Path(a).name in ('main.py', 'record.sh', 'run_recording.py') for a in args if a):
            matches.append({'pid': int(proc.name), 'argv': args})
    result = {'utc': utc(), 'service': service, 'recorder_processes': matches,
              'unreadable_processes': unreadable,
              'serial_by_id': command(['ls', '-l', '/dev/serial/by-id/'])}
    if (service['returncode'] != 0 or values.get('ActiveState') != 'inactive'
            or values.get('MainPID') != '0' or matches or unreadable):
        raise RuntimeError('Quiet-period check failed; nothing was stopped: ' + json.dumps(result))
    return result


def power_sample():
    sample = {'utc': utc(), 'throttled': command(['vcgencmd', 'get_throttled']),
              'temperature': command(['vcgencmd', 'measure_temp'])}
    raw = sample['throttled']
    match = re.fullmatch(r'throttled=(0x[0-9a-fA-F]+)', raw['stdout'])
    sample['mask'] = int(match[1], 16) if raw['returncode'] == 0 and match else None
    return sample


def kernel_log(since):
    # Permission errors are evidence of a pending check, never an empty clean log.
    return command(['journalctl', '-k', '--since', since, '--no-pager', '-o', 'short-iso'])


def verified_stage(expected):
    if STAGE.is_symlink() or STAGE.resolve() != STAGE or not STAGE.is_dir():
        raise RuntimeError('Staging directory missing or is a symlink')
    if set(expected) != set(SOURCES):
        raise ValueError('Expected exactly the three candidate sources')
    for name in SOURCES:
        path = STAGE / name
        if path.is_symlink() or not path.is_file() or sha(path) != expected[name]:
            raise RuntimeError('Staged source hash mismatch: ' + name)
    return {name: entry(STAGE / name) for name in SOURCES}


def prepare():
    quiet = quiet_snapshot()
    if not PYTHON.is_file() or not os.access(PYTHON, os.X_OK):
        raise RuntimeError('Existing Pi virtual environment unavailable: ' + str(PYTHON))
    if not (INSTALLED / 'mobilenet_iter_73000.caffemodel').is_file():
        raise RuntimeError('Existing model weight unavailable; no download attempted')
    if STAGE.is_symlink() or STAGE.resolve() != STAGE:
        raise RuntimeError('Refusing a staging symlink')
    STAGE.mkdir(exist_ok=True)
    allowed = set(SOURCES) | {'mobilenet_iter_73000.caffemodel'}
    unexpected = [p.name for p in STAGE.iterdir() if p.name not in allowed]
    if unexpected:
        raise RuntimeError('Staging has prior artifacts; use -CollectOnly for a finished bench, '
                           'or ask for review before another test: ' + ', '.join(unexpected))
    for name in SOURCES:
        if (STAGE / name).is_symlink():
            raise RuntimeError('Refusing source symlink: ' + name)
    return {'quiet': quiet, 'installed': installed_identity(),
            'existing_sources': {n: entry(STAGE / n) for n in SOURCES if (STAGE / n).is_file()},
            'power': power_sample(), 'stage': str(STAGE)}


def bench(expected, official_psu):
    import fcntl  # Only this remote mode uses Linux advisory locks.
    if official_psu is not True:
        raise ValueError('Physical official-power-supply confirmation required')
    sources = verified_stage(expected)
    weight = STAGE / 'mobilenet_iter_73000.caffemodel'
    target = INSTALLED / weight.name
    if weight.is_symlink():
        if weight.resolve() != target.resolve():
            raise RuntimeError('Unexpected existing model symlink target')
    elif weight.exists():
        raise RuntimeError('Unexpected weight copy in staging')
    else:
        weight.symlink_to(target)
    report_path = STAGE / 'bench_evidence.json'
    if report_path.exists() or list(STAGE.glob('*_run_info.json')):
        raise RuntimeError('Prior bench exists; refusing to overwrite evidence or rerun')
    # Open the existing installed lock READ ONLY. This blocks cooperating
    # installed record.sh invocations throughout capture without editing it.
    with ExitStack() as stack:
        installed_lock = stack.enter_context((INSTALLED / '.recording.lock').open('rb'))
        fcntl.flock(installed_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        stage_lock = stack.enter_context((STAGE / '.phase2c_bench.lock').open('xb'))
        fcntl.flock(stage_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        quiet = quiet_snapshot()
        before = installed_identity()
        started = utc()
        # GNU journalctl accepts a Unix-epoch time independently of local timezone.
        since = '@' + str(int(time.time()))
        first = power_sample()
        if first['mask'] is None or first['mask'] & 0xf:
            raise RuntimeError('Power diagnostic unavailable or current warning set: ' + json.dumps(first))
        args = ['bash', str(STAGE / 'record.sh'), '60', '--save-raw-video']
        evidence = {'schema_version': 1, 'started_utc': started, 'stage': str(STAGE),
                    'official_power_supply_user_confirmed': True,
                    'python': str(PYTHON), 'argv': args, 'source_files': sources,
                    'quiet_before': quiet, 'installed_before': before,
                    'installed_lock_opened_read_only': True,
                    'power_samples': [first], 'kernel_before': kernel_log(since)}
        report_path.write_text(json.dumps(evidence, indent=2) + '\n', encoding='utf-8')
        env = dict(os.environ, BIKE_PYTHON=str(PYTHON), PYTHONDONTWRITEBYTECODE='1')
        log_path = STAGE / 'bench_console.log'
        # Only the isolated child may be signalled if it exceeds the bound.
        with log_path.open('xb') as log:
            proc = subprocess.Popen(args, cwd=STAGE, env=env, stdin=subprocess.DEVNULL,
                                    stdout=log, stderr=subprocess.STDOUT)
            deadline = time.monotonic() + 100
            while proc.poll() is None:
                evidence['power_samples'].append(power_sample())
                if time.monotonic() > deadline:
                    proc.terminate()
                    try:
                        proc.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                    evidence['timeout'] = 'Isolated candidate exceeded 100 seconds; terminated only that child'
                    break
                time.sleep(1)
            evidence['recorder_exit_code'] = proc.wait()
        evidence['power_samples'].append(power_sample())
        evidence['ended_utc'] = utc()
        evidence['kernel_after'] = kernel_log(since)
        evidence['installed_after'] = installed_identity()
        evidence['installed_unchanged'] = evidence['installed_after'] == before
        try:
            evidence['quiet_after'] = quiet_snapshot()
        except RuntimeError as exc:
            evidence['quiet_after_error'] = str(exc)
        evidence['source_files_after'] = verified_stage(expected)
        report_path.write_text(json.dumps(evidence, indent=2) + '\n', encoding='utf-8')
    return collect()


def collect():
    if STAGE.is_symlink() or STAGE.resolve() != STAGE:
        raise RuntimeError('Refusing staging symlink')
    quiet_snapshot()
    evidence = json.loads((STAGE / 'bench_evidence.json').read_text(encoding='utf-8'))
    if not evidence.get('ended_utc'):
        raise RuntimeError('Bench diagnostics have not finalized; do not hash an active/abandoned capture')
    manifests = list(STAGE.glob('*_run_info.json'))
    if len(manifests) > 1:
        raise RuntimeError('Expected one staged manifest; inspect staging; no files deleted')
    # Even a launcher failure before a manifest must allow its diagnostics back.
    run_id = (manifests[0].name.removesuffix('_run_info.json') if manifests else
              datetime.fromisoformat(evidence['started_utc']).strftime('%Y%m%d_%H%M%S_%f'))
    if not re.fullmatch(r'\d{8}_\d{6}_\d{6}', run_id):
        raise ValueError('Invalid staged run ID')
    originals = [STAGE / (run_id + '_' + suffix) for suffix in ARTIFACTS]
    existing = [p for p in originals if p.is_file() and not p.is_symlink()]
    missing = [p.name for p in originals if p not in existing]
    checksums = ''.join(sha(p) + '  ' + p.name + '\n' for p in existing)
    sidecar = STAGE / (run_id + '_sha256.txt')
    if sidecar.exists():
        if sidecar.is_symlink() or sidecar.read_text(encoding='utf-8') != checksums:
            raise RuntimeError('Original staged artifacts changed since first collection')
    else:
        with sidecar.open('x', encoding='utf-8') as stream:
            stream.write(checksums)
    extras = [STAGE / 'bench_evidence.json', STAGE / 'bench_console.log', sidecar]
    return {'run_id': run_id, 'stage': str(STAGE), 'missing_artifacts': missing,
            'files': [entry(p) for p in existing + extras if p.is_file() and not p.is_symlink()]}


def main():
    request = json.loads(base64.b64decode(sys.argv[1], validate=True))
    if os.getuid() == 0 or Path.home() != Path('/home/bikepi'):
        raise RuntimeError('Connect as bikepi, not root')
    mode = request['mode']
    if mode == 'prepare':
        return prepare()
    if mode == 'bench':
        return bench(request['expected'], request.get('official_psu'))
    if mode == 'collect':
        return collect()
    raise ValueError('Unknown mode')


if __name__ == '__main__':
    try:
        print(json.dumps(main(), allow_nan=False))
    except Exception as exc:
        print(json.dumps({'error': type(exc).__name__ + ': ' + str(exc)}))
        raise SystemExit(1)
