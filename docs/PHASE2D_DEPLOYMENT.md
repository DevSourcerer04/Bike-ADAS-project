# Phase 2D: reversible installed recorder update

**Phase 2D evidence review is complete.** The installed-path capture and sampled
raw/annotated separation pass for run `20261016_051035_715323`; the CP210x shutdown
error recurred and person boxes/labels remain untested. Read the
[final Phase 2D report](PHASE2D_REPORT.md) for frame review, timing, hashes, kernel
comparison and remaining mounted-test work. The commands below record the
procedure used; they are not an instruction to rerun or change the Pi now.

**Deployment is skipped: the reviewed installed files already match the intended
raw-on versions.** See [baseline reconciliation](PHASE2D_BASELINE_RECONCILIATION.md)
for exact hashes, the preserved diff and why no source update is needed. The
failed transaction `20261015_231739_052590` stopped before replacement. The
installed-path test used **test-only** mode:

```powershell
.\scripts\Invoke-Phase2DDeploy.ps1 -TestInstalledOnly
```

Use official supply and keep the bike stationary. This verifies the reviewed
snapshot, uploads management helpers only, and runs the existing installed
`record.sh 60`. It does not start or modify a service or replace installed source.
The installed hardware result is documented in the final report. The update/rollback procedure
below is retained as a reference, **not an instruction to redeploy this Pi**.

Status: **installed source reviewed; stationary capture verified with the
limitations in the final report**. The inspection does not establish who
changed the files. No 10-minute recording, bike
ride, package/model download or push is part of the helper.

## Phase 2C USB timeout investigation

Authoritative inputs are [PHASE2C_BENCH_RESULT](PHASE2C_BENCH_RESULT.md) and the
unchanged originals under `data/raw_bench/20261016_041847_466392/`, including
`bench_evidence.json`, `bench_console.log`, manifest and all four logs. The
recorded Pi file mtimes are in
`outputs/raw_video_bench/transfer/remote_before_copy.json`; before/after transfer
inventories agree. The seven original capture hashes and three diagnostic
hashes were rechecked locally. No capture file was edited.

All times in this table are **2026-10-16 UTC+05:30**, converted from the original
UTC timestamps/recorded Pi filesystem times, not from Windows copy timestamps.

| Artifact | Last logged sample | Pi file last modification |
| --- | --- | --- |
| Camera, 283 records | 04:19:47.576 | 04:19:47.619203 |
| RPLIDAR, 453 scans | 04:19:47.756 | 04:19:47.875203 |
| TFmini, 5751 records | 04:19:47.771 | 04:19:47.771203 |
| MPU6050, 1154 records | 04:19:47.725 | 04:19:47.767203 |
| Annotated AVI, 283 decoded frames | Shared camera stamps | 04:19:47.775203 |
| Raw AVI, 283 decoded frames | Shared camera stamps | 04:19:47.767203 |
| Manifest, finalized all statuses `ok` | `ended_utc` = 04:19:50.837 | 04:19:50.837491 |
| Kernel CP210x request failure | **04:19:52**, seconds precision | Not a capture artifact |
| Runner observation after child exited 0 | 04:19:53.786964 | Separate diagnostic evidence |

The kernel line is:

```text
2026-10-16T04:19:52+05:30 bikepi kernel: cp210x ttyUSB1: failed set request 0x12 status: -110
```

**The saved streams, both complete videos and finalized manifest precede the
reported USB event.** Last sensor records precede the displayed event timestamp
by 4.229–4.424 s; the manifest `ended_utc` precedes it by 1.163 s. The Pi mtime
also places the completed manifest write before the event. All statuses, last
UTC stamps, decoded counts and exit 0 agree, with no observed power flag.

This establishes artifact completion, not complete driver/thread cleanup.
`pi_recorder/main.py:239`–274 closes the LiDAR JSONL context before its finally
block calls `stop`, `stop_motor`, `disconnect`. At lines 623–640, each worker
gets only `join(timeout=3.0)` before final status/manifest writing, without a
check that every worker has terminated. A remaining cleanup operation can thus
outlive the manifest. The console has no timestamped cleanup trace.

Upstream Linux defines request `0x12` as `CP210X_PURGE` and uses it in
`cp210x_close` to clear queues. That makes a purge-on-close problem a plausible
explanation, **an inference rather than a proven call trace**. The exact Pi
driver build from that run was not captured. See the
[upstream driver source](https://github.com/torvalds/linux/blob/master/drivers/usb/serial/cp210x.c).
The coarse kernel timestamp is the logged error time, not the USB operation's
start. Buffering, clock changes, physical/USB causes and complete cleanup state
cannot be resolved from these saved files alone. No USB/capture shutdown logic
is changed in this deployment. The helper attempts to retrieve the older kernel
interval with microsecond display precision if still retained, records the
current kernel version, and uses precise kernel timestamps for the new test.

## Minimal update and unchanged workflow

Only two files are installed:

- `main.py`: the same Phase 2C bench-tested implementation, SHA-256
  `c05f5f5c619c70e40c8a99cb9f8cb2b2bab9b54655dcb2de8ff4ab4265dbb69a`.
- `record.sh`: defaults to both raw and annotated recording, SHA-256
  `c8a92e986d90b142173b32f1586e3e17713ef61dbba6ad3627377ccd06024fba`
  (3031 bytes). `record.sh 60` and `record.sh 600` both pass
  `--save-video --save-raw-video` to the existing venv. Explicit
  `--save-raw-video` still works; `record.sh 60 --no-raw-video` is a foreground
  annotated-only opt-out. Direct `main.py` raw mode remains opt-in.

`run_recording.py`, both service unit copies, the service's existing state,
600-second duration, restart policy, device autodetection and model files stay
unchanged. No daemon reload, unit override, service enable/start/stop or sudo
installation is necessary. The one-line Python wrapper still starts the same
service, which calls the updated launcher. Its original success output lists
the annotated video and four logs; the raw AVI is additionally in the manifest
and verified by this phase's dedicated comparison.

## Interactive deployment and stationary test

Use the official supply, connect all four sensors and **keep the bike stationary**.
Do not start another recorder during the transaction. Run in Windows VS Code
PowerShell:

```powershell
Set-Location -LiteralPath 'A:\adas\bike-adas-integrated'
.\scripts\Invoke-Phase2DDeploy.ps1
```

Type `STATIONARY-OFFICIAL` only when these physical conditions are true. Enter
SSH/SCP passwords at native terminal prompts, never in chat or script arguments.
The helper prints `TRANSACTION_ID=<timestamp>` before connecting. Preserve that
ID; it identifies the immutable candidate/backup transaction on the Pi:

```text
/home/bikepi/bike_adas_phase2d/<transaction_id>/
    candidate/          # two candidate files and two management Python helpers
    backup/             # verified original small source files and service unit
    transaction.json    # baseline, backup hashes/metadata, protected inventories
    bench_evidence.json
    bench_console.log
    <run_id>_sha256.txt
```

The helper refuses reused transaction IDs, symlinks, busy/missing installed
locks, active/unknown service/process state, unavailable power diagnostics,
current power warnings, unexpected installed baseline hashes, candidate
hash/syntax failures and non-bikepi-owned replacement targets. It will not
overwrite unfamiliar source changes. The expected old baseline is the verified
Phase 2A installation; a baseline mismatch requires inspecting the reported
file before changing that expectation.

Under the installed launcher's existing lock, **before the first replacement**,
it copies/hashes `main.py`, `record.sh`, `run_recording.py`, `deploy.prototxt`,
the installation's unit template, `RUNNER_README.md`, `install-service.sh`, and
`/etc/systemd/system/bike-adas.service` into a mode-700 transaction backup.
It verifies every copy and records original modes, uid/gid and mtimes. Weights
are hashed in place and never copied. Prior timestamped run artifacts are
inventoried by name/size/mtime, not rehashed wholesale. Protected small source,
unit and model files are hashed before/after; original recording metadata is
checked for changes. These metadata checks alone are not a full content audit
of every historical recording.

Two atomic replacements retain original ownership/group and permission modes.
Failure during replacement/verification attempts restoration from both verified
backups; the transaction records the failure. The installed lock is released
before the installed launcher takes its own lock for capture. A transaction
lock prevents another helper operation from overlapping deployment/test.
The helper rechecks quiet state; do not manually start the wrapper/service in
the short handoff before the foreground launcher acquires its lock.

The **only test command executed** on the Pi is:

```bash
BIKE_PYTHON=/home/bikepi/bike-venv/bin/python bash /home/bikepi/bike_adas/record.sh 60
```

No temporary service-duration change or 600-second service start is performed.
The files are saved beside the installed `main.py`, using a new timestamp ID.
Allow roughly 65–80 s for capture/cleanup, plus source/model hashing and copying.
Only this foreground child is signalled if it exceeds the runner's bound.
Power/temperature are sampled before/during/after, including five seconds of
post-exit observation for delayed USB errors; interval kernel logs, exit,
service/process state and protected file inventories are preserved.

The helper copies the seven originals, checksum file, diagnostics, transaction
report and original source/unit backups into ignored
`data/installed_bench/<run_id>/` (or `data/deployment_evidence/<transaction_id>/`
if no complete run ID exists). Reports go to ignored
`outputs/phase2d_deploy/<transaction_id>/`. Batch transfers require separate
password prompts for the capture and backup groups. Pi-before/Windows/Pi-after
sizes/hashes are verified. No recordings, weights or generated reports are
staged or committed. If copying fails, resume **without redeploying/recording**:

```powershell
.\scripts\Invoke-Phase2DDeploy.ps1 -CollectOnly -TransactionId '<transaction_id>'
```

If capture/test fails, preserve everything. Deployed source is retained for
diagnosis unless a replacement failed and automatic restoration succeeded.
Use explicit rollback below; do not start a normal run on a failed/pending test.
An SSH interruption may leave incomplete diagnostics: collection will require
an idle recorder and reports missing/unfinalized evidence without claiming pass.

## Verification after the helper returns

```powershell
python -B scripts/Inspect-RawVideoBench.py --run-dir data/installed_bench/<run_id> --pi-hashes data/installed_bench/<run_id>/<run_id>_sha256.txt
```

The checker compares the original Pi/Windows hashes, contiguous camera indices,
both attempt counters, both decoded/header/chunk frame counts and 640×480 (or
the actual logged) dimensions. It inspects all four nonempty logs, actual fields,
timestamp spans/rates/order, invalid values and final statuses/last timestamps.
Expected camera rate is about 5 Hz and count roughly 300, **not exactly 300**.
TFmini invalid/null readings remain invalid. Phase 2D additionally requires
the protected-file audit and stationary confirmation. It reports power warning
bits, new versus old history and kernel access failures. One-second samples
do not exclude shorter power transients.

The test-only helper finished for transaction `20261015_234009_322527` and its
first/middle/last visual and full kernel review are complete in
[PHASE2D_REPORT](PHASE2D_REPORT.md). Machine success alone was not used to assert
a visual pass or absence of USB faults.

## Explicit rollback

Keep the backup directory. Do not reinstall the service or copy old recordings
over new ones. With no recorder active, run from Windows:

```powershell
.\scripts\Invoke-Phase2DDeploy.ps1 -Rollback -TransactionId '<transaction_id>'
```

The helper takes the installed lock and checks quiet state and **every backup
hash** before writing. Both current targets must still match either this
transaction's candidate or original backup; unrelated drift stops rollback.
It atomically restores only the two original source files, their modes and
ownership/group, and verifies restored hashes. The restored contents match the
original installation; rollback gives the files new mtimes. Units, models,
recordings, backup evidence and service state are not changed; no service is
started. A rollback report is saved locally under the transaction output folder.
If a verification fails, retain the exact error and inspect the backup rather
than bypassing its checks. No cleanup deletes the candidate, backup or capture.

## Normal 10-minute command (only after the installed test passes)

In a **Pi terminal**, the existing one-line workflow remains:

```bash
python3 /home/bikepi/bike_adas/run_recording.py
```

It prompts for the existing sudo authorization if needed and starts the installed
600-second service. Both `<run_id>_raw.avi` and `<run_id>_annotated.avi`, four logs
and finalized manifest will be saved under `/home/bikepi/bike_adas`. The wrapper
uses system Python only for service orchestration; the recorder itself still
uses `/home/bikepi/bike-venv/bin/python` through `record.sh`. This command is
provided for later use; it is **not run by Phase 2D's deployment/test helper**.

## Local checks and current status

Seven new focused tests cover the loaded service's effective 600-second command,
launcher raw defaults/opt-out, verified backup plus
explicit rollback, failure of the second replacement restoring both originals,
tampered candidate/backup refusal, and required Phase 2D stationary/protected
checks. They mock only the Linux replacement/lock and hardware/system commands;
transaction files/hashes and backup logic are exercised in ignored temporary
directories. The later inspection/test-only additions bring the prior completed
local suite to **32** recorder/comparison/deployment tests and **eight** bridge
tests pass locally, along with Python/Bash syntax, PowerShell AST parsing and
`git diff --check`. New capture, backup and output paths are ignored by Git;
the Git staging area is empty. The installed hardware evidence is now reviewed
separately in the final report; this documentation review did not rerun capture.

Current status: **no deployment needed; installed capture review complete;
USB shutdown issue open; positive person detection not exercised**.
Source, scripts and curated reports are recorded in the local Phase 2D commit.
No remote or push is created.
