# Password-based Pi transfer from the VS Code PowerShell terminal

Run this **yourself in a PowerShell terminal**, where OpenSSH can securely
prompt for the Pi password. No password or private key belongs in chat, the
commands, a script, or a file. Nothing here changes the recorder or its service.
The baseline commit is already complete and is not repeated.

```powershell
Set-Location -LiteralPath 'A:\adas\bike-adas-integrated'
.\scripts\Collect-PiCaptureEvidence.ps1
```

The helper connects only to `bikepi@10.119.93.159`. It uses the server key already
observed at that IP, stored locally in `.git/pi_known_hosts`, with strict checking.
It sends a read-only Python inspection program over SSH stdin; it does not
install that program or write anything on the Pi. Enter your password at each
SSH/SCP prompt; several prompts are expected. A failed login stops the helper.
It does not set up keys or use password automation.

## What you select

First, the script saves and displays an inventory of the actual installation:

- Small source/configuration candidates under `/home/bikepi/bike_adas`.
- Running processes associated with that folder and their command arguments.
- Relevant service metadata, including `ExecStart` and the unit's `FragmentPath`.
- Recording manifests and whether their declared files meet the copy prerequisites.

The complete inventory is saved to ignored
`outputs/pi_capture_transfer/inventory.json`. This is local inspection evidence;
do not add it to Git. Source/config file contents are not printed in this initial
inventory. The helper neither reads shell history nor changes service state.

At the source-selection prompt, enter **explicit paths**, comma-separated,
identified from that inventory: the tested entry script, its launcher, imported
local helper modules, required small configuration/requirements, model
architecture text such as a referenced `.prototxt`, and the actual service unit
if relevant. Paths inside the installation may be relative; unit files use their
full `FragmentPath`. Do not select old alternate scripts just because they are
listed. No source filename is assumed, and no wildcard copy is used.

If you cannot identify the tested entry/launcher confidently, **press Enter at
the source-selection prompt**. The helper stops after saving inventory, without
copying any recorder source or recording. Tell Codex "inventory is ready" so it
can inspect the local evidence and prepare the exact file selection.

Next, select the exact manifest path. If the preferred
`20261015_172011_118055` run has one compatible complete manifest, pressing Enter
uses it. Otherwise enter another listed complete recording's manifest path.
The helper requires a nonempty `ended_utc`, `files` entries for camera, RPLIDAR,
TFmini and MPU6050, and a `video` path. All six distinct original files must exist
and be nonempty. A different manifest schema/location stops for inspection;
it is not silently guessed or converted. These are copy prerequisites, not a
claim that JSONL/video contents have passed the full Phase 2A audit.

## What gets copied and verified

Selected source bytes are copied unchanged into `pi_recorder/`, retaining paths
relative to the installation. Explicit service units go under
`pi_recorder/systemd/`. A conservative credential-pattern gate stops suspicious
selected text files before copying; review is still required before any Git add.
Weights, environments, caches, `.env`/credential files and recording manifests
are excluded from source selection. Model references/imports are recorded
without copying weights or importing/running the recorder.

The six original session files go into `data/real_runs/<run_id>/`, with their
original names and relative directories. The helper confirms **every recording
destination is ignored by Git before SCP**. It hashes selected files on the Pi
before copying, verifies the Windows copies, then hashes the Pi files again.
A mismatch/change stops with an error; existing differing Windows files are
never overwritten. No local file is staged, committed, renamed or converted.

Ignored transfer reports:

```text
outputs/pi_capture_transfer/inventory.json
outputs/pi_capture_transfer/remote_before.json
outputs/pi_capture_transfer/local_hashes.json
outputs/pi_capture_transfer/remote_after.json
```

`remote_before.json` and `remote_after.json` contain Pi hashes; `local_hashes.json`
contains the Windows comparisons. A failed/partial transfer is not success;
retain its error and tell Codex what happened. Full manifest, JSONL, timing,
invalid-reading and decoded-video inspection remains for the next Codex turn.
The exact historical command you manually used successfully may also need your
confirmation; an active service's `ExecStart` is current execution evidence.

## SSH/SCP commands used by the helper

For reference, these are the actual commands, with PowerShell arrays populated
from the explicit selection and verified inventory:

```powershell
$piTarget = 'bikepi@10.119.93.159'
$sshOptions = @('-o', 'BatchMode=no', '-o', 'NumberOfPasswordPrompts=1', '-o', 'ConnectTimeout=10', '-o', 'StrictHostKeyChecking=yes', '-o', 'UserKnownHostsFile=A:/adas/bike-adas-integrated/.git/pi_known_hosts')

# $encoded is a base64 JSON request containing selected paths, never a password.
Get-Content -Raw -LiteralPath .\scripts\pi_capture_inventory.py | ssh @sshOptions $piTarget "python3 -B - $encoded"

# One explicit file per SCP invocation; no -r and no wildcard.
# $remoteSpec is bikepi@10.119.93.159:/the/verified/selected/path.
scp @sshOptions -p $remoteSpec $absolute
```

Use the first two-line run command, not the reference fragment with unpopulated
variables. After the helper finishes, run:

```powershell
git status --short --branch --untracked-files=all
```

Then tell Codex "transfer finished" (or "inventory is ready" if you stopped at
selection). Codex can continue from the local files without your password.
There is no remote creation, push, package install, model download, capture,
fusion, scoring, raw-frame change or service-management operation in this helper.
