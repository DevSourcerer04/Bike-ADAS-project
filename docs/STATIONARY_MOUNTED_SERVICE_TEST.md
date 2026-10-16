# Stationary bike-mounted ten-minute service test

Status: **plan ready; not executed**. No Pi connection or live service change
was made while preparing it. Reviewed code/person-test commit:
`e1d1a5c54f1b065b6e0df7862bb7029d73d53605` (39 local tests passed).
See [person/reopen findings](PERSON_REOPEN_RESULT.md) for the real prior results.

This test exercises the existing service once, on the actual mounted portable
power system. It changes service runtime state only when the operator executes
the start command below. Do not deploy files, edit/enable/restart the unit,
change thresholds, reset USB, install packages or begin a ride.

## Go/no-go before starting

All rows must be GO; an unknown is NO-GO until checked.

| Gate | GO requirement |
| --- | --- |
| Stationary setup | Bike securely supported, wheels stationary, engine off, away from traffic; nobody needs to move it during capture. |
| Mounts and cables | Pi, battery/converter, camera and sensors securely fixed; no loose fasteners. Cables strain-relieved with slack for full stationary steering movement, clear of wheels, chain, brakes, steering stops, hot surfaces and the LiDAR rotating head. Check both steering limits before recording, then leave steering fixed. |
| Camera | Forward, useful horizon/scene; no ceiling/lamp-only view. Lens clear; a well-lit person can appear head/torso/legs without touching the bike. Record mounting height, pitch, roll, viewing direction and any lens/settings changes. |
| RPLIDAR A1 | Document scan-plane orientation and zero-angle direction relative to bike forward, mount height and blocked sectors. Provide clearance around the head and scan plane; treat returns as planar 2D readings. |
| TFmini | Document beam direction, height and offset from camera/LiDAR. Beam has a clear target path; a helper can present known-distance targets without moving the bike. A closest LiDAR return is not the person's range. |
| MPU6050 | Fix rigidly; record sensor X/Y/Z directions relative to bike forward/left/up and any tilt. Keep the complete bike still for the first 30 s after service start and final 30 s. These are baseline observations, not automatic bias/orientation calibration. |
| Portable power | Use the intended charged portable battery, converter and actual cable arrangement with all peripherals attached. Their ratings must support the complete Pi/peripheral load. Record make/model, rating, charge indication, cable and ports. A phone powering SSH is not evidence of Pi power adequacy. Change supply only after normal Pi shutdown, then boot on the portable supply. |
| Loaded-system evidence | Camera, inference, raw+annotated writers, LiDAR motor, TFmini and MPU must all run concurrently for this test. Idle `0x0` is only a precheck. Have an operator watch the monitor throughout the capture. |
| Software and storage | Reviewed source/model/unit hashes match; loaded command remains `record.sh 600`, no drop-ins, service inactive with PID 0 and no recorder process/lock holder. At least 2 GiB free AND at least twice the conservative expected total ten-minute capture size; keep old captures, do not delete them to make space in this procedure. |
| Known faults | Accept only a controlled stationary investigation of the still-open CP2102 close timeout and recovered V4L2 startup timeout. This is not clearance for a ride or a claim that either fault is fixed. |

Write the physical observations, mount measurements, still-baseline windows,
person/target timing and power identity in the evidence directory's
`operator_notes.txt`; use an existing editor. Do not include credentials.
Use metres for mount offsets/heights and degrees for angles; name the bike and
sensor axes explicitly. These measurements document the setup, not a completed
camera/sensor extrinsic calibration.

## 1. Connect and establish an evidence directory

Windows VS Code PowerShell (password only at native SSH prompts):

```powershell
Set-Location 'A:\adas\bike-adas-integrated'
ssh -o HostKeyAlias=10.119.93.159 -o StrictHostKeyChecking=yes -o UserKnownHostsFile=A:/adas/bike-adas-integrated/.git/pi_known_hosts bikepi@10.119.93.159
```

If the hotspot IP changes, substitute its verified current IP, keeping the saved
host-key alias/check. A failed connection is not a failed capture; do not start
until connectivity is established. All following Bash blocks run in this same
Pi SSH terminal, called **terminal A**, unless explicitly labelled otherwise.

```bash
set -euo pipefail
cd /home/bikepi/bike_adas
test -x /home/bikepi/bike-venv/bin/python
TEST_ID=$(date -u +%Y%m%d_%H%M%S)
OBS="/home/bikepi/bike_adas_stationary_tests/$TEST_ID"
test ! -L /home/bikepi/bike_adas_stationary_tests
mkdir -p -m 700 /home/bikepi/bike_adas_stationary_tests
mkdir -m 700 "$OBS"
export OBS
printf 'TEST_ID=%s\nEVIDENCE=%s\n' "$TEST_ID" "$OBS"
date -u --iso-8601=ns | tee "$OBS/preflight_utc.txt"
uname -a | tee "$OBS/kernel_version.txt"
df -h /home/bikepi/bike_adas | tee "$OBS/storage_before.txt"
```

Keep the printed TEST_ID. A fresh directory is required for each attempted
test; collection after a disconnect must reuse the original evidence, not start
another test.

## 2. Preflight: identity, idle state and power

These expected hashes are from the verified person-test transaction, including
the weight hashed in place. The weights themselves are never copied.

```bash
cat > "$OBS/protected_expected.sha256" <<'HASHES'
c05f5f5c619c70e40c8a99cb9f8cb2b2bab9b54655dcb2de8ff4ab4265dbb69a  /home/bikepi/bike_adas/main.py
c8a92e986d90b142173b32f1586e3e17713ef61dbba6ad3627377ccd06024fba  /home/bikepi/bike_adas/record.sh
8b794bed88d855b1edfa303a20bf64595de078c7807ef6e265c5ff260782813a  /home/bikepi/bike_adas/run_recording.py
2d180f723b3109e21f8287f6b3c691390d07b60eed998327cd3259ffa0e50608  /home/bikepi/bike_adas/deploy.prototxt
ba2039630bb49a7f07d80e77a7b6eba7494d25115dec5e60c55829e42a1ce049  /home/bikepi/bike_adas/bike-adas.service
cf9a50b3b9c42fb88a1cb697d00735a0b55989f48adacd17c3b8486d72af1611  /home/bikepi/bike_adas/RUNNER_README.md
df549166c185493b70bc9089336e5c9452fa04e9097c2ec2dd86089a634d11e2  /home/bikepi/bike_adas/install-service.sh
ba2039630bb49a7f07d80e77a7b6eba7494d25115dec5e60c55829e42a1ce049  /etc/systemd/system/bike-adas.service
52eed8be80522c152a17fb56740de705b79881bde1a167e0e747310523685fc7  /home/bikepi/bike_adas/mobilenet_iter_73000.caffemodel
HASHES
sha256sum --check "$OBS/protected_expected.sha256" | tee "$OBS/protected_before.txt"
systemctl show bike-adas.service --no-pager -p ActiveState -p SubState -p MainPID -p ExecStart -p User -p WorkingDirectory -p Environment -p EnvironmentFiles -p FragmentPath -p DropInPaths -p UnitFileState -p Restart -p NRestarts -p Result -p ExecMainStatus | tee "$OBS/service_before.txt"
if pgrep -af '[/]bike_adas/main.py|[/]bike_adas/record.sh|[r]un_recording.py|[p]ython[^ ]* +main.py|[b]ash +record.sh'; then
    echo 'NO-GO: recorder process found; leave the existing recording alone.'
    exit 1
fi
flock -n /home/bikepi/bike_adas/.recording.lock -c true
test "$(systemctl show bike-adas.service -p ActiveState --value)" = inactive
test "$(systemctl show bike-adas.service -p MainPID --value)" = 0
test "$(systemctl show bike-adas.service -p UnitFileState --value)" = disabled
test -z "$(systemctl show bike-adas.service -p DropInPaths --value)"
test "$(systemctl show bike-adas.service -p NRestarts --value)" = 0
systemctl show bike-adas.service -p ExecStart --value | grep -F 'argv[]=/bin/bash /home/bikepi/bike_adas/record.sh 600 ;'
ls -l /dev/serial/by-id/ | tee "$OBS/serial_before.txt"
for node in /dev/ttyUSB* /dev/ttyACM* /dev/video0; do
    test -e "$node" || continue
    printf '\nDEVICE %s\n' "$node"
    udevadm info --query=property --name="$node"
done > "$OBS/usb_before.txt"
vcgencmd get_throttled | tee "$OBS/power_before.txt"
vcgencmd measure_temp | tee "$OBS/temperature_before.txt"
test "$(vcgencmd get_throttled)" = throttled=0x0
journalctl -k -n 5 --no-pager -o short-iso-precise > "$OBS/kernel_access_check.txt"
```

Check the complete loaded unit output against the known unit: user `bikepi`,
working directory `/home/bikepi/bike_adas`, command `record.sh 600`,
`Restart=on-failure`, existing Python selection, no overrides/drop-ins. A hash
mismatch, unreadable journal, unknown power state, active/historical warning,
unexpected process/unit setting or unclear adapter identity is NO-GO. Preserve
the output and investigate; do not reset failed state, bypass hashes or deploy.
If journal access output says permissions are insufficient, that is not a clean
kernel check. Free space and physical conditions also need operator verification.

## 3. Start independent power/service observation

The observer below only reads diagnostics and writes this separate evidence
directory. It does not start/stop the service. It survives an SSH disconnect and
stops on a marker or after 900 s; that timeout does not stop a running service.

```bash
cat > "$OBS/observe.py" <<'PY'
import datetime, json, pathlib, re, subprocess, sys, time
folder = pathlib.Path(sys.argv[1])
def command(args):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=5)
        return {'returncode': r.returncode, 'stdout': r.stdout.strip(), 'stderr': r.stderr.strip()}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {'returncode': None, 'stdout': '', 'stderr': str(exc)}
deadline = time.monotonic() + 900
with (folder/'power_service.jsonl').open('x') as out:
    while time.monotonic() < deadline:
        power = command(['vcgencmd','get_throttled'])
        match = re.fullmatch(r'throttled=(0x[0-9a-fA-F]+)', power['stdout'])
        mask = int(match[1],16) if match and power['returncode']==0 else None
        service = command(['systemctl','show','bike-adas.service','--no-pager',
                           '-p','ActiveState','-p','SubState','-p','MainPID',
                           '-p','NRestarts','-p','InvocationID','-p','Result','-p','ExecMainStatus'])
        row = {'utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
               'power': power, 'mask': mask,
               'temperature': command(['vcgencmd','measure_temp']), 'service': service}
        out.write(json.dumps(row)+'\n'); out.flush()
        if (folder/'stop_observer').exists():
            break
        time.sleep(1)
(folder/'observer_finished_utc.txt').write_text(datetime.datetime.now(datetime.timezone.utc).isoformat()+'\n')
PY
nohup /home/bikepi/bike-venv/bin/python -u -B "$OBS/observe.py" "$OBS" < /dev/null > "$OBS/observer_console.log" 2>&1 &
printf '%s\n' "$!" > "$OBS/observer_pid.txt"
python3 -B - <<'PY'
import json, os, pathlib
p=pathlib.Path('/home/bikepi/bike_adas')
names={f.name: {'bytes':f.stat().st_size,'mtime_ns':f.stat().st_mtime_ns}
       for f in p.iterdir() if f.name.endswith(('.avi','.jsonl','_run_info.json'))}
(pathlib.Path(os.environ['OBS'])/'old_captures.json').write_text(json.dumps(names,indent=2)+'\n')
PY
printf 'In a second SSH terminal, watch: tail -f %s/power_service.jsonl\n' "$OBS"
```

Open a second SSH terminal with the exact Windows SSH command in step 1, then
run the printed `tail -f` command there (**terminal B**). Keep it visible during
the test. Confirm several samples with `mask: 0`, temperature output, readable
service state and `NRestarts=0`. If diagnostics are missing, stop here. Record
the initial charge and any portable-power indicator/voltage measurement actually
available; do not invent readings. Do not store sudo/SSH passwords in any file.
Start the service within one minute of starting this observer; if setup takes
longer, do not use a partial 900-second observer window to certify the whole run.

## 4. Run once, using the existing one-line workflow

In terminal A, after every GO condition and monitoring are ready:

```bash
sudo -v
read -r -p 'Type MOUNTED-STILL-PORTABLE to confirm all GO gates: ' confirmation
test "$confirmation" = MOUNTED-STILL-PORTABLE
date -u --iso-8601=ns | tee "$OBS/test_start_utc.txt"
date +%s > "$OBS/test_start_epoch.txt"
set +e
python3 /home/bikepi/bike_adas/run_recording.py 2>&1 | tee "$OBS/wrapper_console.log"
WRAPPER_EXIT=${PIPESTATUS[0]}
set -e
printf '%s\n' "$WRAPPER_EXIT" > "$OBS/wrapper_exit.txt"
date -u --iso-8601=ns | tee "$OBS/wrapper_end_utc.txt"
if systemctl is-active --quiet bike-adas.service; then
    echo 'Service still active; keep observer running and inspect from terminal B. Do not start another run.'
    exit 1
fi
sleep 10
touch "$OBS/stop_observer"
for attempt in $(seq 1 30); do
    test ! -e "$OBS/observer_finished_utc.txt" || break
    sleep 1
done
test -e "$OBS/observer_finished_utc.txt"
```

The exact normal start command is
**`python3 /home/bikepi/bike_adas/run_recording.py`**. The loaded unit selects
600 s and the installed launcher selects both videos by default. Do not pass
600 to this wrapper or invoke `record.sh` directly for this service test.
No service configuration is changed. Disabled auto-start remains disabled.

Keep the whole bike still initially and finally. After the first still baseline,
have a person clearly visible near the beginning, middle (~5 min) and end of the
capture, and present measured TFmini/LiDAR targets during noted intervals. Keep
all mounts fixed. Optional live view: `http://10.119.93.159:8000/`; record whether
preview clients were used because they affect the tested workload.

**Abort:** from terminal B run `sudo systemctl stop bike-adas.service` if power
warnings appear, mounting/cables become unsafe, storage approaches exhaustion,
a sensor fails, or the service fails/restarts. A nonzero/unknown mask, new warning
history, `NRestarts>0`, `SubState=auto-restart` or more than one active InvocationID
requires review; do not let a sequence of retries count as one successful test.
Check service state after stopping; preserve every produced manifest and log.
Ctrl+C in the wrapper only stops its display, not the service. Do not use `kill
-9`, unplug power, reset USB or rerun capture as recovery in this procedure.
If SSH disconnects, reconnect and inspect the service/observer; never blindly
repeat the start command. A disconnect or observer gap limits the power verdict.

## 5. Final state, journal window, selection and hashes

In terminal A (or reconnect and set OBS to the originally printed directory):

```bash
systemctl show bike-adas.service --no-pager -p ActiveState -p SubState -p MainPID -p Result -p ExecMainStatus -p NRestarts -p InvocationID -p ExecMainStartTimestamp -p ExecMainExitTimestamp -p UnitFileState -p ExecStart | tee "$OBS/service_after.txt"
journalctl -u bike-adas.service --since "@$(cat "$OBS/test_start_epoch.txt")" --no-pager -o short-iso-precise > "$OBS/service_journal.txt"
journalctl -k --since "@$(cat "$OBS/test_start_epoch.txt")" --no-pager -o short-iso-precise > "$OBS/kernel_journal.txt"
ls -l /dev/serial/by-id/ > "$OBS/serial_after.txt"
for node in /dev/ttyUSB* /dev/ttyACM* /dev/video0; do
    test -e "$node" || continue
    printf '\nDEVICE %s\n' "$node"
    udevadm info --query=property --name="$node"
done > "$OBS/usb_after.txt"
sha256sum --check "$OBS/protected_expected.sha256" | tee "$OBS/protected_after.txt"
df -h /home/bikepi/bike_adas > "$OBS/storage_after.txt"
test "$(systemctl show bike-adas.service -p ActiveState --value)" = inactive
test "$(systemctl show bike-adas.service -p MainPID --value)" = 0
flock -n /home/bikepi/bike_adas/.recording.lock -c true
python3 -B - <<'PY'
import json, os, pathlib, re
p=pathlib.Path('/home/bikepi/bike_adas'); obs=pathlib.Path(os.environ['OBS'])
old=json.loads((obs/'old_captures.json').read_text())
for name,expected in old.items():
    f=p/name
    if not f.is_file() or {'bytes':f.stat().st_size,'mtime_ns':f.stat().st_mtime_ns}!=expected:
        raise SystemExit('Old capture metadata changed: '+name)
new=sorted(f.name for f in p.glob('*_run_info.json') if f.name not in old)
(obs/'new_manifests.json').write_text(json.dumps(new,indent=2)+'\n')
if len(new)!=1: raise SystemExit('Expected exactly one new manifest; preserve all attempts for review')
run=new[0].removesuffix('_run_info.json')
if not re.fullmatch(r'\d{8}_\d{6}_\d{6}',run): raise SystemExit('Invalid run ID')
m=json.loads((p/new[0]).read_text())
expected={s:f'{run}_{s}.jsonl' for s in ('camera','rplidar','tfmini','mpu6050')}
if m.get('files')!=expected or m.get('video')!=run+'_annotated.avi' or m.get('raw_video')!=run+'_raw.avi':
    raise SystemExit('Unexpected manifest filenames')
if not m.get('ended_utc') or m['settings']['seconds']!=600 or not m['settings']['save_raw_video']:
    raise SystemExit('Unfinalized run or unexpected capture settings')
artifacts=[new[0],*expected.values(),m['video'],m['raw_video']]
inventory={name:{'bytes':(p/name).stat().st_size,'mtime_ns':(p/name).stat().st_mtime_ns} for name in artifacts}
(obs/'capture_inventory.json').write_text(json.dumps(inventory,indent=2)+'\n')
(obs/'selected_run.txt').write_text(run+'\n')
print('RUN_ID='+run)
PY
RUN_ID=$(cat "$OBS/selected_run.txt")
sha256sum "${RUN_ID}_run_info.json" "${RUN_ID}_camera.jsonl" "${RUN_ID}_rplidar.jsonl" "${RUN_ID}_tfmini.jsonl" "${RUN_ID}_mpu6050.jsonl" "${RUN_ID}_annotated.avi" "${RUN_ID}_raw.avi" > "$OBS/${RUN_ID}_sha256.txt"
sha256sum --check "$OBS/${RUN_ID}_sha256.txt"
```

Required service result: inactive, MainPID 0, Result `success`, ExecMainStatus 0,
NRestarts 0 and exactly one new finalized 600-second manifest. A wrapper success
alone is insufficient: it checks annotated video/log existence, not raw frame
decoding or continuous power. Preserve diagnostics even if these checks fail;
do not reset/restart the service or pick the last of several attempts as a pass.

## 6. Copy only this run and diagnostics; inspect on Windows

Back in Windows PowerShell, enter the **printed IDs**, not a password. They are
validated before SCP. Example run IDs in earlier reports must not be substituted.

```powershell
Set-Location 'A:\adas\bike-adas-integrated'
$testId = Read-Host 'TEST_ID from this test (YYYYMMDD_HHMMSS, not a password)'
$runId = Read-Host 'RUN_ID printed after this test (YYYYMMDD_HHMMSS_ffffff, not a password)'
if ($testId -notmatch '^\d{8}_\d{6}$' -or $runId -notmatch '^\d{8}_\d{6}_\d{6}$') { throw 'Invalid test or run ID' }
$dest = "data/stationary_service/$runId"
git check-ignore -q --no-index -- "$dest/example.avi"
if ($LASTEXITCODE -ne 0) { throw 'Data is not ignored' }
if (Test-Path -LiteralPath $dest) { throw 'Destination exists; preserve it and review before resuming collection' }
New-Item -ItemType Directory -Path "$dest/diagnostics" | Out-Null
$connection = @('-o','HostKeyAlias=10.119.93.159','-o','StrictHostKeyChecking=yes','-o','UserKnownHostsFile=A:/adas/bike-adas-integrated/.git/pi_known_hosts')
$suffixes = @('run_info.json','camera.jsonl','rplidar.jsonl','tfmini.jsonl','mpu6050.jsonl','annotated.avi','raw.avi')
$sources = @($suffixes | ForEach-Object { "bikepi@10.119.93.159:/home/bikepi/bike_adas/${runId}_$_" })
scp @connection -p @sources "$dest/"
if ($LASTEXITCODE -ne 0) { throw 'Capture copy failed; do not start another run' }
scp @connection -p "bikepi@10.119.93.159:/home/bikepi/bike_adas_stationary_tests/$testId/*" "$dest/diagnostics/"
if ($LASTEXITCODE -ne 0) { throw 'Diagnostic copy failed; preserve the partial copy' }
Copy-Item -LiteralPath "$dest/diagnostics/${runId}_sha256.txt" -Destination "$dest/${runId}_sha256.txt"
foreach ($line in Get-Content -LiteralPath "$dest/${runId}_sha256.txt") {
    if ($line -notmatch '^([0-9a-f]{64})  ([A-Za-z0-9_.-]+)$') { throw 'Invalid checksum entry' }
    $expected = $Matches[1]; $name = $Matches[2]
    if ($name -notin @($suffixes | ForEach-Object { "${runId}_$_" })) { throw 'Unexpected capture file' }
    if ((Get-FileHash -LiteralPath "$dest/$name" -Algorithm SHA256).Hash.ToLowerInvariant() -ne $expected) { throw "Hash mismatch: $name" }
}
ssh @connection bikepi@10.119.93.159 "cd /home/bikepi/bike_adas && sha256sum --check /home/bikepi/bike_adas_stationary_tests/$testId/${runId}_sha256.txt"
if ($LASTEXITCODE -ne 0) { throw 'Pi capture changed after copying' }
python -B scripts/Inspect-RawVideoBench.py --run-dir $dest --pi-hashes "$dest/${runId}_sha256.txt"
if ($LASTEXITCODE -ne 0) { throw 'Local video/log checks failed; preserve evidence for review' }
git status --short --branch
```

This copies seven original files plus the small test-directory diagnostics,
never the installed folder, credentials, environment or model. On a transfer
failure, resume only collection of these exact IDs; no new capture is needed.
Do not fabricate `bench_evidence.json` or label portable power as official power.
The existing checker intentionally reports **power/service verdict pending**
without its old isolated-runner evidence; inspect the real service/power logs
below separately. Its `machine_checks_passed` covers file/video/log integrity.

## 7. Final go/no-go review

| Area | Required evidence and decision |
| --- | --- |
| Full duration | One service invocation, 600-second setting, ordered elapsed/UTC records extending to approximately 600 s, no restart. Report each sensor's actual first/last timestamps and rates; requested duration includes startup. Do not require exactly 3,000 frames. |
| Video/log integrity | Both AVIs fully decode at matching dimensions; raw frame count = annotated frame count = camera JSONL count = both manifest attempt counts. Camera indices contiguous. All four logs nonempty/well formed/ordered, final statuses `ok` without errors; last timestamps match manifest. Report invalid TFmini readings honestly, no manufactured values. |
| Camera startup | Search service journal for `select() timeout`, `camera: waiting`, `USB camera:`. Report chosen format, first-frame elapsed time, saved-frame gaps and observed rate. The prior reopen required YUYV fallback at 11.485 s. A recovered fallback is a qualified result with an open startup issue, not a clean first-open pass. A failed camera, no frame by the 15-second startup grace, or unexplained capture gaps is NO-GO for readiness. |
| Visual review | Open matching first/middle/last raw/annotated pairs and person-visible pairs near each planned interval. Confirm a real person with box/label only in annotated video and no overlays in raw. Record any framing/low-light failure. Machine detection fields alone do not establish this. |
| Mounted MPU baseline | Inspect the first still interval after samples begin and final still interval. Report sample count, per-axis mean/spread for accel_g and gyro_dps, timestamps, mounting orientation and saturation/missing samples. Gravity and bias can be present. Do not convert acceleration into absolute speed or call this calibration. |
| Portable power/thermal/storage | Review every power sample: all masks known, no current warning, no new historical bits; no journal undervoltage/throttle events. Report temperature min/max, sample count/gaps, charge before/after and remaining space. All sensors, inference and writers must have been on. Unknown power, monitor loss, warning or restart is NO-GO for power validation. One-second polling cannot exclude subsecond events, and a ten-minute pass does not establish battery runtime. |
| CP2102 shutdown | Search precise kernel window for `cp210x`, `failed set request`, `-110`, disconnect/reset events. Map actual tty to vendor/product `10c4:ea60`, serial/physical identity and manifest LiDAR port; do not assume tty numbering. Compare error times with each last sensor stamp, manifest end, file mtimes and service exit. If only the already-seen post-finalization `0x12/-110` recurs while integrity passes, label **capture passed; shutdown fault open**, not an unqualified GO. An in-capture failure, missing stream or changed identity needs investigation. |
| Preservation | Protected source/model/unit hashes unchanged; prior capture metadata unchanged; seven selected capture hashes still match Pi and Windows. Data/logs/generated outputs stay ignored by Git. No deployment/configuration change occurred. |

Useful local searches after transfer:

```powershell
Select-String -Path "$dest/diagnostics/service_journal.txt" -Pattern 'select\(\) timeout|camera: waiting|USB camera:|error|fail|restart'
Select-String -Path "$dest/diagnostics/kernel_journal.txt" -Pattern 'cp210|failed set request|-110|disconnect|reset|voltage|throttl'
```

The following local-only command reports actual continuous power samples and
the two still MPU windows without changing input files. Inspect the full service
journal and state timeline as well; this numeric summary is not a final verdict.

```powershell
$env:BIKE_TEST_LOCAL_DIR = (Resolve-Path -LiteralPath $dest).Path
@'
import datetime, json, os, pathlib, re, statistics
p=pathlib.Path(os.environ['BIKE_TEST_LOCAL_DIR'])
rows=[json.loads(line) for line in (p/'diagnostics/power_service.jsonl').read_text().splitlines()]
times=[datetime.datetime.fromisoformat(r['utc']).timestamp() for r in rows]
temps=[]
for r in rows:
    match=re.fullmatch(r"temp=([0-9.]+)'C",r['temperature']['stdout'])
    if match and r['temperature']['returncode']==0: temps.append(float(match[1]))
print('POWER',json.dumps({'samples':len(rows),'first_utc':rows[0]['utc'],'last_utc':rows[-1]['utc'],
    'unknown_mask_samples':sum(type(r.get('mask')) is not int for r in rows),
    'nonzero_mask_samples':sum(type(r.get('mask')) is int and r['mask']!=0 for r in rows),
    'largest_poll_gap_s':max((b-a for a,b in zip(times,times[1:])),default=None),
    'valid_temperature_samples':len(temps),'temperature_min_c':min(temps,default=None),
    'temperature_max_c':max(temps,default=None)}))
samples=[json.loads(line) for line in (p/(p.name+'_mpu6050.jsonl')).read_text().splitlines()]
if not samples: raise SystemExit('Empty MPU log; no baseline can be reported')
last=samples[-1]['elapsed_s']
for label,begin,end in [('initial_still',0,30),('final_still',last-30,last)]:
    selected=[r for r in samples if begin<=r['elapsed_s']<=end]
    if not selected: raise SystemExit('Empty still window: '+label)
    result={'window_elapsed_s':[begin,end],'samples':len(selected)}
    for field in ('accel_g','gyro_dps'):
        result[field]=[{'mean':statistics.mean(axis),'stdev':statistics.pstdev(axis),
                       'min':min(axis),'max':max(axis)}
                      for axis in zip(*(r[field] for r in selected))]
    print(label,json.dumps(result))
'@ | python -B -
Remove-Item Env:\BIKE_TEST_LOCAL_DIR
```

Empty/corrupt inputs must be investigated, not interpreted as a quiet baseline.
Compare the power sample first/last UTC against the complete service interval
and ten-second post-exit window. Unknown temperature, missing samples or gaps
must be reported explicitly. The MPU means include gravity and sensor offsets.

Stop after this single service test and preserve everything for review. This
plan does not automatically launch another recording to test reopening. A
successful later open after its final timeout is therefore still pending for
this specific run. The earlier two-capture result supplies one prior successful
reopen only. Neither a qualified capture pass nor a clean ten-minute run is
permission for a ride; mounts, faults and remaining calibration/integration work
must be assessed separately.

Preparation validation was local only: the five Bash and four PowerShell blocks
parsed, four embedded Python snippets compiled, and all nine expected hashes
matched the saved verified transaction. Fixture checks exercised the observer's
read-only commands/completion marker and the power/still-baseline summary. These
checks establish no mounted, portable-power or live-service test result.
