# Saved video replay and scorer boundary

Run from `A:\adas\bike-adas-integrated` in PowerShell. Help and dry-run use the
standard library. Actual detection needs the existing environment installed from
`analysis/requirements.txt`, a locally supplied YOLO detection `.pt`, and saved
video. This phase does not install dependencies or download models.

```powershell
python scripts/replay_detections.py --help
python scripts/replay_detections.py --video data/vlog_annotations/risk_clips/train/ride_01/ride_01_w000.mp4 --checkpoint weights/yolov8x.pt --output outputs/replay_plan --max-frames 30 --device cpu --dry-run
python scripts/replay_detections.py --video data/vlog_annotations/risk_clips/train/ride_01/ride_01_w000.mp4 --checkpoint weights/yolov8x.pt --output outputs/replay_baseline --max-frames 30 --device cpu
# Or supply the trained six-class checkpoint:
python scripts/replay_detections.py --video PATH_TO_LOCAL_VIDEO.mp4 --checkpoint outputs/vlog_train/finetuned/weights/best.pt --output outputs/replay_finetuned --device 0
# A copied Pi run must contain *_run_info.json, its raw_video, and *_camera.jsonl:
python scripts/replay_detections.py --recording data/real_runs/LOCAL_RUN --checkpoint weights/yolov8x.pt --output outputs/replay_pi --device cpu
```

Choose a fresh output directory for each execution. A dry-run validates local
files and recording metadata, prints the plan, and writes nothing. It deliberately
does not verify that checkpoint bytes are a usable model or decode video.
The real command refuses missing local checkpoints and unsupported model class
metadata; it has no mock detector fallback. Standard COCO-80 and exactly the
expected six-class order are supported. Checkpoint contents must be trusted.

`detections.jsonl` contains one record per decoded frame, including empty frames.
Boxes are pixel `[x1,y1,x2,y2]`, with `confidence`, canonical scorer `class_id`
and `class_name`, plus original source ID/name and six-class dataset ID. The map is:

| Dataset ID/name | Existing scorer ID/name | COCO source ID |
| --- | --- | --- |
| 0 person | 0 Pedestrian | 0 |
| 1 bicycle | 1 Bicycle | 1 |
| 2 car | 2 Car | 2 |
| 3 motorcycle | 3 Motorcycle | 3 |
| 4 bus | 5 Bus | 5 |
| 5 truck | 7 Truck | 7 |

`summary.json` records source paths, checkpoint/video hashes, thresholds, device,
seed, frame count and class mapping. For ordinary video, elapsed time is explicitly
nominal `frame_index / container_fps`; it is not a sensor timestamp or precise
exposure time. UTC remains null. For Pi raw replay, ordinals and dimensions are
checked against the camera JSONL, and actual recorded `elapsed_s` and `ts_utc`
are preserved with source-line references. Unbounded Pi replay checks the decoded
frame count against the log. `--max-frames` is an explicit partial replay.
Existing range and IMU files are listed as present but are not fused or changed.
The recorder and its services are untouched.

## Actual existing interface and exact remaining gap

`analysis/perception.py:Detection` takes `bbox` (NumPy pixel array), `confidence`,
`class_id`, `class_name`, and optionally `center`/`embedding`. The lazy
`to_perception_detection(record)` adapter creates that actual class, so exported
detections can feed the existing `ByteTracker.update(List[Detection])`. Importing
the adapter requires the analysis dependencies; audit/help/dry-run do not.

The scorer does **not** take 2D detection dictionaries.
`ReactiveSafetyEvaluator(config).evaluate(graph, scene_summary=None,
ego_speed_mps=...)` in `analysis/safety_engine_updated.py` expects a NetworkX
directed graph with `ego` and object nodes and ego-to-object edges. It reads
metric distance, TTC, relative closing velocity, zone, risk fields, lateral
position, travel direction and encroachment. Object nodes carry the canonical
class name. `SceneGraphManager.update(tracked_objects, ego_speed_mps,
ego_heading_rate_dps)` builds these edges from metric object state.

The missing bridge is time-aligned, calibrated per-object metric positions and
metric velocities plus measured ego speed. A specific implementation issue needs
resolution before wiring: the current scene graph reads `obj.velocity` (the box
tracker computes pixel velocity) rather than `obj.velocity_3d`. Passing box tracks
directly would mix units. `TrackedObject.position_3d` initially defaults to None.
The new replay therefore stops at compatible detections. Every frame carries
`safety.status="unavailable"`, `safety_score=null`, `risk_label=null` and the
required missing inputs, including when no detections are found.

Vlog imagery has no LiDAR, TFmini, IMU, ego-speed or risk ground truth. Pixel
motion and pretrained monocular depth are not measured metric distances. Pi
RPLIDAR A1 planar scans and TFmini single-beam distances are not KITTI 3D clouds
or automatically object ranges. Reusing `bridge/build_session_index.py` can retain
causal host-stamp references, but it does not supply calibration, object-level
range association, metric kinematics or measured absolute speed. Raw replay's
camera times preserve these limitations; they do not resolve them.

The later sensor adapter must load actual records without invented defaults,
measure intrinsics/extrinsics and sensor axes, apply freshness/validity gates,
associate range with detections, estimate metric object motion in a consistent
coordinate frame, and supply measured ego speed. Rider scoring additionally
requires actual calibrated IMU/GPS input and road context. Any risk-label
evaluation requires independently reviewed labels; draft visual risk labels are
not consumed here.
