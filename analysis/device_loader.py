"""
device_loader.py  –  Loader for data collected by the custom on-bike device
============================================================================
Expected folder layout produced by the Raspberry Pi recorder:

    session_folder/
        frames/          ← camera images  (*.jpg  or  *.png, zero-padded names)
        lidar/           ← point clouds   (*_rotating.bin  and/or  *_point.bin)
        imu.csv          ← IMU log
        gps.csv          ← GPS log  (optional)
        calib.txt        ← sensor calibration  (optional, KITTI-style)

All timestamps in the CSV files are in nanoseconds (integer).
Images and .bin files are named with a zero-padded frame index, e.g.
    000001.jpg  /  000001_rotating.bin

imu.csv column order  (header line expected):
    timestamp_ns, ax, ay, az, gx, gy, gz
    Units:  ax/ay/az in m/s²,  gx/gy/gz in rad/s

gps.csv column order  (header line expected):
    timestamp_ns, latitude, longitude, altitude, speed_mps, heading_deg, hdop

If the person collecting data uses different units (e.g. deg/s for gyro,
or milli-g for accel) pass  gyro_in_degs=True / accel_in_mg=True  when
constructing DeviceDataLoader.
"""

from __future__ import annotations

import os
import csv
import math
import numpy as np
import cv2
from pathlib import Path
from typing import Optional, List, Tuple, Dict
from dataclasses import dataclass, field

# ── re-use IMU/GPS dataclasses from the new module ──────────────────────────
try:
    from imu_rider_safety import IMUFrame, GPSFrame, SensorPacket
except ImportError:
    # Inline fallbacks so this file is self-contained if needed
    @dataclass
    class IMUFrame:
        timestamp: float
        accel_x: float = 0.0; accel_y: float = 0.0; accel_z: float = 9.81
        gyro_x:  float = 0.0; gyro_y:  float = 0.0; gyro_z:  float = 0.0
        mag_x:   float = 0.0; mag_y:   float = 0.0; mag_z:   float = 0.0
        temp:    float = 25.0

    @dataclass
    class GPSFrame:
        timestamp: float
        latitude: float = 0.0; longitude: float = 0.0; altitude: float = 0.0
        speed_mps: float = 0.0; heading_deg: float = 0.0; hdop: float = 99.0

    @dataclass
    class SensorPacket:
        timestamp_ns: int
        image: np.ndarray
        lidar_points: np.ndarray
        imu: IMUFrame
        gps: Optional[GPSFrame] = None
        imu_buffer: List[IMUFrame] = field(default_factory=list)


# ─────────────────────────────────────────────────────────────────────────────

class DeviceCalibration:
    """
    Reads a simple key: value calibration file.
    Supports both KITTI-style (P2, Tr_velo_to_cam) and a minimal
    flat format the Pi logger can write:

        fx: 600.0
        fy: 600.0
        cx: 640.0
        cy: 360.0
        lidar_to_camera: 7.5e-3 -9.9e-1 ... (12 floats, row-major 3x4)
    """

    def __init__(self, calib_path: Optional[str] = None):
        self.fx = 600.0
        self.fy = 600.0
        self.cx = 640.0
        self.cy = 360.0
        self.lidar_to_camera = np.eye(4)   # identity = no transform by default

        if calib_path and os.path.exists(calib_path):
            self._parse(calib_path)
            print(f"[DeviceCalibration] Loaded from {calib_path}")
        else:
            print("[DeviceCalibration] calib.txt not found — using defaults. "
                  "Distances will be approximate.")

    def _parse(self, path: str):
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                key, _, rest = line.partition(':')
                key = key.strip()
                nums = [float(x) for x in rest.split() if x]
                if not nums:
                    continue
                if key == 'fx':   self.fx = nums[0]
                elif key == 'fy': self.fy = nums[0]
                elif key == 'cx': self.cx = nums[0]
                elif key == 'cy': self.cy = nums[0]
                elif key in ('lidar_to_camera', 'Tr_velo_to_cam', 'Tr_velo_cam'):
                    arr = np.array(nums[:12]).reshape(3, 4)
                    self.lidar_to_camera[:3, :] = arr
                elif key == 'P2':
                    # KITTI-style projection matrix — extract intrinsics
                    P = np.array(nums[:12]).reshape(3, 4)
                    self.fx = P[0, 0]; self.fy = P[1, 1]
                    self.cx = P[0, 2]; self.cy = P[1, 2]

    @property
    def intrinsic_matrix(self) -> np.ndarray:
        return np.array([[self.fx, 0, self.cx],
                         [0, self.fy, self.cy],
                         [0, 0, 1]], dtype=np.float64)


# ─────────────────────────────────────────────────────────────────────────────

class DeviceDataLoader:
    """
    Loads a recorded session from the custom on-bike device.

    Parameters
    ----------
    session_path : str
        Root folder of the recording session.
    gyro_in_degs : bool
        Set True if the IMU CSV has gyro values in degrees/s (will convert).
    accel_in_mg : bool
        Set True if the IMU CSV has accel values in milli-g (will convert).
    lidar_suffix : str
        Filename suffix for the LiDAR .bin files.
        Default '_rotating' matches files like 000001_rotating.bin.
        Use '' if files are named just 000001.bin.
    """

    def __init__(
        self,
        session_path: str,
        gyro_in_degs: bool = False,
        accel_in_mg:  bool = False,
        lidar_suffix: str = '_rotating',
    ):
        self.root         = Path(session_path)
        self.gyro_scale   = math.pi / 180.0 if gyro_in_degs else 1.0
        self.accel_scale  = 9.81 / 1000.0   if accel_in_mg  else 1.0
        self.lidar_suffix = lidar_suffix

        # Sub-directories
        self.frames_dir = self._find_dir(['frames', 'images', 'image', 'camera'])
        self.lidar_dir  = self._find_dir(['lidar',  'velodyne', 'pointcloud'])

        # Load calibration
        calib_path = self.root / 'calib.txt'
        self.calib = DeviceCalibration(
            str(calib_path) if calib_path.exists() else None
        )

        # Load CSV streams
        self._imu_frames: List[IMUFrame] = []
        self._gps_frames: List[GPSFrame] = []
        self._load_imu()
        self._load_gps()

        # Build frame list (sorted by numeric index)
        self._frames = self._scan_frames()

        print(f"[DeviceLoader] Session : {self.root.name}")
        print(f"[DeviceLoader] Frames  : {len(self._frames)}")
        print(f"[DeviceLoader] IMU     : {len(self._imu_frames)} samples")
        print(f"[DeviceLoader] GPS     : {len(self._gps_frames)} fixes")
        if len(self._frames) == 0:
            raise FileNotFoundError(
                f"No frames found in {self.frames_dir}. "
                "Check the folder contains .jpg or .png files."
            )

        self._current = 0

    # ── directory helpers ────────────────────────────────────────────────────

    def _find_dir(self, candidates: List[str]) -> Optional[Path]:
        for name in candidates:
            p = self.root / name
            if p.is_dir():
                return p
        return None

    # ── frame scanning ───────────────────────────────────────────────────────

    def _scan_frames(self) -> List[Dict]:
        if self.frames_dir is None:
            return []

        exts = {'.jpg', '.jpeg', '.png'}
        img_files = sorted(
            [f for f in self.frames_dir.iterdir() if f.suffix.lower() in exts],
            key=lambda f: self._frame_id(f.stem)
        )

        frames = []
        for img in img_files:
            fid   = self._frame_id(img.stem)
            ts_ns = self._ts_from_name(img.stem)

            lidar_file = None
            if self.lidar_dir:
                # Try various naming patterns
                for candidate in [
                    self.lidar_dir / f"{img.stem}{self.lidar_suffix}.bin",
                    self.lidar_dir / f"{img.stem}.bin",
                    self.lidar_dir / f"{fid:06d}{self.lidar_suffix}.bin",
                    self.lidar_dir / f"{fid:06d}.bin",
                ]:
                    if candidate.exists():
                        lidar_file = candidate
                        break

            frames.append({
                'id':       fid,
                'ts_ns':    ts_ns,
                'image':    img,
                'lidar':    lidar_file,
            })

        return frames

    @staticmethod
    def _frame_id(stem: str) -> int:
        """Extract integer id from a filename stem like '000123' or '000123_rotating'."""
        digits = ''.join(c for c in stem.split('_')[0] if c.isdigit())
        return int(digits) if digits else 0

    @staticmethod
    def _ts_from_name(stem: str) -> int:
        """
        If the filename IS a timestamp (16+ digits) use it directly,
        otherwise return 0 (timestamps will come from CSV).
        """
        digits = ''.join(c for c in stem if c.isdigit())
        return int(digits) if len(digits) >= 16 else 0

    # ── CSV loaders ──────────────────────────────────────────────────────────

    def _load_imu(self):
        imu_path = self.root / 'imu.csv'
        if not imu_path.exists():
            print("[DeviceLoader] imu.csv not found — IMU features disabled.")
            return

        with open(imu_path, newline='') as f:
            reader = csv.reader(f)
            header = next(reader, None)   # skip header
            for row in reader:
                if not row or row[0].startswith('#'):
                    continue
                try:
                    v = [float(x) for x in row]
                    self._imu_frames.append(IMUFrame(
                        timestamp = v[0] / 1e9,              # ns → seconds
                        accel_x   = v[1] * self.accel_scale,
                        accel_y   = v[2] * self.accel_scale,
                        accel_z   = v[3] * self.accel_scale,
                        gyro_x    = v[4] * self.gyro_scale,
                        gyro_y    = v[5] * self.gyro_scale,
                        gyro_z    = v[6] * self.gyro_scale,
                        mag_x     = v[7]  if len(v) > 7  else 0.0,
                        mag_y     = v[8]  if len(v) > 8  else 0.0,
                        mag_z     = v[9]  if len(v) > 9  else 0.0,
                        temp      = v[10] if len(v) > 10 else 25.0,
                    ))
                except (ValueError, IndexError):
                    continue

    def _load_gps(self):
        gps_path = self.root / 'gps.csv'
        if not gps_path.exists():
            return

        with open(gps_path, newline='') as f:
            reader = csv.reader(f)
            next(reader, None)   # skip header
            for row in reader:
                if not row or row[0].startswith('#'):
                    continue
                try:
                    v = [float(x) for x in row]
                    self.gps_frames.append(GPSFrame(
                        timestamp   = v[0] / 1e9,
                        latitude    = v[1],
                        longitude   = v[2],
                        altitude    = v[3] if len(v) > 3 else 0.0,
                        speed_mps   = v[4] if len(v) > 4 else 0.0,
                        heading_deg = v[5] if len(v) > 5 else 0.0,
                        hdop        = v[6] if len(v) > 6 else 99.0,
                    ))
                except (ValueError, IndexError):
                    continue

    # ── data access ──────────────────────────────────────────────────────────

    def __len__(self) -> int:
        return len(self._frames)

    def __getitem__(self, idx: int) -> SensorPacket:
        info = self._frames[idx]

        # Image
        img_bgr = cv2.imread(str(info['image']))
        if img_bgr is None:
            raise IOError(f"Cannot read image: {info['image']}")
        image_rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)

        # Timestamp — prefer filename-encoded ns, else derive from IMU clock
        ts_ns = info['ts_ns']
        if ts_ns == 0 and self._imu_frames:
            # Approximate: use frame index × average IMU period
            avg_dt_ns = int(1e9 / 10)   # assume 10 Hz camera
            ts_ns = int(self._imu_frames[0].timestamp * 1e9) + idx * avg_dt_ns

        ts_s = ts_ns / 1e9

        # LiDAR
        lidar = self._load_lidar(info['lidar'])

        # IMU buffer: all samples between this frame and the previous one
        prev_ts = (self._frames[idx - 1]['ts_ns'] / 1e9
                   if idx > 0 else ts_s - 0.1)
        imu_buf = [f for f in self._imu_frames
                   if prev_ts < f.timestamp <= ts_s]

        # Most recent IMU sample
        imu_now = imu_buf[-1] if imu_buf else (
            IMUFrame(timestamp=ts_s) if not self._imu_frames
            else min(self._imu_frames, key=lambda f: abs(f.timestamp - ts_s))
        )

        # Closest GPS fix
        gps_now = None
        if self._gps_frames:
            gps_now = min(self._gps_frames, key=lambda g: abs(g.timestamp - ts_s))

        return SensorPacket(
            timestamp_ns = ts_ns,
            image        = image_rgb,
            lidar_points = lidar,
            imu          = imu_now,
            gps          = gps_now,
            imu_buffer   = imu_buf,
        )

    @staticmethod
    def _load_lidar(path: Optional[Path]) -> np.ndarray:
        if path is None or not path.exists():
            return np.zeros((0, 4), dtype=np.float32)
        pts = np.fromfile(str(path), dtype=np.float32)
        if pts.size % 4 != 0:
            # Try 3-column format (no intensity)
            if pts.size % 3 == 0:
                pts = pts.reshape(-1, 3)
                pts = np.hstack([pts, np.zeros((len(pts), 1), dtype=np.float32)])
                return pts
            return np.zeros((0, 4), dtype=np.float32)
        return pts.reshape(-1, 4)

    def get_next_packet(self) -> Optional[SensorPacket]:
        """Iterator-style access — returns None when exhausted."""
        if self._current >= len(self):
            return None
        pkt = self[self._current]
        self._current += 1
        return pkt

    def reset(self):
        self._current = 0

    def get_calibration(self) -> DeviceCalibration:
        return self.calib


# ─────────────────────────────────────────────────────────────────────────────
# Quick self-test
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    import sys
    if len(sys.argv) < 2:
        print("Usage: python device_loader.py <session_folder>")
        sys.exit(1)

    loader = DeviceDataLoader(sys.argv[1])
    print(f"\nLoaded {len(loader)} frames.")

    pkt = loader[0]
    print(f"Frame 0:")
    print(f"  Image     : {pkt.image.shape}")
    print(f"  LiDAR pts : {len(pkt.lidar_points)}")
    print(f"  IMU buf   : {len(pkt.imu_buffer)} samples")
    print(f"  GPS       : {pkt.gps}")
