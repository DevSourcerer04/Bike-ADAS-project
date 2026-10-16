# Phase 2D baseline mismatch: resolved; skip deployment

The subsequent installed-path capture is reviewed in the
[final Phase 2D report](PHASE2D_REPORT.md): 297 matching frames and completed
sensor logs, with repeated USB shutdown timeout and no positive person trial.
The command examples below preserve the test procedure, not a request to repeat
the capture or change the Pi.

Transaction: `20261015_231739_052590`.
Reported error: `Installed baseline drift; refusing overwrite: main.py`.

## Reviewed inspection and decision

The saved inspection `inspection_20261015_232844_682500` was reviewed, including
every transferred file's byte count and SHA-256, `comparison.json`, and the
complete `source_differences.diff`. Evidence remains unchanged under ignored
`outputs/phase2d_deploy/20261015_231739_052590/inspection_20261015_232844_682500/`.

| Installed file | Bytes | Reviewed SHA-256 | Finding |
| --- | ---: | --- | --- |
| `main.py` | 27920 | `c05f5f5c619c70e40c8a99cb9f8cb2b2bab9b54655dcb2de8ff4ab4265dbb69a` | Exact Phase 2C raw-video implementation |
| `record.sh` | 3031 | `c8a92e986d90b142173b32f1586e3e17713ef61dbba6ad3627377ccd06024fba` | Exact intended Phase 2D launcher, raw on by default |
| `run_recording.py` | 5196 | `8b794bed88d855b1edfa303a20bf64595de078c7807ef6e265c5ff260782813a` | Unchanged from Phase 2A |
| Both service unit copies | 349 each | `ba2039630bb49a7f07d80e77a7b6eba7494d25115dec5e60c55829e42a1ce049` | Unchanged from Phase 2A |

`deploy.prototxt`, `RUNNER_README.md` and `install-service.sh` also match Phase
2A. All seven installed source/config files and the actual unit match the
reviewed local copies. These are genuine code differences from the historical
baseline, not CRLF/BOM-only differences or a broken hash function.

The critical launcher differences from Phase 2A are:

```bash
raw_video_args=(--save-raw-video)
if [[ "${2:-}" == "--no-raw-video" ]]; then
    raw_video_args=()
fi
```

These lines were absent from Phase 2A; the exact unified diff is preserved in
`source_differences.diff`. The actual launch now retains
`--save-video` and adds `"${raw_video_args[@]}"`. Duration still defaults to
600 s. `--save-raw-video` is accepted explicitly and `--no-raw-video` opts out.
`main.py` supplies both writer checks, same-capture raw-before-overlays writes,
raw CLI validation, cleanup, raw filename and both attempt counters, exactly as
reviewed/tested in Phase 2C.

The unchanged chain is:

```text
python3 /home/bikepi/bike_adas/run_recording.py
    -> starts bike-adas.service
    -> /bin/bash /home/bikepi/bike_adas/record.sh 600
    -> existing venv main.py --seconds 600 --save-video --save-raw-video ...
```

At inspection the service was inactive, MainPID 0, disabled, and had no drop-ins.
The old expected baseline is historically correct; it no longer describes the
installed `main.py`/`record.sh`. **The installed code already provides the
intended workflow. No installation/reconciliation of recorder source is needed.**
Preserve both installed versions; the separate installed-path hardware test is
still required. No claim is made about who changed them, how, or why.

The failed transaction's staged management code is byte-identical to the local
helper reviewed at that time. Its inventory contains only `.operation.lock` and
`candidate/`; no backup directory, transaction state, bench evidence or console
log exists. Together with the verified guard-before-replacement code path, this
shows the refused attempt did not replace installed source or change a service.
It created staging/lock artifacts outside the installation. This does not
attribute the installed changes to any person or earlier action.

## Test-only command used to verify the installed files unchanged

On official supply, with all four sensors connected and the bike stationary,
run in Windows PowerShell:

```powershell
Set-Location -LiteralPath 'A:\adas\bike-adas-integrated'
.\scripts\Invoke-Phase2DDeploy.ps1 -TestInstalledOnly
```

Enter `STATIONARY-OFFICIAL` at the physical-condition prompt, then passwords at
native SSH/SCP prompts only. Save the **new** transaction ID. Do not reuse the
failed transaction or start another recorder. This mode verifies eight exact
reviewed source/unit hashes from the saved snapshot, then checks them again on
the Pi. Any further change stops the test for review. It uploads only two
management helpers into a fresh separate transaction, never recorder source.
No deployment/replacement, backup/restore, service control, model change or
10-minute service run occurs. The deployment guard itself is unchanged.

It runs exactly:

```bash
BIKE_PYTHON=/home/bikepi/bike-venv/bin/python bash /home/bikepi/bike_adas/record.sh 60
```

This deliberately relies on the installed launcher's raw-on default. The runner
captures source/unit/model hashes, existing recording metadata, quiet state,
power/temperature and precise kernel diagnostics before/after, with five seconds
of post-exit observation for the USB issue. Existing source is protected during
the test; only new capture files, normal runtime lock activity and separate
diagnostics are expected. Models and prior captures are not copied or rewritten.

Originals and diagnostics copy back into ignored `data/installed_bench/<run_id>/`;
reports are in `outputs/phase2d_deploy/<new_transaction_id>/` and
`outputs/raw_video_bench/<run_id>/`. The existing checker decodes/counts both
videos, checks camera indices/dimensions and all four logs/manifest/status/power,
and exports first/middle/last frame pairs. These checks and manual visual/kernel
review are now complete for transaction `20261015_234009_322527`; see the final
report. Capture success does not resolve the recurring USB shutdown issue or
exercise person boxes/labels.

If copy-back is interrupted, resume collection only:

```powershell
.\scripts\Invoke-Phase2DDeploy.ps1 -CollectOnly -TransactionId '<new_transaction_id>'
```

Rollback is inapplicable to test-only transactions because they change no source;
the helper explicitly refuses it. Three regression tests cover test-only routing
without deployment, preservation/no backup, and refusal of post-inspection drift.
An offline PowerShell flow also verifies that only management helpers enter SCP
and the request is `test_installed`; its SSH/SCP calls were mocked, not executed.

## What is verified locally

The expected `main.py` SHA-256 is
`bca0a6e7472332e08ed13048768e4786bd4c5838c97357abd332da1fa12ade3e`.
It agrees byte-for-byte across:

- The hash table in [PI_CAPTURE_EVIDENCE.md](PI_CAPTURE_EVIDENCE.md), 25270 bytes.
- The original `outputs/pi_capture_transfer/remote_before.json` Pi inventory.
- The preserved Git blob `6ebc6f1:pi_recorder/main.py`, independently rehashed.
- The current local deployment helper's literal `BASELINE['main.py']`.

The other four expected deployment hashes likewise match the provenance table
and verified Git bytes. **There is no evidence that the local expected hash is
wrong.** The staged Pi helper and installed current source must be read before
deciding whether they differ from these local files.

The local check is a raw byte SHA-256, with no line-ending normalization:

```python
for name, digest in BASELINE.items():
    if support.sha(regular(INSTALLED / name)) != digest:
        raise RuntimeError('Installed baseline drift; refusing overwrite: ' + name)
```

`support.sha` opens the file as `rb`, hashes every block, and returns hexadecimal
SHA-256. This exception occurs **before** `backup.mkdir`, transaction creation,
`replace_source`, and the stationary capture. No service-control operation is
present in this code path. That supports a refusal without installed writes,
**conditional on the Pi's staged management code being the same code**.
The candidate directory and its `.operation.lock` can have been created before
the check; those are separate from the installed source and service.

The earlier Phase 2C inspection showed the original installed bytes. The newer
inspection above establishes the subsequently observed bytes; neither attributes
the intervening change. The procedure below records the read-only acquisition.

## Read-only evidence acquisition

Run this exact command in Windows VS Code PowerShell:

```powershell
Set-Location -LiteralPath 'A:\adas\bike-adas-integrated'
.\scripts\Invoke-Phase2DDeploy.ps1 -InspectOnly -TransactionId '20261015_231739_052590'
```

Enter the password only at the native SSH prompt. This mode streams the local
`Inspect-Phase2DBaseline.py` over SSH stdin to `python3 -B -`. It does **not**
execute/import the staged deployment helper. On the Pi it only reads the fixed
small source/configuration files, candidate management code, transaction state
files and directory inventory, and calls `systemctl show`. It does not acquire
locks, stage files, create backups, start a recorder, deploy, roll back or
change service state. It does not read/copy weights, environments or recordings.

The exact small-file bytes return in a JSON snapshot; local SHA-256/size checks
verify each. A fresh ignored directory preserves every inspection:

```text
outputs/phase2d_deploy/20261015_231739_052590/inspection_<UTC timestamp>/
    snapshot.json
    comparison.json
    source_differences.diff
```

The comparison checks the installed source and actual systemd unit against the
verified Git snapshot; parses staged/local `BASELINE` with AST literal evaluation;
and compares the staged deployment/hash implementations to their local code.
It reports actual versus expected hashes, source/unit identities, file metadata,
current loaded service configuration and presence of backup/transaction/test
artifacts. Unified diffs show actual code edits; CRLF/BOM-only byte changes are
identified separately from logical line changes. Raw snapshots are never staged
or copied back to the Pi. A comparison report does not authorize deployment.

## Original guard and reconciliation policy

The initial diagnostic change added an **inspection-only** branch. The new
test-only route above is separate from deployment. Historical expected hashes
and the refusal guard have not been changed. Five diagnostic tests check
provenance/Git/hash agreement, read-only operation on a fixture, snapshot hash
validation, logical/CRLF differences and preservation of an unreviewed source edit.

The review rules applied were:

- If installed bytes equal the original baseline, investigate the exact staged
  constants/hash implementation and correct only an established helper defect.
- If installed bytes equal the known Phase 2C implementation or contain useful
  Pi changes, preserve that version, review the full diff, and reconcile the
  candidate before recording its exact approved predecessor hash. A known hash
  identifies bytes, not who deployed them or their legitimacy by itself.
- If only formatting changed, document the byte difference explicitly. Do not
  bypass the raw byte guard by silently normalizing the installed file.
- Use the actual staged code/error order and transaction artifacts to determine
  whether this attempt could have reached replacement. A current snapshot cannot
  prove that no unrelated external edit occurred at the same time.

Deployment is skipped because installed bytes already match the intended
versions. Preserve the failed transaction and installed source. **Do not rerun
deployment or rollback to manufacture a historical hash.** Use the test-only
command at the top of this document. The reviewed Phase 2D source/scripts and
curated reports are recorded in a local commit; no push was performed.
