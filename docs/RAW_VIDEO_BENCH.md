# Phase 2C: local raw-video candidate and 60-second Pi bench

**Isolated Pi bench passed on 2026-10-16** for run `20261016_041847_466392`.
See [PHASE2C_BENCH_RESULT](PHASE2C_BENCH_RESULT.md) for hashes, 283 matching
frames, visual review, power evidence and the non-power USB shutdown observation.
The installed `/home/bikepi/bike_adas` files and service are unchanged; testing
used only the separate staging folder. These instructions record the procedure.
Staging now contains preserved evidence; do not rerun into it or delete it to
bypass guards.

## Interactive helper (recommended)

The recorder diff has been reviewed locally. The tested Windows VS Code
**PowerShell** command was:

```powershell
Set-Location -LiteralPath 'A:\adas\bike-adas-integrated'
.\scripts\Invoke-Phase2CBench.ps1
```

Connect the **official Raspberry Pi power supply**, camera, RPLIDAR, TFmini and
MPU6050 first. Keep the bike stationary and give the camera a visible scene;
briefly stand in view if practical so detection boxes can also be compared.
At the helper's physical-supply prompt, enter `OFFICIAL` only if that is true.
This is a physical confirmation by the operator; SSH cannot identify the supply.
Enter the SSH/SCP password **only at native terminal password prompts**. Expect
several prompts. No password is read, saved or passed by the helper.

The helper streams `scripts/pi_phase2c_bench.py` to `python3 -B -` over SSH. It:

- Checks `ActiveState=inactive`, `MainPID=0`, readable process command lines,
  and `/dev/serial/by-id` before staging, then checks again immediately before
  capture. Any `main.py`, `record.sh` or `run_recording.py` process is treated
  conservatively as a recorder conflict. Unknown/unreadable process lists stop
  the test. It never stops somebody else's process or controls a service.
- Creates only `/home/bikepi/bike_adas_phase2c_review`. Transfers exactly the
  candidate `main.py`, `record.sh`, and `deploy.prototxt`; existing identical
  sources are reused, different sources or prior bench artifacts stop staging.
  Verifies their SHA-256 hashes before launch. References the **existing** model
  via a symlink inside staging and uses `/home/bikepi/bike-venv/bin/python`.
- Opens the existing installed `.recording.lock` **read only** and holds its
  advisory lock throughout capture, blocking cooperating installed launchers.
  If the lock is missing/busy, it stops. A direct `python main.py` launch bypasses
  that lock: do not start another recorder during the bench. It creates its own
  separate staging lock and never edits the installed lock, scripts or unit.
- Checks `vcgencmd get_throttled` before opening devices, refuses unavailable
  diagnostics/current warning bits, then polls mask/temperature about once a
  second during the bounded 60-second capture and once after. Captures kernel
  logs for the bench interval with read-only `journalctl -k --since @<epoch>`.
  Saves `bench_evidence.json` and `bench_console.log` beside the test recording.
  Kernel permission failures are reported as pending checks, not clean power.
- Records installed-source/unit hashes and metadata before/after. Hashes the
  seven original artifacts after the isolated child exits, then copies them,
  checksums and diagnostics to ignored `data/raw_bench/<new_run_id>/`. Verifies
  Pi/Windows hashes and that remote artifacts stayed unchanged through transfer.
  Failed captures/diagnostics are preserved; no automatic retry or deletion.
- Runs the comparison command below and exports unaltered decoded first/middle/
  last raw and annotated PNGs to ignored `outputs/raw_video_bench/<run_id>/`
  for visual review. It never stages, commits, pushes or deploys anything.

If authentication or transfer fails, retain the exact terminal error. If the
capture completed but copy-back was interrupted, resume **without another capture**:

```powershell
.\scripts\Invoke-Phase2CBench.ps1 -CollectOnly
```

Collection refuses active/unfinalized recordings. An interrupted remote runner
may leave an initial evidence file without `ended_utc`; preserve the staging
folder and have it inspected before retrying. If a failure happens before any
manifest is created, finalized diagnostics are still copied and the missing
seven artifacts are explicitly reported.

After the helper finishes, tell Codex **"bench finished"** (or provide the exact
error). Codex can then inspect the local report and preview images, document the
actual result, and make the local Phase 2C commit **only after the bench passes**.
The installed recorder and service remain unchanged.

## Power evidence and pass criteria

The [official Raspberry Pi get_throttled documentation](https://www.raspberrypi.com/documentation/computers/os.html#get_throttled)
defines current warning bits 0–3 and historical bits 16–19. The checker reports
pre-existing history separately from newly set history. For example, an unchanged
`0x50000` reports earlier undervoltage/throttling, not proof that it occurred
during this bench. Pre-existing set bits can hide another brief occurrence;
one-second polling also cannot prove uninterrupted power between polls. Preserve
the complete samples and kernel output and describe these limits in the result.
No firmware flags are cleared and no reboot or service change is performed.

A complete bench needs recorder exit 0; finalized manifest with all four statuses
`ok`; nonempty, well-formed, ordered sensor logs; matching attempts, camera log,
decoded raw and annotated counts/dimensions; unchanged original hashes; official
supply confirmation; no observed current/new power warning or kernel warning;
readable interval kernel diagnostics; unchanged installed files; and visual
confirmation that corresponding raw frames have no recorder boxes/status text.
Report rates, gaps and invalid readings even if the recorder returned success.

`comparison.json` distinguishes `machine_checks_passed` (original video/log
checks) from `bench_checks_passed_except_visual_review` (also includes runner,
power and installation checks). A standalone check without runner diagnostics
can pass file checks but cannot certify a bench. When diagnostics are present,
power/runner failures also produce a nonzero checker exit. Visual review always
starts pending; preview generation is not a visual verdict.

## Candidate behavior

`main.py --save-video --save-raw-video` writes `<run_id>_raw.avi` alongside the
existing `<run_id>_annotated.avi`. `record.sh 60 --save-raw-video` forwards the
opt-in flag; its existing zero/one-duration invocation keeps raw mode off.
Direct raw mode requires annotated recording and an enabled camera. The existing
service command remains `record.sh 600`, so the new flag is not enabled by default.

Each iteration reads the camera **once** and calls the capture-stamp function
**once**. Raw pixels are written synchronously before `detect_people` draws boxes
in place and before status text is drawn. The annotated writer and camera JSONL
then use that same capture, original frame index and timestamp. Camera JSONL
fields and browser annotation behavior are unchanged. Both videos' ordinal frame
0 corresponds to camera `frame_index=1` on a healthy complete run. AVI does not
embed that capture timestamp; the shared JSONL supplies the association.

"Raw" here means unannotated camera frames encoded as **MJPG AVI**, not Bayer
sensor RAW, lossless pixels, or calibrated metric depth. Independent lossy JPEG
encoding means corresponding raw/annotated frames are not expected to be
byte-identical or pixel-identical outside every overlay boundary.

Manifest additions (finalized at shutdown):

| Key | Meaning |
| --- | --- |
| `settings.save_raw_video` | False by default; true only with the new flag |
| `raw_video` | Original raw AVI basename, or null when off |
| `raw_video_attempted_frames` | Number of raw `write()` calls attempted; zero when off |
| `video_attempted_frames` | Number of annotated `write()` calls attempted |

Existing `video`, `files`, timestamps, final statuses and sensor logs remain.
The initial manifest contains zero counters; inspect them after graceful
finalization, not as live progress indicators. A counter increments immediately
before `write()`, including a call that raises. OpenCV can also silently fail
after startup: **attempt counts are not successfully encoded/decoded counts**.
A crash, detection/write exception or power loss can leave an extra raw frame,
missing camera record, partial AVI or stale manifest; comparison must detect it.

Raw mode validates both writers on the first captured frame before attempting
either write. Startup errors identify **raw or annotated**, path, MJPG, requested
FPS and actual dimensions; `isOpened()==false` and constructor exceptions both
fail clearly. For example:

```text
camera ERROR: Cannot start raw video writer: ..._raw.avi (MJPG, 5 FPS, 640x480): isOpened() returned false
```

Failed writers are released. Worker error state is retained in
`final_status.camera.error`; the existing `--stop-on-sensor-error` policy checks
enabled-sensor health after the 15-second startup grace period, then the run
finalizes with a nonzero status. Normal raw-off operation retains its original
annotated-writer opening order after the first JSONL record. Writer failures now
have clearer diagnostics in either mode.

## Local checks completed

```powershell
python -B -m unittest discover -s tests -p test_pi_raw_video.py -v
python -B -m unittest discover -s bridge -p test_build_session_index.py -v
& 'C:\Program Files\Git\bin\bash.exe' -n pi_recorder/record.sh
```

Python syntax parsing and Bash syntax checks pass. Twelve local tests
use fake camera/codecs and isolated ignored temporary files; no Pi connection,
model, real sensor or real OpenCV installation is used. Tests check raw pixels
before mutation, one capture/stamp, default output against the original verified
recorder from commit `6ebc6f1`, preview/log behavior without video, raw CLI guards,
writer-constructor/open/write failures, cleanup, manifest counters and launcher
legacy/opt-in argument handling. The bridge's eight focused tests also pass.
These tests do not prove real codec availability, SD-card throughput, CPU load
or sensor health; the bench below remains required. The comparison-checker test
decodes two-frame synthetic MJPG inputs, preserves an invalid TFmini reading,
and rejects a changed original hash. Five additional helper tests cover active
service refusal, staging hash/symlink refusal, unfinalized collection refusal,
failed-launch diagnostic preservation and old versus new power warnings. Run
all 17 with `python -B -m unittest discover -s tests -v`. PowerShell helper syntax
is checked locally using its AST parser. These do not substitute for a Pi bench.

## Future staging (Windows PowerShell, after candidate review)

Use a **new** side-by-side folder. These commands refuse an existing destination;
they do not overwrite the installed recorder or install/enable/restart a service.
Enter SSH/SCP passwords at terminal prompts only.

```powershell
Set-Location -LiteralPath 'A:\adas\bike-adas-integrated'
$piTarget = 'bikepi@10.119.93.159'
$piStage = '/home/bikepi/bike_adas_phase2c_review'
$sshOptions = @('-o','StrictHostKeyChecking=yes','-o','UserKnownHostsFile=A:/adas/bike-adas-integrated/.git/pi_known_hosts')
ssh @sshOptions $piTarget "test ! -e $piStage && mkdir -- $piStage"
if ($LASTEXITCODE -ne 0) { throw 'Staging folder exists or SSH failed; inspect before continuing.' }
scp @sshOptions -p .\pi_recorder\main.py .\pi_recorder\record.sh .\pi_recorder\deploy.prototxt "${piTarget}:$piStage/"
if ($LASTEXITCODE -ne 0) { throw 'Candidate source transfer failed.' }
ssh @sshOptions $piTarget "test -f /home/bikepi/bike_adas/mobilenet_iter_73000.caffemodel && ln -s /home/bikepi/bike_adas/mobilenet_iter_73000.caffemodel $piStage/mobilenet_iter_73000.caffemodel && sha256sum $piStage/main.py $piStage/record.sh $piStage/deploy.prototxt"
if ($LASTEXITCODE -ne 0) { throw 'Existing weight reference or source hashing failed.' }
Get-FileHash -Algorithm SHA256 .\pi_recorder\main.py,.\pi_recorder\record.sh,.\pi_recorder\deploy.prototxt
```

Compare the three Pi source hashes with Windows before running. The weight is a
symlink **in the staging directory** to the already present model; it is not
downloaded, copied into Git or modified. Use the existing interpreter/environment.
If this model or environment is absent, stop and record the missing prerequisite.

## Exact 60-second bench command (Pi Bash terminal, not PowerShell)

Log in to `bikepi@10.119.93.159`, then check read-only status and port identities:

```bash
systemctl show bike-adas.service --property=ActiveState --property=MainPID --no-pager
ls -l /dev/serial/by-id/
test "$(systemctl show bike-adas.service --property=ActiveState --value)" = inactive || { echo 'Wait for the installed capture to finish; do not stop or restart it.'; exit 1; }
```

Also ensure no foreground recorder is using the devices. The staging launcher's
lock is in its own folder, so it does not exclude a later service/manual start
in the installed folder. Run the bench in a quiet period without another start.
Keep the installed service/configuration untouched. The prior recording used
RPLIDAR `/dev/ttyUSB1` and TFmini `/dev/ttyUSB0`; verify current adapter identities
instead of assuming those numbers remain stable. The launcher prints its resolved
ports and detects USB IDs with the original fallback logic.

**Bench invocation:**

```bash
BIKE_PYTHON=/home/bikepi/bike-venv/bin/python bash /home/bikepi/bike_adas_phase2c_review/record.sh 60 --save-raw-video
bench_status=$?
test "$bench_status" -eq 0 || { echo "Bench failed, exit $bench_status; inspect its manifest/error output."; exit 1; }
```

The raw and annotated videos, four JSONL logs, and manifest are written beside
the staged `main.py`. Allow the bounded run to end and release both writers.
Do not use the installed `run_recording.py` or start the service for this bench.

After successful completion, hash the seven original artifacts in staging:

```bash
cd /home/bikepi/bike_adas_phase2c_review
manifests=(*_run_info.json)
test "${#manifests[@]}" -eq 1 && test -f "${manifests[0]}" || { echo 'Expected exactly one new manifest; inspect before choosing a run.'; exit 1; }
run_id=${manifests[0]%_run_info.json}
sha256sum -- "${run_id}_run_info.json" "${run_id}_camera.jsonl" "${run_id}_rplidar.jsonl" "${run_id}_tfmini.jsonl" "${run_id}_mpu6050.jsonl" "${run_id}_annotated.avi" "${run_id}_raw.avi" > "${run_id}_sha256.txt"
test "$?" -eq 0 || { echo 'Missing artifact; do not treat this run as complete.'; exit 1; }
printf 'RUN_ID=%s\n' "$run_id"
```

## Future copy-back and comparison (Windows PowerShell)

Use the `RUN_ID` just printed, not the older Phase 2A run ID. Recordings and the
checksum sidecar remain under ignored `data/`; reports remain under `outputs/`.

```powershell
Set-Location -LiteralPath 'A:\adas\bike-adas-integrated'
$piTarget = 'bikepi@10.119.93.159'
$piStage = '/home/bikepi/bike_adas_phase2c_review'
$sshOptions = @('-o','StrictHostKeyChecking=yes','-o','UserKnownHostsFile=A:/adas/bike-adas-integrated/.git/pi_known_hosts')
$runId = Read-Host 'Paste the RUN_ID from the new bench'
if ($runId -notmatch '^\d{8}_\d{6}_\d{6}$') { throw 'Invalid run ID.' }
$benchDir = "data\raw_bench\$runId"
if (Test-Path -LiteralPath $benchDir) { throw 'Local destination exists; inspect before copying.' }
$names = @("${runId}_run_info.json","${runId}_camera.jsonl","${runId}_rplidar.jsonl","${runId}_tfmini.jsonl","${runId}_mpu6050.jsonl","${runId}_annotated.avi","${runId}_raw.avi","${runId}_sha256.txt")
foreach ($name in $names) { git check-ignore -q --no-index "$benchDir/$name"; if ($LASTEXITCODE -ne 0) { throw "Not ignored: $name" } }
New-Item -ItemType Directory -Path $benchDir | Out-Null
$remoteSources = @($names | ForEach-Object { "${piTarget}:$piStage/$_" })
scp @sshOptions -p @remoteSources "$benchDir/"
if ($LASTEXITCODE -ne 0) { throw 'Recording transfer failed.' }
python -B scripts/Inspect-RawVideoBench.py --run-dir $benchDir --pi-hashes "$benchDir/${runId}_sha256.txt"
```

The read-only checker verifies the seven original Pi/Windows hashes, finalizes
no input files, and compares:

- Camera indices: exactly 1 through N, no gaps/duplicates/order errors.
- Raw attempts = annotated attempts = N camera JSONL records = raw decoded
  frame count = annotated decoded frame count, with matching dimensions.
  Expect roughly 300 frames at configured 5 FPS; do not demand exactly 300
  because startup and encoder/CPU timing can change the delivered rate.
- Both AVI headers/chunks and every MJPEG frame decode, using already available
  Pillow; no package/model download. A missing decoder is reported as a pending
  check and prevents a passing result.
- All four sensor logs parse; timestamp order/spans/rates, final sensor statuses,
  last timestamps and invalid readings are reported. TFmini invalid/null values
  remain invalid even when its sensor status is `ok`.
- Before/after local hashes stay unchanged. The report is
  `outputs/raw_video_bench/<run_id>/comparison.json`; exit 0 means its machine
  checks passed, 1 means a check failed, 2 means an input/setup error.

Visual review remains separate: inspect the first, middle and last matching
frame ordinal in both videos. Confirm the same scene/framing, boxes/status text
in annotated video, and no recorder-drawn boxes/status text in raw video. Count
agreement alone cannot establish unannotated content or capture-time pairing.
Use the one shared camera JSONL timestamp/index; do not infer exposure timing
from nominal AVI playback FPS. Compare observed rates/long gaps to the older
baseline and document any dual-encoder CPU/storage slowdown before deployment.

The existing Phase 2A transfer/inspection scripts and bridge v1 target the old
six-file verified inventory; they do not automatically acquire/verify this new
seven-file staged capture. Use the dedicated command above, then record new
evidence before extending the bridge to new runs. Do not alter the authoritative
old recording/evidence hashes to make a new run appear verified.

## Local candidate identity

These local candidate hashes match the isolated Pi bench sources; they are not
hashes of installed Pi files. The original verified source remains in `6ebc6f1`;
Phase 2B is committed as `66f5cc7f685d90ad40896cb4ee7798b735208752`.
Phase 2C includes these tested files and the result document in its local code
commit; recordings, weights and generated reports remain ignored.

| Local candidate file | Bytes | SHA-256 |
| --- | ---: | --- |
| `pi_recorder/main.py` | 27920 | `c05f5f5c619c70e40c8a99cb9f8cb2b2bab9b54655dcb2de8ff4ab4265dbb69a` |
| `pi_recorder/record.sh` | 2992 | `fa982de436e04db33c3f71ffefa37710434c1e10b94475b2ee3255bc8d294cfb` |
| `pi_recorder/deploy.prototxt` | 44667 | `2d180f723b3109e21f8287f6b3c691390d07b60eed998327cd3259ffa0e50608` |
