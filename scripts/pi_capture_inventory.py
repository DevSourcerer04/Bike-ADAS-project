"""Read-only SSH helper for manual Phase 2A transfer; not Pi recorder code.

Run from stdin with python3 -B on the Pi. Never writes files or controls services.
"""
import ast
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

ROOT = Path('/home/bikepi/bike_adas')
SKIP = {'.git', '.venv', 'venv', 'env', 'envs', '__pycache__', '.cache',
        'weights', 'checkpoints', 'node_modules'}
DATA_DIRS = {'data', 'datasets', 'recordings', 'sessions', 'logs', 'outputs', 'runs'}
TEXT_EXT = {'.py', '.sh', '.service', '.txt', '.md', '.toml', '.ini', '.cfg',
            '.conf', '.json', '.yaml', '.yml', '.prototxt'}
SPECIAL = {'LICENSE', 'NOTICE', 'COPYING', 'Makefile'}


def inside(path, directory):
    try:
        path.relative_to(directory)
        return True
    except ValueError:
        return False


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def metadata(path):
    before = path.stat()
    value = digest(path)
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError('File changed during hashing: ' + str(path))
    return {'path': str(path), 'bytes': after.st_size, 'sha256': value,
            'mtime_ns': after.st_mtime_ns, 'mode': oct(stat.S_IMODE(after.st_mode))}


def command(args):
    try:
        result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                universal_newlines=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {'args': args, 'returncode': -1, 'stdout': '', 'stderr': str(exc)}
    return {'args': args, 'returncode': result.returncode,
            'stdout': result.stdout, 'stderr': result.stderr}


def run_manifest(path, include_hashes=False):
    result = {'manifest_path': str(path), 'compatible_complete': False}
    try:
        obj = json.loads(path.read_text(encoding='utf-8'))
        result['fields'] = sorted(obj)
        result['ended_utc'] = obj.get('ended_utc')
        match = re.search(r'\d{8}_\d{6}_\d{6}', str(path))
        if not match:
            raise ValueError('No timestamp run ID in manifest path; inspect manually')
        result['run_id'] = match.group()
        if not obj.get('ended_utc'):
            raise ValueError('No ended_utc; completion not established')
        files = [('manifest', path)]
        for sensor in ('camera', 'rplidar', 'tfmini', 'mpu6050'):
            name = obj['files'][sensor]
            p = (path.parent / name).resolve(strict=True)
            if p.suffix.lower() != '.jsonl':
                raise ValueError('Expected JSONL for ' + sensor)
            files.append((sensor, p))
        video = (path.parent / obj['video']).resolve(strict=True)
        if video.suffix.lower() not in {'.avi', '.mp4', '.mkv'}:
            raise ValueError('Unexpected video extension')
        files.append(('video', video))
        entries = []
        for role, p in files:
            if not inside(p, path.parent) or not p.is_file() or p.stat().st_size == 0:
                raise ValueError('Missing/empty/out-of-folder run file: ' + str(p))
            item = metadata(p) if include_hashes else {'path': str(p), 'bytes': p.stat().st_size}
            item.update(role=role, relative=p.relative_to(path.parent).as_posix())
            entries.append(item)
        if len({item['path'] for item in entries}) != 6:
            raise ValueError('Manifest does not name six distinct files')
        result.update(compatible_complete=True, files=entries)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        result['pending_reason'] = str(exc)
    return result


def inventory():
    source = []
    manifests = []
    for current, dirs, names in os.walk(str(ROOT), followlinks=False):
        base = Path(current)
        dirs[:] = [d for d in dirs if d not in SKIP and not d.startswith('.')
                   and not (base / d).is_symlink()
                   and not (base / d / 'pyvenv.cfg').is_file()
                   and len((base / d).relative_to(ROOT).parts) <= 6]
        for name in sorted(names):
            path = base / name
            if path.is_symlink() or not path.is_file():
                continue
            is_manifest = name.endswith('_run_info.json') or name in {'manifest.json', 'run_info.json'}
            if is_manifest and path.stat().st_size <= 2 * 1024 * 1024:
                manifests.append(run_manifest(path))
            if (set(path.relative_to(ROOT).parts[:-1]) & DATA_DIRS or is_manifest
                    or path.stat().st_size > 512 * 1024):
                continue
            if path.suffix.lower() in TEXT_EXT or name in SPECIAL:
                source.append(metadata(path))
    processes = []
    units = set()
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit():
            continue
        try:
            if proc.stat().st_uid != os.getuid():
                continue
            args = (proc / 'cmdline').read_bytes().decode('utf-8', 'replace').strip('\0').split('\0')
            cwd = (proc / 'cwd').resolve()
            if any(str(ROOT) in arg for arg in args) or inside(cwd, ROOT):
                groups = (proc / 'cgroup').read_text()
                units.update(re.findall(r'/([^/\n]+\.service)', groups))
                processes.append({'pid': int(proc.name), 'argv': args, 'cwd': str(cwd), 'cgroup': groups})
        except (OSError, ValueError):
            pass
    listed = command(['systemctl', 'list-unit-files', '--type=service', '--no-legend', '--no-pager'])
    for line in listed['stdout'].splitlines():
        if re.search(r'bike|adas', line, re.I):
            units.add(line.split()[0])
    services = []
    for unit in sorted(units):
        result = command(['systemctl', 'show', unit, '--no-pager', '-p', 'Id',
                          '-p', 'FragmentPath', '-p', 'ExecStart', '-p', 'User',
                          '-p', 'WorkingDirectory', '-p', 'EnvironmentFiles',
                          '-p', 'ActiveState', '-p', 'MainPID'])
        services.append(result)
    return {'hostname': os.uname().nodename, 'uid': os.getuid(), 'root': str(ROOT),
            'source_candidates': source, 'processes': processes,
            'services': services, 'manifest_candidates': manifests}


def source_file(raw):
    path = Path(raw)
    if not path.is_absolute():
        path = ROOT / path
    requested_path = str(path)
    path = path.resolve(strict=True)
    systemd_roots = [Path(p) for p in ('/etc/systemd/system', '/lib/systemd/system', '/usr/lib/systemd/system')]
    systemd = path.suffix == '.service' and any(inside(path, p) for p in systemd_roots)
    if not inside(path, ROOT) and not systemd:
        raise ValueError('Source must be inside installation or be an explicit systemd unit')
    if not path.is_file() or path.stat().st_size > 512 * 1024:
        raise ValueError('Not a small regular text file: ' + str(path))
    if path.suffix.lower() not in TEXT_EXT and path.name not in SPECIAL:
        raise ValueError('Not an allowed source/text extension: ' + str(path))
    relative_parts = path.relative_to(ROOT).parts if inside(path, ROOT) else path.parts
    if (set(relative_parts) & (SKIP | DATA_DIRS) or
            path.name.endswith('_run_info.json') or path.name in {'manifest.json', 'run_info.json'} or
            re.search(r'credential|secret|\.env|id_rsa|id_ed25519', path.name, re.I)):
        raise ValueError('Excluded source path: ' + str(path))
    content = path.read_text(encoding='utf-8')
    # Conservative gate, not a guarantee: review selected files before Git add.
    if ('PRIVATE KEY-----' in content or
            re.search(r'''(?im)(?:password|passwd|psk|api[_-]?key|access[_-]?token|secret)\s*[=:]\s*["']?[^\s"'${}][^\r\n]*''', content)):
        raise ValueError('Possible embedded credential; not copied: ' + str(path))
    item = metadata(path)
    item['requested_path'] = requested_path
    item['local_relative'] = ('systemd/' + path.name if systemd else path.relative_to(ROOT).as_posix())
    if path.suffix == '.py':
        tree = ast.parse(content)
        item['imports'] = sorted({node.module or '' for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)} |
                                 {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names})
        item['model_references'] = sorted({node.value for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
            and node.value.endswith(('.pt', '.pth', '.onnx', '.caffemodel', '.prototxt'))})
    return item


def main():
    request = json.loads(base64.b64decode(sys.argv[1]))
    if not ROOT.is_dir():
        raise ValueError('Installation directory absent: ' + str(ROOT))
    if request['mode'] == 'inventory':
        return inventory()
    files = [source_file(path) for path in request['sources']]
    manifest = Path(request['manifest']).resolve(strict=True)
    if not inside(manifest, ROOT):
        raise ValueError('Manifest outside installation; inspect location before transfer')
    run = run_manifest(manifest, include_hashes=True)
    if not run['compatible_complete']:
        raise ValueError('Run needs manual inspection: ' + run.get('pending_reason', 'unknown schema'))
    return {'hostname': os.uname().nodename, 'sources': files, 'run': run}


if __name__ == '__main__':
    try:
        print(json.dumps(main(), sort_keys=True))
    except Exception as exc:
        print(json.dumps({'error': str(exc)}))
        sys.exit(1)
