# Bike ADAS Integrated

This project will combine the tested Raspberry Pi recorder at
`/home/bikepi/bike_adas` with the motorcycle safety analysis pipeline from
[ayaz314271/motorcycle-safety-score](https://github.com/ayaz314271/motorcycle-safety-score).
The bridge will eventually turn recorded camera and sensor data into explicitly
timed, calibrated inputs for offline analysis.

Phase 1 is complete: a separate local Git repository, an unchanged copy of the
tracked analysis project, a static code audit, and an integration plan. Pi
recorder source and bridge implementation have not been added. The local
`A:/adas/main.py` recorder was inspected as a reference only; it is outside the
source repository and has not been verified against the tested Pi installation.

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
|-- pi_recorder/                # Reserved for selected tested Pi source files
|-- bridge/                     # Reserved for adapters and alignment logic
|-- configs/                    # Reserved for measured calibration/session configuration
|-- docs/
|   |-- SOURCE_PROVENANCE.md
|   |-- CODE_AUDIT.md
|   `-- INTEGRATION_PLAN.md
|-- data/                       # Local recordings/datasets; ignored except .gitkeep
`-- outputs/                    # Generated artifacts; ignored except .gitkeep
```

Read [SOURCE_PROVENANCE](docs/SOURCE_PROVENANCE.md) for the exact source commit
and file hashes, [CODE_AUDIT](docs/CODE_AUDIT.md) for observed behavior and
defects, and [INTEGRATION_PLAN](docs/INTEGRATION_PLAN.md) for the proposed bridge.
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

No packages have been installed, model weights downloaded, or full pipeline run
for Phase 1. There is no remote and no integration commit yet. Later phases will
copy selected source from the tested Pi installation, implement the bridge, and
test locally before preparing a final push.

Original authorship and acknowledgements remain in the copied files and in
`analysis/README.md`. No tracked license or separate notice file was present in
the source snapshot; this repository does not add a license for upstream work.
