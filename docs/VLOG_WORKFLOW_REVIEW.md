# Vlog detector workflow: faculty review record

Implemented locally on 2026-11-26 in `A:\adas\bike-adas-integrated`.
The workspace parent `A:\adas` is not a Git repository; the integrated repo
started clean at `7c1947f`. No commits, pushes, remote changes, Pi access,
dependency installations, training, model inference or weight/dataset downloads
were performed. The existing recorder, analysis modules and bridge remain intact.

## Files and responsibilities

| File | Purpose |
| --- | --- |
| `scripts/vlog_dataset.py` | Standard-library audit and atomic copy-based staging; strict CSV, metadata, label, path, source-ride and integrity checks. |
| `scripts/detector_workflow.py` | Train/test entry points with lazy dependencies, configuration from the existing YOLOv8x choice, local checkpoints, development validation, held-out evaluation, saved baseline and metrics. |
| `scripts/replay_detections.py` | Video/local Pi raw replay, detection class adapter, source timing, and explicit unavailable safety scores. |
| `scripts/check_vlog_workflow.py` | Repeatable temporary synthetic-image demo; no detector or training. `--output` optionally retains artifacts in a new directory. |
| `tests/test_vlog_dataset.py` | Ten annotation/staging checks, including malformed CSV, invalid labels, background conflicts, missing pairs and insufficient reviewed rides. |
| `tests/test_detector_workflow.py` | Twelve planning/evaluation contract checks, including held-out guards, integrity, baseline mapping and missing dependencies/weights. |
| `tests/test_replay_detections.py` | Four class, availability, recording-discovery and lazy-import checks. |
| `docs/REPLAY_INTERFACE.md` | Actual scorer/detection contracts and the exact missing metric-state bridge. |
| `README.md` | Short copyable faculty demo and later execution commands. |
| `docs/VLOG_WORKFLOW_REVIEW.md` | This implementation, observation and verification record. |

Existing ignore rules already cover `data/`, `outputs/`, model weights,
recordings and Python caches. No ignore-rule changes were necessary.

## Faculty demo: runnable now

Use the existing Python executable; this demo requires Python 3.10+ and no
third-party packages. The default fixture directory is automatically removed.

```powershell
Set-Location A:\adas\bike-adas-integrated
python scripts\vlog_dataset.py --help
python scripts\check_vlog_workflow.py
python scripts\vlog_dataset.py audit --source data\vlog_annotations --report outputs\vlog_audit.json
$LASTEXITCODE
```

The synthetic workflow must print PASS messages for staging 11 frames
(train 7, development validation 1, test 3), pending/exclude omission, whole-ride
grouping, unchanged source hashes, train/test planning, and malformed input
rejection. All ten synthetic source rides retain the fixed seven/three source
split. `ride_07` supplies development validation from inside the training portion.
The fixture includes one reviewed background without a source label: only its
staged copy gets an empty label, as permitted by the annotation-kit README.

The real audit is expected to return Python exit **2** and explain the source
problems below. That rejection is a useful demonstration of validation; it is
not a successful real dataset build. Inspect the JSON with:

```powershell
Get-Content outputs\vlog_audit.json
```

## Real read-only audit observations

The actual kit README, generator, manifests, review sheets, `classes.txt`,
YOLO export metadata and label files were inspected. `annotation_summary.json`
is historical; the audit derives current counts from actual files.

| Source ride | Fixed portion | Indexed images | Pending | Malformed review rows | Eligible |
| --- | --- | ---: | ---: | ---: | ---: |
| ride_01 | train | 42 | 28 | 14 | 0 |
| ride_02 | train | 42 | 42 | 0 | 0 |
| ride_03 | train | 42 | 42 | 0 | 0 |
| ride_04 | train | 42 | 42 | 0 | 0 |
| ride_05 | train | 42 | 42 | 0 | 0 |
| ride_06 | train | 42 | 42 | 0 | 0 |
| ride_07 | train | 42 | 42 | 0 | 0 |
| ride_08 | test | 42 | 42 | 0 | 0 |
| ride_09 | test | 42 | 42 | 0 | 0 |
| ride_10 | test | 27 | 27 | 0 | 0 |
| **Total** | **7 train / 3 test rides** | **405** | **391** | **14** | **0** |

There are zero well-formed `labeled`, `background` or `exclude` entries.
The 14 malformed rows have five cells under a four-column header. Their lines in
`frame_review_train.csv` are 2, 6, 9, 19, 23, 24, 26, 30, 33, 37, 40, 41, 42, 43.
Text such as `labeled` has landed in the wrong column; the audit does not infer
intent or repair the sheet.

All 405 indexed images exist. Ten label files are present, all under the
flat `labels/train/` layout and all associated with malformed reviews on
`ride_01`. The audit supports this flat export as well as the documented ride
subdirectory layout, and refuses ambiguous duplicate locations. The 33 boxes
have valid six-class-range IDs and normalized geometry: **ID 0: 21 boxes;
ID 1: 12; IDs 2-5: zero**. Their meanings remain **unverified**:

- `classes.txt`: person, bicycle, car, motorcycle, bus, truck.
- Export `data.yaml`: car, van, bus, person, bike, auto, animal.

That mismatch is the fifteenth audit error. No additional XML or ZIP class
metadata was found in the annotation directory. Do not rename the YAML classes
to force acceptance: establish the actual CVAT task/export class mapping and
review/re-export labels consistently. No source CSV, image, label or metadata
was edited in this implementation.
An independent before/after SHA-256 inventory confirmed all **566** real kit
files, including annotation media, remained byte-for-byte unchanged.

Missing labels on pending images are expected and do not turn them into
backgrounds. Reviewed eligible class support is zero for every class. Before
training, at least two distinct training source rides must have reviewed eligible
images, with boxes represented in both train and validation; a selected validation
ride cannot also supply training frames. None currently qualify.
Held-out testing is blocked by 42 pending reviews on `ride_08`, 42 on `ride_09`
and 27 on `ride_10`. Rebuild after annotation progresses; test execution requires
all designated test-frame decisions to be reviewed (or explicitly excluded),
eligible test images and object boxes. Partial test annotations can be staged
while training proceeds, but the test command refuses an incomplete test set.

## Later dataset, training and held-out testing

Resolve source issues through the annotation process first. The recommended
initial validation choice is `ride_07`, a separate source/creator, while keeping
the designated test rides unchanged. This is an explicit example, not an
automatic coverage decision; confirm usable reviewed class coverage before
freezing it. Choose fresh dataset/run directories each time.

```powershell
Set-Location A:\adas\bike-adas-integrated
python scripts\vlog_dataset.py audit --source data\vlog_annotations --report outputs\vlog_audit.json
python scripts\vlog_dataset.py build --source data\vlog_annotations --output data\vlog_yolo --val-rides ride_07 --dry-run
python scripts\vlog_dataset.py build --source data\vlog_annotations --output data\vlog_yolo --val-rides ride_07
python scripts\detector_workflow.py train --dataset data\vlog_yolo --model weights\yolov8x.pt --device cpu --epochs 50 --seed 42 --output outputs\vlog_train --dry-run
```

Audit/build use the standard library only. For **actual** train/test/replay, use
the repository's existing dependency workflow: create/activate an environment,
install PyTorch/torchvision suitable for the chosen CPU/CUDA device as described
in `analysis/README.md`, then install `analysis/requirements.txt`. No packages
were installed here. This environment has no `ultralytics` or `cv2`.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
# Install the suitable PyTorch/torchvision build first; see analysis/README.md.
python -m pip install -r analysis\requirements.txt
```

Obtain a trusted pretrained detector checkpoint separately and place it at
`weights\yolov8x.pt`, matching `analysis/config.py`'s existing model choice.
Pass another local `.pt` through `--model` if desired. Actual execution refuses
missing weights. Dry-run reports absent weights and does not load them.

```powershell
# LATER ONLY: device 0 requires CUDA; use --device cpu on a CPU machine.
python scripts\detector_workflow.py train --dataset data\vlog_yolo --model weights\yolov8x.pt --device 0 --epochs 50 --imgsz 640 --batch 4 --seed 42 --output outputs\vlog_train
python scripts\detector_workflow.py test --dataset data\vlog_yolo --checkpoint outputs\vlog_train\finetuned\weights\best.pt --baseline outputs\vlog_train\baseline.pt --device 0 --imgsz 640 --batch 4 --seed 42 --output outputs\vlog_test
```

Training copies the original pretrained weights to `baseline.pt`, records hashes,
parameters and dependency versions in `run_config.json`, and writes development
validation metrics to `metrics.json`. It never uses held-out test rides for model
selection. Testing writes precision, recall, mAP50, mAP50-95 and per-class box
support, with null metrics for classes without ground-truth support. The optional
COCO baseline evaluates exactly the same held-out frames via temporary copies
whose labels map six-class IDs to COCO IDs 0,1,2,3,5,7. Original labels are untouched.
Staged manifests carry source identities and file hashes; commands recheck
grouping and staged files and reconstruct runtime split paths.

These train/test entry points and mappings have contract/fixture verification.
No actual Ultralytics model execution or quantitative detector result is claimed.
The existing requirements file uses version ranges; run metadata records actual
versions later, but cross-machine bitwise reproducibility is not established.

## Later replay and safety boundary

```powershell
python scripts\replay_detections.py --video data\vlog_annotations\risk_clips\train\ride_01\ride_01_w000.mp4 --checkpoint weights\yolov8x.pt --output outputs\replay_baseline_plan --device cpu --max-frames 30 --dry-run
python scripts\replay_detections.py --video data\vlog_annotations\risk_clips\train\ride_01\ride_01_w000.mp4 --checkpoint outputs\vlog_train\finetuned\weights\best.pt --output outputs\vlog_replay --device cpu --max-frames 30
python scripts\replay_detections.py --recording data\real_runs\LOCAL_RUN --checkpoint weights\yolov8x.pt --output outputs\pi_replay --device cpu --max-frames 30
```

Replay dry-run also requires existing local video/checkpoint paths but does not
decode/load them. Pi mode needs an already copied recording with raw video,
`*_run_info.json` and `*_camera.jsonl`. It preserves recorder timestamps and lists
sensor-file presence without attempting uncalibrated fusion. It never contacts
the Pi. Ordinary video time is explicitly nominal frame/FPS time.

The adapter supports the actual `analysis.perception.Detection` constructor and
existing tracker class IDs, including person -> Pedestrian, bus -> 5, truck -> 7.
The scorer consumes a metric scene graph rather than raw detection boxes.
Missing calibrated per-object positions/velocities, ego speed and timing keep
`safety_score` and `risk_label` null, including frames with no detections. The
existing graph reads tracker pixel `velocity` as metric velocity; that must be
resolved before a sensor-aware adapter can call it. Vlogs have no LiDAR, TFmini,
IMU, metric motion or accepted risk ground truth. See `REPLAY_INTERFACE.md`.

## Commands actually verified

The following help commands each exited 0:

```powershell
python scripts\vlog_dataset.py --help
python scripts\vlog_dataset.py audit --help
python scripts\vlog_dataset.py build --help
python scripts\detector_workflow.py --help
python scripts\detector_workflow.py train --help
python scripts\detector_workflow.py test --help
python scripts\replay_detections.py --help
python scripts\check_vlog_workflow.py --help
```

| Executed command | Actual result |
| --- | --- |
| `python scripts\check_vlog_workflow.py` | Exit 0: clean synthetic audit/build, 11 staged frames, pending/exclude omitted, source hashes unchanged, train/test dry-runs exit 0, malformed-row audit exit 2. No training. |
| `python -m unittest discover -s tests -v` | 65 tests passed, including existing recorder/deployment tests and 26 new contract/staging tests. |
| `python -m unittest discover -s bridge -p 'test_*.py' -v` | 8 tests passed. |
| `python scripts\vlog_dataset.py audit --source data\vlog_annotations --report outputs\vlog_audit.json` | Python exit 2: 15 errors, counts above; read-only audit report saved under ignored outputs. |
| `python scripts\vlog_dataset.py build --source data\vlog_annotations --output data\vlog_yolo --val-rides ride_07 --dry-run` | Python exit 2: class/CSV problems, unreviewed validation ride and no eligible remaining training ride; no output dataset created. |
| `git diff --check` | Exit 0; no whitespace errors. |
| `git check-ignore data/vlog_annotations/classes.txt outputs/vlog_audit.json weights/example.pt recordings/example.avi` | All four representative paths ignored. |

Compilation also exited 0:

```powershell
python -m py_compile scripts\vlog_dataset.py scripts\detector_workflow.py scripts\replay_detections.py scripts\check_vlog_workflow.py tests\test_vlog_dataset.py tests\test_detector_workflow.py tests\test_replay_detections.py
```

After the final source-integrity checks were added, the synthetic demo and
`python -m unittest discover -s tests -p test_vlog_dataset.py -v` were run again;
the demo and all ten dataset checks passed. The final real audit was regenerated
and confirmed the same counts and 15 errors. The independent source-file snapshot
comparison also passed for all 566 files.

Python audit/build exit codes were also confirmed through `subprocess.run`
because the PowerShell tool wrapper can report a generic nonzero shell status.
Individual test modules were run during implementation; full-suite totals above
include them and supersede intermediate counts. Replay tests verify mapping,
availability and dry-run contracts, not codec/model inference. Detector tests
exercise metric formatting and baseline label mapping with fixtures, not model
quality. Real-data training, real-data evaluation, decoded replay inference,
hardware capture, calibration and risk-label evaluation remain deferred.

Planner decisions: confirm `ride_07` for development validation after coverage
review, and resolve the CVAT seven-class/six-class conflict through verified
re-export and review. Recommended order: repair the annotation workflow and
review at least two training rides, freeze the grouped validation plan, train,
finish held-out annotations, then compare baseline and fine-tuned checkpoint.
Keep calibrated sensor scoring as a separate next phase; do not substitute
invented sensor inputs or visual risk drafts.
