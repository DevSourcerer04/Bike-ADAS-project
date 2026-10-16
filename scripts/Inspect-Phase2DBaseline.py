"""Read-only Pi snapshot over stdin SSH; local hash/diff reconciliation.

Remote mode opens only fixed small source/state files and calls systemctl show.
It never imports the staged deployment code, acquires a lock, or writes on Pi.
"""
import argparse
import ast
import base64
from datetime import datetime, timezone
import difflib
import hashlib
import json
from pathlib import Path
import re
import subprocess

SOURCE_NAMES = ('main.py', 'record.sh', 'run_recording.py', 'deploy.prototxt',
                'bike-adas.service', 'RUNNER_README.md', 'install-service.sh')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def literal_baseline(data):
    tree = ast.parse(data.decode('utf-8-sig'))
    values = [ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
              and any(isinstance(t, ast.Name) and t.id == 'BASELINE' for t in n.targets)]
    if len(values) != 1 or not isinstance(values[0], dict):
        raise ValueError('Expected one literal BASELINE dictionary')
    return values[0]


def snapshot_file(path):
    if not path.exists() and not path.is_symlink():
        return {'path': str(path), 'exists': False}
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024 * 1024:
        return {'path': str(path), 'exists': True, 'error': 'Not a small regular file; not read'}
    before = path.stat()
    data = path.read_bytes()
    after = path.stat()
    return {'path': str(path), 'exists': True, 'bytes': len(data), 'sha256': sha(data),
            'mtime_ns': after.st_mtime_ns, 'mode': oct(after.st_mode & 0o7777),
            'uid': after.st_uid, 'gid': after.st_gid,
            'stable_during_read': before.st_mtime_ns == after.st_mtime_ns and before.st_size == len(data) == after.st_size,
            'base64': base64.b64encode(data).decode('ascii')}


def remote_snapshot(transaction_id):
    if not re.fullmatch(r'\d{8}_\d{6}_\d{6}', transaction_id):
        raise ValueError('Invalid transaction ID')
    installed = Path('/home/bikepi/bike_adas')
    root = Path('/home/bikepi/bike_adas_phase2d') / transaction_id
    if installed.resolve() != installed or root.resolve() != root:
        raise ValueError('Refusing installed/transaction directory symlink')
    paths = {str(installed/n): installed/n for n in SOURCE_NAMES}
    unit = Path('/etc/systemd/system/bike-adas.service')
    paths[str(unit)] = unit
    for name in ('main.py', 'record.sh', 'pi_phase2d_deploy.py', 'pi_phase2c_bench.py'):
        paths[str(root/'candidate'/name)] = root/'candidate'/name
    for name in ('transaction.json', 'bench_evidence.json', 'bench_console.log'):
        paths[str(root/name)] = root/name
    service = subprocess.run(['systemctl', 'show', 'bike-adas.service', '--no-pager',
                              '-p', 'ActiveState', '-p', 'MainPID', '-p', 'ExecStart',
                              '-p', 'FragmentPath', '-p', 'UnitFileState', '-p', 'DropInPaths'],
                             capture_output=True, text=True, timeout=15)
    inventory = []
    if root.is_dir():
        for path in sorted(root.iterdir()):
            inventory.append({'name': path.name, 'symlink': path.is_symlink(),
                              'directory': path.is_dir()})
    return {'schema_version': 1, 'transaction_id': transaction_id,
            'observed_utc': datetime.now(timezone.utc).isoformat(),
            'remote_operations': 'Read fixed small files; systemctl show only. No locks, staging, deployment, rollback or capture.',
            'service': {'returncode': service.returncode, 'stdout': service.stdout, 'stderr': service.stderr},
            'transaction_inventory': inventory,
            'files': {name: snapshot_file(path) for name, path in paths.items()}}


def decode_snapshot(entry):
    if not entry.get('exists') or 'error' in entry or not entry.get('stable_during_read'):
        raise ValueError('Missing, unreadable or unstable snapshot: ' + entry['path'])
    data = base64.b64decode(entry['base64'], validate=True)
    if len(data) != entry['bytes'] or sha(data) != entry['sha256']:
        raise ValueError('Transferred snapshot hash/size mismatch: ' + entry['path'])
    return data


def text_diff(before, after, old_name, new_name):
    # Show logical edits separately from CRLF/BOM-only byte changes.
    a = before.decode('utf-8-sig').splitlines()
    b = after.decode('utf-8-sig').splitlines()
    return '\n'.join(difflib.unified_diff(a, b, fromfile=old_name, tofile=new_name, lineterm='')) + '\n'


def compare_local(report_path):
    repo = Path(__file__).resolve().parents[1]
    report_path = report_path.resolve()
    if not report_path.is_relative_to((repo/'outputs').resolve()):
        raise ValueError('Local snapshot/report must be under ignored outputs/')
    snapshot = json.loads(report_path.read_text(encoding='utf-8-sig'))
    transaction_id = snapshot['transaction_id']
    if not re.fullmatch(r'\d{8}_\d{6}_\d{6}', transaction_id):
        raise ValueError('Invalid snapshot transaction ID')
    baseline = literal_baseline((repo/'scripts/pi_phase2d_deploy.py').read_bytes())
    evidence = (repo/'docs/PI_CAPTURE_EVIDENCE.md').read_text(encoding='utf-8')
    documented = dict(re.findall(r'\| `pi_recorder/([^`]+)` \| \d+ \| `([0-9a-f]{64})` \|', evidence))
    installed = '/home/bikepi/bike_adas/'
    staged = f'/home/bikepi/bike_adas_phase2d/{transaction_id}/candidate/'
    files = snapshot['files']
    staged_helper = decode_snapshot(files[staged+'pi_phase2d_deploy.py'])
    staged_baseline = literal_baseline(staged_helper)
    comparisons = {}
    diffs = []
    for name in SOURCE_NAMES:
        original = subprocess.check_output(['git', '-C', str(repo), 'show', '6ebc6f1:pi_recorder/'+name])
        if documented.get(name) != sha(original):
            raise ValueError('Provenance doc/Git snapshot mismatch: ' + name)
        current = decode_snapshot(files[installed+name])
        entry = {'verified_baseline_sha256': sha(original), 'installed_sha256': sha(current),
                 'local_expected_sha256': baseline.get(name), 'staged_expected_sha256': staged_baseline.get(name),
                 'matches_verified_baseline': current == original,
                 'installed_crlf': current.count(b'\r\n'), 'baseline_crlf': original.count(b'\r\n'),
                 'logical_text_equal': current.decode('utf-8-sig').splitlines() == original.decode('utf-8-sig').splitlines()}
        comparisons[name] = entry
        if current != original:
            diffs.append(text_diff(original,current,'verified-6ebc6f1/'+name,'installed/'+name))
    staged_code = {}
    for remote, local in [(staged+'pi_phase2d_deploy.py',repo/'scripts/pi_phase2d_deploy.py'),
                          (staged+'pi_phase2c_bench.py',repo/'scripts/pi_phase2c_bench.py')]:
        actual = decode_snapshot(files[remote])
        expected = local.read_bytes()
        staged_code[local.name] = {'local_sha256':sha(expected), 'staged_sha256':sha(actual), 'identical_bytes':actual==expected}
        if actual != expected:
            diffs.append(text_diff(expected,actual,'local/'+local.name,'staged/'+local.name))
    actual_unit = decode_snapshot(files['/etc/systemd/system/bike-adas.service'])
    verified_unit = subprocess.check_output(['git','-C',str(repo),'show','6ebc6f1:pi_recorder/systemd/bike-adas.service'])
    if actual_unit != verified_unit:
        diffs.append(text_diff(verified_unit,actual_unit,'verified-systemd-unit','installed-systemd-unit'))
    main = decode_snapshot(files[installed+'main.py'])
    candidate = (repo/'pi_recorder/main.py').read_bytes()
    history_match = ('verified Phase 2A source' if comparisons['main.py']['matches_verified_baseline'] else
                     'exact local Phase 2C raw-video implementation' if main == candidate else
                     'unreviewed bytes: inspect code/formatting diff; preserve the installed file')
    result = {'transaction_id': transaction_id, 'comparisons': comparisons,
              'local_expected_hashes_match_provenance': all(baseline[n] == documented[n] for n in baseline),
              'staged_expected_hashes_match_provenance': all(staged_baseline.get(n) == documented[n] for n in baseline),
              'installed_systemd_unit_matches_baseline': actual_unit == verified_unit,
              'installed_main_identity': history_match,
              'staged_management_code': staged_code,
              'transaction_state_files': {n: files[f'/home/bikepi/bike_adas_phase2d/{transaction_id}/'+n]['exists']
                                           for n in ('transaction.json','bench_evidence.json','bench_console.log')},
              'transaction_inventory': snapshot['transaction_inventory'], 'service': snapshot['service'],
              'deployment_authorized_by_this_report': False,
              'limitation': 'Snapshot identifies bytes, not who changed them or legitimacy. Code-path review and original pre-attempt state are needed to attribute changes.'}
    output = report_path.parent
    for name in ('comparison.json','source_differences.diff'):
        target = output/name
        if target.is_symlink() or target.exists():
            raise ValueError('Refusing overwrite of prior inspection: ' + str(target))
        if subprocess.run(['git','-C',str(repo),'check-ignore','-q','--no-index',str(target)]).returncode:
            raise ValueError('Inspection output is not ignored')
    (output/'comparison.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    (output/'source_differences.diff').write_text(''.join(diffs) or 'No logical source differences. See hashes/line endings in comparison.json.\n',encoding='utf-8')
    print(json.dumps(result,indent=2))
    print('Exact source differences saved to ' + str(output/'source_differences.diff'))
    print('Inspection only. No deployment, rollback or capture was executed.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--remote', metavar='TRANSACTION_ID')
    group.add_argument('--report', type=Path)
    args = parser.parse_args()
    try:
        if args.remote:
            print(json.dumps(remote_snapshot(args.remote),allow_nan=False))
        else:
            compare_local(args.report)
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        parser.exit(2,f'error: {exc}\n')
