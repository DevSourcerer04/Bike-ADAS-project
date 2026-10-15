# Real-Time Multi-Modal Safety Score Assessment for Motorcycle Rider Assistance Systems

Code for a real-time multi-modal safety score assessment system for motorcycle rider assistance, developed as a research project (M.Tech thesis work).

The system fuses a camera and LiDAR (plus IMU/GPS when available) to detect and track surrounding road users, estimate their metric distance and closing speed, build a directed scene graph around the ego-motorcycle, and output a continuous real-time **safety score from 0 (maximum danger) to 100 (fully safe)** together with rider-facing recommendations.

It runs on two kinds of input:

| Mode | Data | Flag |
|------|------|------|
| **KITTI** (used for all results in the thesis) | KITTI *Raw synced* sequences: camera + Velodyne LiDAR + OXTS GPS/IMU | `--kitti` |
| **Device session** (extension, not part of the thesis evaluation) | Recordings from a custom on-bike Raspberry Pi rig: camera, LiDAR, IMU, optional GPS | `--session` |

> **Why KITTI for a motorcycle system?** No public multi-modal dataset recorded from a motorcycle exists. The traffic hazards (pedestrians, cut-ins, tailgating, oncoming lane encroachment), TTC physics and fusion geometry are platform-independent, so KITTI is used to develop and validate the perception and safety-reasoning pipeline. See the thesis (Chapters 1 and 3) and the limitations in §12.

---

## 1. Pipeline overview

```
 camera frame ─► Detector (YOLOv8x) ─────────► ByteTracker ──────────┐
 camera frame ─► DepthEstimator (Depth Anything V2 ViT-L) ───────────┤
 LiDAR points ─► projection to image plane ──────────────────────────┼─► LiDAR–camera late fusion
                                                                      │   + consistency validation
 ego speed (OXTS / IMU / optical flow) ───────────────────────────────┘          │
                                                                                   ▼
                                       directed scene graph (NetworkX DiGraph) ─► Reactive safety evaluator ─► score 0–100
                                                                                   ▲                              + recommendations
        IMU / GPS ─► RiderStateEstimator + RoadContextAnalyser ─► RiderSafetyAdvisor ┘
```

The five stages (thesis Chapters 4–7):

1. **Detection and depth**: YOLOv8x detects pedestrians, bicycles, cars, motorcycles, buses and trucks (confidence ≥ 0.35, NMS IoU 0.5). Depth Anything V2 (ViT-L) produces a dense depth map, scale-recovered against LiDAR.
2. **Tracking**: a ByteTrack-style two-pass tracker (high-confidence 0.6, low-confidence 0.1, confirmed after 3 hits, lost tracks kept 30 frames) with per-track Kalman filtering.
3. **Fusion**: per object, distance comes from LiDAR points in a shrunk box region, the neural depth map and a geometric size-based fallback, merged by confidence weighting and smoothed by a per-object 1-D Kalman filter. A consistency validator (`SensorFusionValidator`) checks LiDAR-vs-visual distance (2 m tolerance), point density and object dimensions, and lowers confidence on disagreement.
4. **Scene graph**: an ego node at the origin and one node per object; ego→object edges carry distance, angular zone, closing speed, time-to-collision (TTC), travel direction (same-direction / oncoming / crossing), lane encroachment fraction and a risk score. Oncoming vehicles in their own lane get a risk discount; encroaching ones don't.
5. **Reactive safety evaluator**: tiered, gate-based violation checks (several conditions must hold together), non-linear penalties, an asymmetric EMA for temporal stability and a speed-adaptive traffic-density model.

### How the score is computed (summary)

- Violations: critical proximity (< 2 m), critical TTC (< 1.5 s), warning TTC (1.5–2.5 s *and* inside the safe following distance), tailgating (front, < 4 m, approaching, TTC < 2.5 s), high closing speed (> 8 m/s above ego speed), pedestrian proximity (< 6 m), cut-in, lane encroachment.
- Penalty = base penalty × severity × min(class weight × direction weight, 2.0).
- Score smoothing: asymmetric EMA, α = 0.60 when the score is falling and 0.90 when recovering; 1.5 points of recovery per clean frame.
- Traffic density is only counted inside a bubble of radius max(15 m, 2 s × ego speed) and can't push the score below 60 on its own.
- Risk levels: **Safe** 85–100 · **Caution** 70–84 · **Warning** 50–69 · **Danger** 25–49 · **Critical** 0–24. Recommendations are generated only at Warning or worse, to avoid alert fatigue.

---

## 2. Repository layout

```
motorcycle-safety-score/          (repository root; name it however you like)
├── README.md
├── requirements.txt
├── .gitignore
│
├── run.py                        # ← entry point
├── config.py                     # tunable parameters; calibration is written in at runtime
│
├── perception.py                 # YOLOv8x detector, ByteTrack tracker, depth, ego-motion
├── fusion_updated.py             # LiDAR–camera fusion + consistency validation
├── scene_graph.py                # directed scene graph, lane geometry, encroachment
├── safety_engine_updated.py      # reactive safety evaluator and score
├── imu_rider_safety.py           # IMU/GPS rider state, road context, advisor, overlay
│
├── device_loader.py              # loader for sessions recorded on the Pi rig
├── kitti_loader.py               # loader for KITTI Raw (and Object) data
│
└── data/                         # NOT in git (see .gitignore) – you create this
    ├── kitti/
    │   └── 2011_09_26/
    │       ├── calib_cam_to_cam.txt
    │       ├── calib_velo_to_cam.txt
    │       ├── calib_imu_to_velo.txt
    │       └── 2011_09_26_drive_0009_sync/
    │           ├── image_02/data/0000000000.png ...
    │           ├── velodyne_points/data/0000000000.bin ...
    │           └── oxts/
    │               ├── timestamps.txt
    │               └── data/0000000000.txt ...
    └── sessions/
        └── session_001/          # one folder per device recording
            ├── frames/           000001.jpg, 000002.jpg, ...
            ├── lidar/            000001_rotating.bin, 000002_rotating.bin, ...
            ├── imu.csv
            ├── gps.csv           (optional)
            └── calib.txt         (optional but strongly recommended)
```

> **Important:** all `.py` files live in the **same folder** (no sub-packages). `fusion_updated.py` and `safety_engine_updated.py` keep their `_updated` names because other files import them by that name. Don't rename them without updating the imports in `run.py` and `imu_rider_safety.py`.

---

## 3. What each file does

| File | Purpose | Main classes / functions |
|------|---------|--------------------------|
| `run.py` | Unified entry point. Parses options, loads a KITTI sequence or device session, runs the pipeline per frame, shows the live window (main view, scene-graph bird's-eye view, HUD with Scene / Rider / Safety scores), saves video/screenshots, prints a summary. | `EgoRiderPipeline`, `run_kitti_session`, `run_device_session` |
| `config.py` | Central parameters: models, camera intrinsics, LiDAR→camera extrinsics, detection/tracking/depth/fusion settings, class dimensions, risk weights, penalties, risk levels, visualization, performance. Loaders overwrite `CAMERA` and `LIDAR_TO_CAMERA` at runtime. | `MODEL`, `CAMERA`, `DETECTION`, `TRACKING`, `FUSION`, `RISK_FIELD`, `PENALTIES`, … |
| `perception.py` | Object detection (YOLOv8 via `ultralytics`), ByteTrack-style tracking with Kalman state, monocular depth (Depth Anything V2 via `transformers`, crude fallback if unavailable), ego-motion from optical flow. | `Detector`, `Detection`, `ByteTracker`, `TrackedObject`, `DepthEstimator`, `EgoMotionEstimator` |
| `fusion_updated.py` | Projects LiDAR into the image, extracts per-object distance, fuses LiDAR / neural / geometric estimates with confidence weights, validates cross-sensor consistency, Kalman-smooths distance and closing speed. | `LiDARCameraFusion`, `SensorFusionValidator` |
| `scene_graph.py` | Builds the per-frame directed graph (NetworkX); computes zone, closing speed, TTC, travel direction, lane encroachment and risk; query helpers. | `SceneGraphManager` (`get_approaching_objects`, `get_objects_in_zone`, `get_closest_objects`), `LANE_HALF_WIDTH_M` |
| `safety_engine_updated.py` | Gate-based violation detection, penalties, asymmetric-EMA score, density model, risk level, recommendations. | `ReactiveSafetyEvaluator`, `SafetyReport` |
| `imu_rider_safety.py` | Rider-centric layer: IMU/GPS data classes, speed / lean / heading-rate / stability estimation, road-surface context from LiDAR, final verdict and suggestions, HUD overlay. Also runs a simulated demo: `python imu_rider_safety.py --demo`. | `IMUFrame`, `GPSFrame`, `SensorPacket`, `RiderStateEstimator`, `RoadContextAnalyser`, `RiderSafetyAdvisor`, `render_rider_overlay` |
| `device_loader.py` | Reads a recorded Pi session and time-aligns images, LiDAR scans, IMU (and GPS) into `SensorPacket`s; unit conversion for gyro/accel. | `DeviceDataLoader`, `DeviceCalibration` |
| `kitti_loader.py` | Reads KITTI Raw (or Object) data, parses calibration, updates `config`, converts OXTS records to IMU/GPS frames. `python kitti_loader.py` runs a quick self-test. | `KittiDataLoader`, `KittiCalibration`, `auto_detect_kitti_dataset` |

---

## 4. Requirements

**Hardware**
- A CUDA-capable NVIDIA GPU is strongly recommended. The thesis results were produced on an NVIDIA GPU with CUDA and FP16, at roughly 14–19 FPS with the full pipeline active. On CPU the pipeline runs but very slowly (`--no-gpu` forces CPU).
- A display. The viewer uses OpenCV windows (`cv2.imshow`), so it can't run headless as written.

**Software**
- Python 3.9 or newer (imports verified on 3.12).
- Packages in `requirements.txt`.
- Internet access on the **first** run to download model weights (§6).

---

## 5. Installation

```bash
# 1. get the code
git clone https://github.com/<your-username>/<repo-name>.git
cd <repo-name>

# 2. create an isolated environment
python -m venv .venv
source .venv/bin/activate          # Windows:  .venv\Scripts\activate

# 3. install PyTorch FIRST, matching your CUDA version
#    pick the right command at https://pytorch.org/get-started/locally/
#    e.g. (CUDA 12.1):
pip install torch torchvision --index-url https://download.pytorch.org/whl/cu121

# 4. install everything else
pip install -r requirements.txt
```

Check that the GPU is visible:

```bash
python -c "import torch; print(torch.cuda.is_available())"
```

> `requirements.txt` installs `opencv-python` (GUI build). If `opencv-python-headless` is also installed, uninstall it, otherwise the window won't open.

---

## 6. Model weights (downloaded automatically)

No manual download is needed. The thesis used both models as released, with **no fine-tuning** (zero-shot).

| Model | How it's obtained | Size (approx.) | Source |
|-------|-------------------|----------------|--------|
| **YOLOv8x** (`yolov8x.pt`) | `ultralytics` downloads it on first use into the working directory | ~130 MB | https://github.com/ultralytics/ultralytics |
| **Depth Anything V2 Large** | `transformers` downloads `depth-anything/Depth-Anything-V2-Large-hf` into the HuggingFace cache (`~/.cache/huggingface`) | ~1.3 GB | https://huggingface.co/depth-anything/Depth-Anything-V2-Large-hf · https://github.com/DepthAnything/Depth-Anything-V2 |

If the depth model can't be downloaded, the code prints a warning and uses a much cruder fallback, and results will be worse. Make sure the first run has internet access. Weights are git-ignored; don't commit them.

---

## 7. Preparing the data

### 7.1 KITTI Raw (used in the thesis)

1. Go to the KITTI raw data page: **https://www.cvlibs.net/datasets/kitti/raw_data.php** (a free account/registration may be required to download).
2. For each drive, download **"synced+rectified data"**, and for the date download the **"calibration"** zip (`2011_09_26_calib.zip`).
3. Unzip both into the same folder so you get the layout in §2 (`data/kitti/2011_09_26/...`).

Sequences referred to in the thesis (all from `2011_09_26`): `drive_0001` (city), `drive_0015` (road), and `drive_0009` (urban intersection, 443 frames; used for the score plot in Fig. 7.1 and the system output in Fig. 9.2). KITTI's website groups drives into *City / Residential / Road* categories; on disk they're simply `date/date_drive_XXXX_sync`.

The loader reads `image_02` (left colour camera, PNG), `velodyne_points` and `oxts` (real ego speed and IMU/GPS). It looks for `calib_cam_to_cam.txt` in the sequence folder or the date folder.

> **Calibration note:** camera intrinsics come from `calib_cam_to_cam.txt`, but `calib_velo_to_cam.txt` is **not** parsed. The LiDAR→camera extrinsics come from the default matrix in `config.py`, which is the one for the `2011_09_26` recordings. Other KITTI dates will have slightly inaccurate LiDAR projection.

### 7.2 Device session (Raspberry Pi rig)

Create one folder per recording:

```
session_001/
├── frames/        camera images (.jpg / .jpeg / .png), zero-padded names: 000001.jpg
├── lidar/         point clouds, one per frame: 000001_rotating.bin (and/or 000001_point.bin)
├── imu.csv        IMU log
├── gps.csv        GPS log (optional)
└── calib.txt      calibration (optional, but distances are only approximate without it)
```

**LiDAR `.bin`**: raw `float32` array of shape `N × 4` (`x, y, z, intensity`), the same as KITTI Velodyne files. The file for a frame is found by matching the image name, e.g. `000001.jpg` ↔ `000001_rotating.bin`. Only one LiDAR stream is used per run: the default is the rotating LiDAR (`_rotating`); use `--lidar-suffix _point` for the point-LiDAR files, or `--lidar-suffix ""` if your files are just `000001.bin`.

**`imu.csv`**: header line required; timestamps in **nanoseconds**:

```
timestamp_ns,ax,ay,az,gx,gy,gz
```
Defaults: `ax/ay/az` in m/s², `gx/gy/gz` in rad/s. For other units pass `--gyro-degs` (deg/s) and/or `--accel-mg` (milli-g).

**`gps.csv`** (optional): header line required:

```
timestamp_ns,latitude,longitude,altitude,speed_mps,heading_deg,hdop
```

**`calib.txt`** (optional): plain `key: value` lines, either the flat format

```
fx: 600.0
fy: 600.0
cx: 640.0
cy: 360.0
lidar_to_camera: <12 floats, row-major 3x4 LiDAR→camera matrix>
```
or KITTI-style keys (`P2: ...`, `Tr_velo_to_cam: ...`). Lines starting with `#` are comments. Without this file the loader falls back to fx = fy = 600, cx = 640, cy = 360 and an identity LiDAR→camera transform, so fused distances will not be metrically reliable.

---

## 8. Running

```bash
# KITTI: first *_sync sequence found
python run.py --kitti data/kitti

# KITTI: reproduce the thesis sequence (443 frames), save annotated video
python run.py --kitti data/kitti --sequence 2011_09_26_drive_0009_sync --save-video out.mp4

# Device session
python run.py --session data/sessions/session_001

# Device session logged with other IMU units and plain lidar filenames
python run.py --session data/sessions/session_001 --gyro-degs --accel-mg --lidar-suffix ""

# CPU only
python run.py --kitti data/kitti --no-gpu
```

| Option | Meaning |
|--------|---------|
| `--kitti, -k PATH` | KITTI dataset root, i.e. the folder that contains `2011_09_26/` (use this **or** `--session`) |
| `--session, -s FOLDER` | Device session folder |
| `--sequence SEQ` | KITTI sequence, e.g. `2011_09_26_drive_0009_sync` (default: first one found) |
| `--gyro-degs` | IMU gyroscope was logged in deg/s |
| `--accel-mg` | IMU accelerometer was logged in milli-g |
| `--lidar-suffix SUFFIX` | LiDAR filename suffix (default `_rotating`; `""` for plain `000001.bin`) |
| `--max-frames N` | Stop after N frames |
| `--save-video OUT.mp4` | Write the annotated output to a video file |
| `--no-gpu` | Force CPU |

**Keyboard controls (in the video window):** `Q` quit · `P` pause/resume · `S` save a screenshot (`screenshot_#####.png` in the current folder). A session summary is printed in the terminal when the run ends.

Other entry points:
- `python kitti_loader.py`: self-test; looks for KITTI in `./data/kitti` (also `./kitti`, `~/datasets/kitti`, …) and loads a few frames.
- `python imu_rider_safety.py --demo`: simulated IMU demo of the rider layer, no data needed.

---

## 9. Configuration (`config.py`)

`config.py` is the only config module. `run.py`, `perception.py` and `kitti_loader.py` import it directly; `fusion_updated.py` and `safety_engine_updated.py` receive it as an argument. Calibration is pushed into it at runtime (`CAMERA`, `LIDAR_TO_CAMERA`), so don't treat the intrinsics in the file as final.

**Settings the code reads:** `MODEL`, `CAMERA`, `LIDAR_TO_CAMERA`, `CLASS_NAMES`, `TRACKED_CLASSES`, `CLASS_DIMENSIONS`, `DETECTION`, `TRACKING`, `DEPTH`, `FUSION` (only `enable_validation`, `distance_tolerance`, `dimension_tolerance`), `LIDAR`, `EGO_MOTION`, `RISK_FIELD` (class weights and front/side/rear weights), `SAFETY` (`initial_score` only), `PENALTIES`, `PENALTY_MULTIPLIERS`, `RISK_LEVELS`, `VISUALIZATION`, `COLORS`, `PERFORMANCE`.

**Present but not read anywhere** (changing them has no effect): `SCENE_GRAPH`, `SPATIAL_ZONES`, `MOTION`, `TEMPORAL`, `SAFETY_THRESHOLDS`, `EGO_VEHICLE`, `OUTPUT`, `KITTI`.

**Where the safety behaviour is actually tuned:** the violation thresholds and score dynamics from §1 are constants at the top of `safety_engine_updated.py` (TTC and distance gates, closing-speed excess, recovery rate, EMA alphas, density rules). Lane width and encroachment threshold are in `scene_graph.py` (`LANE_HALF_WIDTH_M`, `ENCROACHMENT_THRESH`). Edit those, not `config.py`, to change how the score reacts. Likewise the fusion confidence weights (LiDAR up to 0.9 depending on point count, neural depth 0.6, geometric 0.3) are set inside `fusion_updated.py`.

---

## 10. Results reported in the thesis

All evaluation is qualitative and on KITTI (no ground-truth safety scores exist for it):

- Normal urban driving keeps the score stable, roughly 80–95 (Safe to Caution); close-following drops it to about 65–80; pedestrians within 6 m and dense intersections push it into Warning/Danger; dense but orderly traffic settles around 65–80 and never below 60 from density alone.
- Fusion gives reliable distances within about 30 m; beyond that, LiDAR sparsity shifts weight to the neural depth estimate.
- Full pipeline speed: about 14–19 FPS on the evaluation GPU (FP16).

---

## 11. Additional Notes

- **One config, mutated at runtime.** Loaders write calibration into the shared `config` module, so create the pipeline *after* the loader has run (as `run.py` does).
- **`RealDevicePipeline` in `imu_rider_safety.py` is legacy.** `run.py` doesn't use it, and it constructs `Detector(config)`, `ByteTracker(config)`, etc., which no longer match the current constructors. Use `run.py`.
- **Device mode is an extension.** The thesis evaluates KITTI only. Without a `calib.txt`, device distances are approximate, and a proper camera-intrinsics and LiDAR→camera calibration for the rig is the biggest accuracy lever.
- **Parsing `calib_velo_to_cam.txt`** in `kitti_loader.py` would remove the `2011_09_26`-only extrinsics limitation.
- The **rider overlay** is shown only when real IMU data exists (device sessions, or KITTI sequences with `oxts/`).

---

## 12. Limitations and future work (from the thesis)

**Limitations**
- KITTI was recorded from a car (camera at about 1.65 m); a motorcycle camera sits at about 1.1–1.3 m, which changes apparent object sizes and distances.
- No fine-tuning of YOLOv8x or Depth Anything V2 on KITTI or motorcycle imagery.
- No ground-truth safety annotations, so evaluation is qualitative.
- Static LiDAR extrinsics: vibration-induced drift, worse on a motorcycle, is not modelled.

**Future work**
- Collect a motorcycle-perspective multi-modal dataset (camera + compact LiDAR + IMU).
- Fine-tune the detector (especially small, distant vulnerable road users) and adapt the depth model to metric scale.
- Lean-angle-aware risk scoring and braking-intensity modifiers.
- Short-horizon motion prediction to move from reactive to semi-predictive assessment.
- Onboard deployment (INT8 / TensorRT quantisation, a lighter depth model, Raspberry Pi-class hardware).
- Intersection and crossing-scenario modelling, e.g. with traffic-topology scene graphs.

---

## 13. Troubleshooting

| Symptom | Likely cause / fix |
|---------|--------------------|
| `config.py not found` | Run from the project folder; all `.py` files must sit together. |
| `[WARNING] Perception modules not fully available … IMU-only mode` | A dependency failed to import (`networkx`, `cv2`, …). Reinstall `requirements.txt`. |
| `[DepthEstimator] Could not load DepthAnything` | No internet on first run, or `transformers` older than 4.45. Fix and rerun; the fallback depth is much less accurate. |
| Very slow / low FPS | Running on CPU. Install the CUDA build of PyTorch (§5) and check `torch.cuda.is_available()`. |
| Window doesn't open / `cv2.imshow` error | Headless OpenCV installed, or no display. `pip uninstall opencv-python-headless`, then `pip install opencv-python`. |
| `Cannot read image` / no frames found | `frames/` must contain `.jpg`, `.jpeg` or `.png` files directly. |
| LiDAR file not found for a frame | Check `--lidar-suffix` matches your filenames (`000001_rotating.bin` vs `000001.bin`). |
| `No KITTI sequences found` | `--kitti` must point at the folder that *contains* `2011_09_26/`, not the date folder itself. |
| IMU values look wildly wrong | Pass `--gyro-degs` / `--accel-mg` if the logger didn't use rad/s and m/s². |

---

## 14. Citation and acknowledgements

If you use this work, please cite this repository (title and URL) and the datasets and models listed below.

Built on:
- [KITTI Vision Benchmark Suite](https://www.cvlibs.net/datasets/kitti/): Geiger, Lenz, Stiller, Urtasun
- [Ultralytics YOLOv8](https://github.com/ultralytics/ultralytics)
- [Depth Anything V2](https://github.com/DepthAnything/Depth-Anything-V2): Yang et al., NeurIPS 2024
- [ByteTrack](https://github.com/ifzhang/ByteTrack): Zhang et al., ECCV 2022
- [NetworkX](https://networkx.org/)
