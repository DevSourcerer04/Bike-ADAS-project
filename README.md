# Bike ADAS Integrated

This project will combine the tested Raspberry Pi recorder at
`/home/bikepi/bike_adas` with the motorcycle safety analysis pipeline from
[ayaz314271/motorcycle-safety-score](https://github.com/ayaz314271/motorcycle-safety-score).
The bridge will eventually turn recorded camera and sensor data into explicitly
timed, calibrated inputs for offline analysis.

Phase 1 established the scaffold and analysis audit. Phase 2A has copied eight
source/configuration files from the actual Pi installation, with matching Pi and
Windows hashes, and inspected the complete `20261015_172011_118055` recording.
Its 2,995 video frames decode and match the camera log. The bridge builds a
versioned causal session index with references to original sensor records.
The earlier external `A:/adas/main.py` audit remains historical;
that file was not used as a substitute for the verified Pi source.

Phase 2B's bridge is committed locally. Phase 2C added opt-in unannotated video
and passed an isolated Pi hardware bench. Phase 2D verified that the intended
raw-on files were already installed, skipped deployment and reviewed a complete
60-second installed-path capture. A recurring USB shutdown error remains open;
positive person boxes/labels and the bike-mounted setup remain untested.
The original verified recorder is preserved in Git history (`6ebc6f1`), while
`pi_recorder/main.py` retains the bench-tested implementation. The current
`record.sh` contains the same raw-on default observed in the installed-path
test. Phase 2C's exact launcher remains in commit `264fb04`.

```text
bike-adas-integrated/
|-- .gitignore
|-- README.md
|-- analysis/                   # Original tracked files; flat Python imports retained
|   |-- .gitignore
|   |-- README.md               # Original documentation and acknowledgements
|   |-- requirements.txt
|   |-- run.py
|   |-- config.py
|   |-- device_loader.py
|   |-- kitti_loader.py
|   |-- perception.py
|   |-- fusion_updated.py
|   |-- scene_graph.py
|   |-- safety_engine_updated.py
|   `-- imu_rider_safety.py
|-- pi_recorder/                # Verified source plus local Phase 2C candidate changes
|-- bridge/                     # Read-only session index builder and focused tests
|-- configs/                    # Reserved for measured calibration/session configuration
|-- docs/
|   |-- SOURCE_PROVENANCE.md
|   |-- CODE_AUDIT.md
|   |-- INTEGRATION_PLAN.md
|   |-- PI_CAPTURE_EVIDENCE.md
|   |-- PI_MANUAL_TRANSFER.md
|   |-- BRIDGE_SESSION_V1.md
|   |-- RAW_VIDEO_BENCH.md
|   `-- PHASE2C_BENCH_RESULT.md
|-- scripts/                    # Read-only inspection and manual transfer helpers
|-- tests/                      # Local raw-video regression and bench-checker tests
|-- data/                       # Local recordings/datasets; ignored except .gitkeep
`-- outputs/                    # Generated artifacts; ignored except .gitkeep
```

Read [SOURCE_PROVENANCE](docs/SOURCE_PROVENANCE.md) for the exact source commit
and file hashes, [CODE_AUDIT](docs/CODE_AUDIT.md) for observed behavior and
defects, and [INTEGRATION_PLAN](docs/INTEGRATION_PLAN.md) for the proposed bridge.
Read [PI_CAPTURE_EVIDENCE](docs/PI_CAPTURE_EVIDENCE.md) for the actual Pi source
identity, file hashes, session measurements and remaining evidence limitations.
See [BRIDGE_SESSION_V1](docs/BRIDGE_SESSION_V1.md) for the one-command index build,
output format, causal matching rules and measured association results.
See [RAW_VIDEO_BENCH](docs/RAW_VIDEO_BENCH.md) for the opt-in raw-video candidate,
local checks, isolated staging plan and exact 60-second bench command.
The password-prompted helper is `scripts/Invoke-Phase2CBench.ps1`; see
[PHASE2C_BENCH_RESULT](docs/PHASE2C_BENCH_RESULT.md) for the passed isolated bench,
283 matching raw/annotated/log frames, visual review and recorded limitations.
Phase 2D's [reversible deployment instructions](docs/PHASE2D_DEPLOYMENT.md) include
the USB shutdown investigation, password-based deployment/rollback helper and
installed-path stationary test. Read-only inspection found the intended raw-on
source already installed; deployment is skipped. Use the documented
`-TestInstalledOnly` mode for that unchanged-source test procedure. See the
[final Phase 2D report](docs/PHASE2D_REPORT.md) for 297 matching frames, completed
visual/kernel review and what remains before a stationary bike-mounted test.
The [person and USB reopen test](docs/PERSON_REOPEN_TEST.md) completed two
30-second foreground captures without source/service changes. Its
[reviewed result](docs/PERSON_REOPEN_RESULT.md) confirms real person overlays,
clean sampled raw frames and one successful reopen after the recurring CP2102
shutdown timeout; a recovered camera startup timeout also remains open.
The [stationary bike-mounted service-test plan](docs/STATIONARY_MOUNTED_SERVICE_TEST.md)
provides go/no-go gates, portable-power monitoring, the existing ten-minute
service command, abort/collection instructions and acceptance checks. It has
not been run; preparing it did not change the Pi or its service.
All Python modules remain together in `analysis/`; upstream instructions assume
that directory is the working directory. `analysis/README.md` describes upstream
usage, not a completed integration here. Do not run it expecting the current Pi
JSONL/AVI captures to work directly.

The main integration requirements are raw camera frames, real timestamp
alignment, measured camera/sensor calibration, and explicit handling of missing
GPS and uncertain speed. RPLIDAR A1 data is a planar 2D scan, not a KITTI 3D
Velodyne cloud. TFmini range is a separate single-beam measurement. Neither is
automatically a detected object's distance. The audit records existing metric
depth, timing, missing-sensor, and scoring limitations that need work before
interpreting the output as a calibrated safety assessment.

The local scaffold baseline is committed. No packages have been installed,
model weights downloaded, or full analysis pipeline run for these phases. There
is no remote. Later phases will build on the session index and test integration
locally before preparing a final push. Recordings and generated inspection reports remain
ignored by Git. The raw-video candidate passed local tests and a 60-second Pi
bench in `/home/bikepi/bike_adas_phase2c_review`. The intended source was later
observed in the installed path and its 60-second capture was verified without
replacing source. The inspection does not establish how it got there. Service
units were unchanged; no service was started during either foreground bench.

Original authorship and acknowledgements remain in the copied files and in
`analysis/README.md`. No tracked license or separate notice file was present in
the source snapshot; this repository does not add a license for upstream work.

## Faculty demo: annotation checks and detector workflow

Run in PowerShell with Python 3.10+. The demo uses only the standard library,
creates temporary synthetic images/labels, stages reviewed frames, excludes
pending/excluded frames, rejects malformed CSV, and plans train/test commands.
It does not train, run a detector, download anything, or contact the Pi.

```powershell
Set-Location A:\adas\bike-adas-integrated
python scripts\vlog_dataset.py --help
python scripts\check_vlog_workflow.py
python scripts\vlog_dataset.py audit --source data\vlog_annotations --report outputs\vlog_audit.json
# Audit exit 2 means source problems were found; read the report, do not repair data automatically.
```

The existing 70/30 ride split is fixed by `split_manifest.csv`; choose development
validation rides only from its seven training rides. The following example
reserves `ride_07`; it needs reviewed eligible frames on that ride and at least
one other training ride. Annotation completion and class metadata agreement are
prerequisites. Build refuses an existing destination and never changes source.

```powershell
python scripts\vlog_dataset.py build --source data\vlog_annotations --output data\vlog_yolo --val-rides ride_07 --dry-run
python scripts\vlog_dataset.py build --source data\vlog_annotations --output data\vlog_yolo --val-rides ride_07
python scripts\detector_workflow.py train --dataset data\vlog_yolo --model weights\yolov8x.pt --device cpu --epochs 50 --seed 42 --output outputs\vlog_train --dry-run
# LATER: install the existing analysis/requirements.txt workflow and supply local weights first.
python scripts\detector_workflow.py train --dataset data\vlog_yolo --model weights\yolov8x.pt --device 0 --epochs 50 --seed 42 --output outputs\vlog_train
python scripts\detector_workflow.py test --dataset data\vlog_yolo --checkpoint outputs\vlog_train\finetuned\weights\best.pt --baseline outputs\vlog_train\baseline.pt --device 0 --seed 42 --output outputs\vlog_test
python scripts\replay_detections.py --video path\to\saved_video.mp4 --checkpoint outputs\vlog_train\finetuned\weights\best.pt --output outputs\vlog_replay --device cpu --max-frames 30
```

Training retains the pretrained checkpoint as `baseline.pt`. Testing refuses
incomplete held-out annotations and reports precision, recall, mAP50, mAP50-95
and class support; baseline evaluation accounts for COCO's different bus/truck
IDs. Replay exports compatible detections, with unavailable safety scores
explicitly null: video alone supplies no calibrated metric distance, motion or
ego speed. See [the replay contract](docs/REPLAY_INTERFACE.md) and
[the implementation and verification record](docs/VLOG_WORKFLOW_REVIEW.md) for
the observed dataset blockers, full commands, prerequisites and actual checks.
