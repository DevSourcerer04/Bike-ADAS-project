"""
imu_rider_safety.py  –  EgoRiderNet Real-Device Extension
==========================================================
Adds motorcycle-centric safety analysis on top of the existing
scene-graph pipeline, using live IMU + GPS + LiDAR + camera data
collected from the custom Raspberry Pi device on the bike.

New capabilities
----------------
1.  IMUReader          – parses raw IMU frames (MPU-6050 / ICM-42688 / similar)
2.  RiderStateEstimator – estimates speed, lean angle, heading, stability
3.  RoadContextAnalyser – detects surface quality & road geometry from lidar
4.  RiderSafetyAdvisor  – fuses scene graph + rider state → verdict + suggestions
5.  RealDevicePipeline  – drop-in replacement for EgoRiderNetKITTI.process_frame()
                          that accepts live sensor packets

Usage (standalone test)
-----------------------
    python imu_rider_safety.py --demo

Integration with existing system
---------------------------------
    from imu_rider_safety import RealDevicePipeline
    pipeline = RealDevicePipeline(config)
    verdict, vis = pipeline.process_packet(sensor_packet)

Sensor packet format
--------------------
SensorPacket(
    timestamp_ns   : int
    image          : np.ndarray  (H,W,3) RGB
    lidar_points   : np.ndarray  (N,4)   [x,y,z,intensity]
    imu            : IMUFrame    – see dataclass below
    gps            : GPSFrame | None
)
"""

from __future__ import annotations

import time
import math
import argparse
import numpy as np
from collections import deque
from dataclasses import dataclass, field
from typing import List, Dict, Tuple, Optional, Any
from enum import Enum


# ──────────────────────────────────────────────────────────────────────────────
# DATA CLASSES  (sensor primitives)
# ──────────────────────────────────────────────────────────────────────────────

@dataclass
class IMUFrame:
    """
    Single IMU measurement.

    Units
    -----
    accel_*   : m/s²  (raw, body frame)
    gyro_*    : rad/s (raw, body frame)
    mag_*     : µT    (optional)
    timestamp : seconds (float) or nanoseconds (int) – auto-detected
    temp      : °C    (optional)

    Body-frame convention (right-hand, bike nose = +X, right = +Y, up = +Z)
    """
    timestamp: float          # seconds
    accel_x: float = 0.0     # forward (+) / backward (-)
    accel_y: float = 0.0     # right (+) / left (-)
    accel_z: float = 9.81    # up (+)  – includes gravity at rest
    gyro_x: float  = 0.0     # roll rate  (positive = right lean)
    gyro_y: float  = 0.0     # pitch rate (positive = nose up)
    gyro_z: float  = 0.0     # yaw rate   (positive = turn right)
    mag_x: float   = 0.0
    mag_y: float   = 0.0
    mag_z: float   = 0.0
    temp: float    = 25.0


@dataclass
class GPSFrame:
    """Single GPS fix."""
    timestamp: float
    latitude: float  = 0.0
    longitude: float = 0.0
    altitude: float  = 0.0
    speed_mps: float = 0.0     # ground speed  m/s
    heading_deg: float = 0.0   # 0=North, 90=East
    hdop: float = 99.0         # horizontal dilution of precision


@dataclass
class SensorPacket:
    """Everything collected in one camera frame."""
    timestamp_ns: int
    image: np.ndarray                    # (H,W,3) RGB
    lidar_points: np.ndarray             # (N,4)  [x,y,z,intensity]
    imu: IMUFrame
    gps: Optional[GPSFrame] = None
    imu_buffer: List[IMUFrame] = field(default_factory=list)  # IMU frames since last packet


# ──────────────────────────────────────────────────────────────────────────────
# IMU READER  (parses CSV / binary streams from the Pi)
# ──────────────────────────────────────────────────────────────────────────────

class IMUReader:
    """
    Reads IMU data from:
    - CSV file  (offline replay)
    - Serial port  (live, not required for integration tests)
    - Numpy array  (unit tests / simulation)

    CSV column order (default):
        timestamp, ax, ay, az, gx, gy, gz[, mx, my, mz][, temp]
    """

    # Expected CSV columns
    COLUMNS = ['timestamp', 'ax', 'ay', 'az', 'gx', 'gy', 'gz']

    def __init__(self, source: str = None, accel_scale: float = 1.0,
                 gyro_scale: float = 1.0, time_unit: str = 'ns'):
        """
        Parameters
        ----------
        source     : path to CSV, or None for live injection
        accel_scale: multiply raw accel to get m/s²  (e.g. 9.81/1000 for milli-g)
        gyro_scale : multiply raw gyro to get rad/s  (e.g. π/180 for deg/s input)
        time_unit  : 'ns', 'us', 'ms', 's'
        """
        self.source = source
        self.accel_scale = accel_scale
        self.gyro_scale = gyro_scale
        self._time_divisors = {'ns': 1e9, 'us': 1e6, 'ms': 1e3, 's': 1.0}
        self.time_div = self._time_divisors.get(time_unit, 1e9)
        self._frames: List[IMUFrame] = []
        self._idx = 0

        if source:
            self._load_csv(source)

    # ------------------------------------------------------------------
    def _load_csv(self, path: str):
        """Load full CSV into memory for offline replay."""
        import csv, os
        if not os.path.exists(path):
            raise FileNotFoundError(f"IMU CSV not found: {path}")
        with open(path, newline='') as f:
            reader = csv.reader(f)
            header = next(reader, None)
            for row in reader:
                if not row or row[0].startswith('#'):
                    continue
                try:
                    vals = [float(v) for v in row]
                    ts = vals[0] / self.time_div
                    frame = IMUFrame(
                        timestamp=ts,
                        accel_x=vals[1] * self.accel_scale,
                        accel_y=vals[2] * self.accel_scale,
                        accel_z=vals[3] * self.accel_scale,
                        gyro_x=vals[4] * self.gyro_scale,
                        gyro_y=vals[5] * self.gyro_scale,
                        gyro_z=vals[6] * self.gyro_scale,
                        mag_x=vals[7] if len(vals) > 7 else 0.0,
                        mag_y=vals[8] if len(vals) > 8 else 0.0,
                        mag_z=vals[9] if len(vals) > 9 else 0.0,
                        temp=vals[10] if len(vals) > 10 else 25.0,
                    )
                    self._frames.append(frame)
                except (ValueError, IndexError):
                    continue
        print(f"[IMUReader] Loaded {len(self._frames)} frames from {path}")

    # ------------------------------------------------------------------
    def get_frames_until(self, timestamp_s: float) -> List[IMUFrame]:
        """Return all buffered frames up to (and including) timestamp_s."""
        result = []
        while self._idx < len(self._frames) and \
              self._frames[self._idx].timestamp <= timestamp_s:
            result.append(self._frames[self._idx])
            self._idx += 1
        return result

    # ------------------------------------------------------------------
    @staticmethod
    def from_numpy(timestamps: np.ndarray, accel: np.ndarray,
                   gyro: np.ndarray) -> 'IMUReader':
        """Create reader from numpy arrays (testing / simulation)."""
        reader = IMUReader()
        for i in range(len(timestamps)):
            reader._frames.append(IMUFrame(
                timestamp=float(timestamps[i]),
                accel_x=float(accel[i, 0]), accel_y=float(accel[i, 1]),
                accel_z=float(accel[i, 2]),
                gyro_x=float(gyro[i, 0]),  gyro_y=float(gyro[i, 1]),
                gyro_z=float(gyro[i, 2]),
            ))
        return reader


# ──────────────────────────────────────────────────────────────────────────────
# RIDER STATE ESTIMATOR
# ──────────────────────────────────────────────────────────────────────────────

@dataclass
class RiderState:
    """Estimated dynamic state of the motorcycle + rider."""
    timestamp: float

    # Kinematics
    speed_mps: float = 0.0          # estimated forward speed  m/s
    speed_kmh: float = 0.0          # convenience
    acceleration_mps2: float = 0.0  # longitudinal  m/s²

    # Orientation
    lean_angle_deg: float = 0.0     # roll  (+right / -left)
    pitch_angle_deg: float = 0.0    # pitch (+nose up)
    heading_rate_dps: float = 0.0   # yaw rate  deg/s

    # Derived
    turning_radius_m: float = float('inf')  # instantaneous
    lateral_g: float = 0.0                 # cornering g-force
    braking_g: float = 0.0                 # longitudinal g
    wobble_index: float = 0.0              # high-freq roll oscillation (0–1)

    # Status flags
    is_cornering: bool = False
    is_braking_hard: bool = False
    is_accelerating_hard: bool = False
    is_wobbling: bool = False
    is_too_fast_for_corner: bool = False
    is_leaning_critically: bool = False

    # Source reliability
    speed_source: str = 'imu'      # 'imu', 'gps', 'lidar_ego'


class RiderStateEstimator:
    """
    Estimates motorcycle dynamics from IMU (+ optional GPS).

    Algorithm
    ---------
    Speed   : integrates forward acceleration, drift-corrected by GPS when available.
              Falls back to optical-flow scale if GPS absent (future TODO).
    Lean    : complementary filter on accel + gyro_x.
    Pitch   : complementary filter on accel_y/z + gyro_y.
    Wobble  : RMS of high-pass filtered roll-rate signal.
    """

    # Complementary filter coefficient (higher = more gyro)
    CF_ALPHA = 0.98

    # Thresholds
    LEAN_CRITICAL_DEG      = 42.0   # beyond this = high risk of lowside
    LEAN_HIGH_DEG          = 32.0
    HARD_BRAKE_G           = 0.6    # > 0.6 g braking
    HARD_ACCEL_G           = 0.4
    FAST_CORNER_SPEED_MPS  = 15.0   # > 15 m/s in a corner is risky
    WOBBLE_RMS_THRESHOLD   = 0.12   # rad/s RMS after high-pass

    def __init__(self):
        self._last_ts = None
        self._speed   = 0.0           # m/s
        self._roll    = 0.0           # radians
        self._pitch   = 0.0

        # Wobble detection  (ring buffer of gyro_x)
        self._gyro_x_buf = deque(maxlen=20)  # ~0.5s at 40 Hz

        # Speed history for drift correction
        self._speed_history = deque(maxlen=100)

        # Low-pass accel for static lean estimation
        self._ax_lp = 0.0
        self._ay_lp = 0.0
        self._az_lp = 9.81
        LP = 0.05          # low-pass coefficient
        self._LP = LP

    # ------------------------------------------------------------------
    def update(self, imu_frames: List[IMUFrame],
               gps: Optional[GPSFrame] = None) -> RiderState:
        """
        Process a batch of IMU frames (since last camera frame).
        Returns the latest RiderState.
        """
        if not imu_frames:
            # Return last known state with stale timestamp
            return self._build_state(time.time())

        for frame in imu_frames:
            self._integrate(frame)

        latest = imu_frames[-1]

        # GPS speed override (more accurate)
        speed = self._speed
        speed_source = 'imu'
        if gps is not None and gps.hdop < 5.0:
            speed = gps.speed_mps
            speed_source = 'gps'
            # Correct IMU drift
            self._speed = speed

        self._speed_history.append(speed)

        state = self._build_state(latest.timestamp)
        state.speed_mps = speed
        state.speed_kmh = speed * 3.6
        state.speed_source = speed_source

        # Wobble
        state.wobble_index = self._compute_wobble()
        state.is_wobbling  = state.wobble_index > self.WOBBLE_RMS_THRESHOLD

        # Flags
        state.is_cornering          = abs(state.lean_angle_deg) > 8.0
        state.is_leaning_critically = abs(state.lean_angle_deg) > self.LEAN_CRITICAL_DEG
        state.is_braking_hard       = state.braking_g > self.HARD_BRAKE_G
        state.is_accelerating_hard  = state.acceleration_mps2 > (self.HARD_ACCEL_G * 9.81)
        state.is_too_fast_for_corner = (
            state.is_cornering and speed > self.FAST_CORNER_SPEED_MPS
        )

        return state

    # ------------------------------------------------------------------
    def _integrate(self, f: IMUFrame):
        """Integrate one IMU frame."""
        dt = 0.0
        if self._last_ts is not None:
            dt = f.timestamp - self._last_ts
        # Guard against bad dt
        dt = np.clip(dt, 0.0, 0.1)
        self._last_ts = f.timestamp

        # ── Speed (integrate forward accel, simple) ──────────────────
        # Remove gravity component projected on forward axis
        # At small lean angles: forward accel ≈ accel_x - 0 (gravity is on Z)
        forward_accel = f.accel_x
        self._speed += forward_accel * dt
        self._speed = max(0.0, self._speed)   # speed is non-negative for a bike

        # ── Low-pass accel for tilt estimation ───────────────────────
        k = self._LP
        self._ax_lp = k * self._ax_lp + (1 - k) * f.accel_x
        self._ay_lp = k * self._ay_lp + (1 - k) * f.accel_y
        self._az_lp = k * self._az_lp + (1 - k) * f.accel_z

        # ── Complementary filter: Roll (lean) ────────────────────────
        accel_roll = math.atan2(self._ay_lp,
                                math.sqrt(self._ax_lp**2 + self._az_lp**2))
        self._roll = (self.CF_ALPHA * (self._roll + f.gyro_x * dt)
                      + (1 - self.CF_ALPHA) * accel_roll)

        # ── Complementary filter: Pitch ───────────────────────────────
        accel_pitch = math.atan2(-self._ax_lp,
                                  math.sqrt(self._ay_lp**2 + self._az_lp**2))
        self._pitch = (self.CF_ALPHA * (self._pitch + f.gyro_y * dt)
                       + (1 - self.CF_ALPHA) * accel_pitch)

        # ── Buffer gyro_x for wobble ──────────────────────────────────
        self._gyro_x_buf.append(f.gyro_x)

    # ------------------------------------------------------------------
    def _compute_wobble(self) -> float:
        """High-pass filtered RMS of roll-rate (wobble detection)."""
        if len(self._gyro_x_buf) < 5:
            return 0.0
        arr = np.array(self._gyro_x_buf)
        mean = arr.mean()
        hp = arr - mean             # high-pass = remove DC (mean lean rate)
        return float(np.sqrt(np.mean(hp**2)))

    # ------------------------------------------------------------------
    def _build_state(self, ts: float) -> RiderState:
        """Build state from current filter values."""
        lean_deg     = math.degrees(self._roll)
        pitch_deg    = math.degrees(self._pitch)

        speed = self._speed
        g = 9.81

        # Lateral g  (centripetal during cornering)
        lateral_g_raw = self._ay_lp / g
        # At lean angle θ: lateral_g = tan(θ) (pure cornering)
        lateral_g_calc = math.tan(abs(self._roll))

        lateral_g = max(abs(lateral_g_raw), lateral_g_calc * 0.5)

        # Braking g  (negative forward accel in g)
        braking_g = max(0.0, -self._ax_lp / g)

        # Heading rate from gyro_z
        heading_rate_dps = 0.0
        if self._gyro_x_buf:
            heading_rate_dps = math.degrees(list(self._gyro_x_buf)[-1])

        # Turning radius  R = v / ω_z   (need yaw rate – approximated from lean)
        turning_radius = float('inf')
        if speed > 1.0 and abs(self._roll) > 0.05:
            # Lean-based turning radius:  R ≈ v² / (g * tan(θ))
            tan_lean = math.tan(abs(self._roll))
            if tan_lean > 1e-3:
                turning_radius = (speed ** 2) / (g * tan_lean)

        accel_mps2 = self._ax_lp

        return RiderState(
            timestamp=ts,
            speed_mps=speed,
            speed_kmh=speed * 3.6,
            acceleration_mps2=accel_mps2,
            lean_angle_deg=lean_deg,
            pitch_angle_deg=pitch_deg,
            heading_rate_dps=heading_rate_dps,
            turning_radius_m=turning_radius,
            lateral_g=lateral_g,
            braking_g=braking_g,
        )


# ──────────────────────────────────────────────────────────────────────────────
# ROAD CONTEXT ANALYSER  (uses lidar point cloud)
# ──────────────────────────────────────────────────────────────────────────────

@dataclass
class RoadContext:
    """Road surface and geometry information."""
    road_width_m: float = 6.0         # estimated drivable width
    has_obstacle_ahead: bool = False
    clearance_left_m: float = 3.0     # free space to the left
    clearance_right_m: float = 3.0    # free space to the right
    road_slope_deg: float = 0.0       # uphill (+) / downhill (-)
    # surface_roughness and is_rough_road removed: LiDAR-based roughness is
    # unreliable in urban environments.  At low speed, nearby parked vehicles
    # and truck bodies corrupt the ground-plane residuals to values near 1.0
    # even on perfectly smooth asphalt.  The calculation was producing more
    # false positives than genuine detections and has been removed entirely.
    # pothole_risk was removed earlier for the same reason.


class RoadContextAnalyser:
    """
    Extracts road geometry and surface quality from the LiDAR point cloud.

    Coordinate frame: Velodyne / sensor frame  (X=forward, Y=left, Z=up)
    """

    GROUND_Z_MIN = -2.5    # metres below sensor
    GROUND_Z_MAX = -0.3    # road surface range

    # Multi-frame confirmation: obstacle must persist for this many consecutive
    # frames before being reported.
    CONFIRM_FRAMES = 3

    # Obstacle-ahead: must be this far above z_median to count as a real object
    # (not just road camber or LiDAR noise).  Raised from 0.15 m to 0.40 m so
    # that parked cars on the road surface margin no longer fire the alert.
    OBSTACLE_Z_ABOVE_MEDIAN = 0.40   # metres

    # Minimum LiDAR returns inside the corridor to declare an obstacle
    OBSTACLE_MIN_POINTS = 8

    # Distance corridor: only flag objects between these depths (metres)
    OBSTACLE_DIST_MIN = 1.0
    OBSTACLE_DIST_MAX = 10.0         # was 5.0; kept tight but not dangerously short

    # Half-width of the corridor around the centreline (metres)
    OBSTACLE_HALF_WIDTH = 0.6        # was 0.8 (too wide — caught roadside objects)

    def __init__(self):
        self._history = deque(maxlen=5)
        self._obstacle_count = 0    # multi-frame confirmation for obstacle

    def analyse(self, lidar_points: np.ndarray) -> RoadContext:
        """
        Parameters
        ----------
        lidar_points : (N,4) float32  [x, y, z, intensity]

        Returns
        -------
        RoadContext
        """
        if lidar_points is None or len(lidar_points) < 50:
            return RoadContext()

        pts = lidar_points[:, :3]

        # ── 1. Isolate ground patch (forward 2-20 m, z near ground) ─────
        fwd_mask = (pts[:, 0] > 2.0) & (pts[:, 0] < 20.0)
        z_mask   = (pts[:, 2] > self.GROUND_Z_MIN) & (pts[:, 2] < self.GROUND_Z_MAX)
        ground   = pts[fwd_mask & z_mask]

        ctx = RoadContext()

        if len(ground) < 50:
            return ctx

        # ── 2. Robust ground plane: fit per x-strip medians ─────────────
        # Dividing into strips gives a better plane estimate than a single
        # global median on sloped roads.
        x_bins = np.linspace(2.0, 20.0, 6)
        strip_medians = []
        for i in range(len(x_bins) - 1):
            mask = (ground[:, 0] >= x_bins[i]) & (ground[:, 0] < x_bins[i+1])
            if mask.sum() >= 5:
                strip_medians.append(np.median(ground[mask, 2]))

        if not strip_medians:
            return ctx

        z_median = float(np.median(ground[:, 2]))

        # ── 3. Linear slope fit (forward direction) ──────────────────────
        A = np.vstack([ground[:, 0], np.ones(len(ground))]).T
        try:
            slope, intercept = np.linalg.lstsq(A, ground[:, 2], rcond=None)[0]
            ctx.road_slope_deg = math.degrees(math.atan(slope))
        except Exception:
            pass  # road_slope_deg stays 0.0

        # ── 4. Road slope ────────────────────────────────────────────────
        # Already computed above.
        # (Surface roughness removed: LiDAR ground-plane residuals are
        #  corrupted in urban traffic by nearby vehicle bodies passing
        #  through the ground Z filter, producing false roughness=1.0 readings
        #  even on smooth asphalt at low speed.)

        # ── 7. Lateral clearance ─────────────────────────────────────────
        obs_mask = (fwd_mask
                    & (pts[:, 0] < 15.0)
                    & (pts[:, 2] > z_median + 0.3))
        if np.any(obs_mask):
            obs    = pts[obs_mask]
            y_vals = obs[:, 1]
            left_obs  = y_vals[y_vals >  0.4]
            right_obs = y_vals[y_vals < -0.4]
            ctx.clearance_left_m  = float(left_obs.min())   if len(left_obs)  else 5.0
            ctx.clearance_right_m = float(-right_obs.max()) if len(right_obs) else 5.0

            # ── Obstacle-ahead: stricter gate ──────────────────────────────
            # Require (a) points well above the median ground plane (not just
            # noise / camber), (b) a minimum number of returns (not a single
            # reflection), and (c) confirmation across multiple frames.
            obstacle_corridor = (
                (pts[:, 0] > self.OBSTACLE_DIST_MIN) &
                (pts[:, 0] < self.OBSTACLE_DIST_MAX) &
                (np.abs(pts[:, 1]) < self.OBSTACLE_HALF_WIDTH) &
                (pts[:, 2] > z_median + self.OBSTACLE_Z_ABOVE_MEDIAN)
            )
            obstacle_now = int(np.sum(obstacle_corridor)) >= self.OBSTACLE_MIN_POINTS
            self._obstacle_count = self._obstacle_count + 1 if obstacle_now else 0
            ctx.has_obstacle_ahead = self._obstacle_count >= self.CONFIRM_FRAMES

        # ── 8. Road width ─────────────────────────────────────────────────
        ctx.road_width_m = float(np.clip(
            np.percentile(ground[:, 1], 95) - np.percentile(ground[:, 1], 5),
            2.0, 12.0
        ))

        self._history.append(ctx)
        return ctx


# ──────────────────────────────────────────────────────────────────────────────
# RIDER SAFETY ADVISOR  (fuses everything → verdict + suggestions)
# ──────────────────────────────────────────────────────────────────────────────

class SafetyVerdict(Enum):
    SAFE     = "SAFE"
    CAUTION  = "CAUTION"
    WARNING  = "WARNING"
    DANGER   = "DANGER"
    CRITICAL = "CRITICAL"


@dataclass
class RiderVerdict:
    """Complete safety verdict for one frame."""
    verdict: SafetyVerdict
    score: float                  # 0–100
    rider_state: RiderState
    road_context: RoadContext
    scene_score: float            # score from existing ReactiveSafetyEvaluator
    combined_score: float         # final blended score
    
    # Human-readable outputs
    primary_alert: str            # single most important alert
    suggestions: List[str]        # ordered list of actionable suggestions
    
    # Debug / logging
    rider_penalties: float = 0.0
    road_penalties: float  = 0.0
    flags: Dict[str, bool] = field(default_factory=dict)


class RiderSafetyAdvisor:
    """
    Fuses:
        - ReactiveSafetyEvaluator score  (scene-graph: other road users)
        - RiderState                     (bike dynamics from IMU)
        - RoadContext                    (surface & geometry from LiDAR)

    → produces a RiderVerdict with actionable suggestions including
      directional commands like 'move left', 'move right'.
    """

    # Weight split between scene graph and rider behaviour
    SCENE_WEIGHT  = 0.55
    RIDER_WEIGHT  = 0.45

    # Penalty tables  (points deducted from 100)
    RIDER_PENALTIES = {
        'lean_critical':        40,   # >42° lean
        'lean_high':            15,   # >32° lean
        'too_fast_corner':      20,   # fast + corner
        'hard_braking':         10,
        'hard_acceleration':     8,
        'wobble':               18,   # tank-slapper type oscillation
        'speed_high_urban':     12,   # >60 km/h in cluttered scene
        'speed_very_high':      25,   # >90 km/h
    }

    ROAD_PENALTIES = {
        'obstacle_ahead':       20,
        'lane_encroachment':    18,   # vehicle >20% into ego lane
        'narrow_clearance_l':   12,
        'narrow_clearance_r':   12,
        'steep_downhill':       10,
        'steep_uphill':          5,
    }

    SAFE_LEAN_DEG     = 30.0
    URBAN_SPEED_MPS   = 60 / 3.6   # 60 km/h
    HIGH_SPEED_MPS    = 90 / 3.6   # 90 km/h
    MIN_CLEARANCE_M   = 1.2        # metres

    def __init__(self):
        # Seed the history with 100.0 so the EMA starts at the correct
        # baseline. Without this, the very first frame's computed score
        # becomes the anchor and the EMA slowly climbs from there, making
        # the panel show 70-80 even during safe riding.
        self._score_history: deque = deque([100.0], maxlen=30)

    # ------------------------------------------------------------------
    def evaluate(
        self,
        rider_state: RiderState,
        road_ctx: RoadContext,
        scene_report,                # SafetyReport from ReactiveSafetyEvaluator
    ) -> RiderVerdict:

        # ── 1. Rider-behaviour penalty ─────────────────────────────────
        rider_pen, rider_flags = self._rider_penalties(rider_state)

        # ── 2. Road-context penalty ────────────────────────────────────
        road_pen, road_flags = self._road_penalties(road_ctx, rider_state)

        # ── 3. Combined score ──────────────────────────────────────────
        scene_score  = scene_report.current_score if scene_report else 100.0
        rider_score  = max(0.0, 100.0 - rider_pen - road_pen)
        combined     = (self.SCENE_WEIGHT  * scene_score
                        + self.RIDER_WEIGHT * rider_score)
        combined     = float(np.clip(combined, 0.0, 100.0))

        # EMA smoothing: fall fast (α=0.5) on penalty, recover faster
        # (α=0.7) on clean frames so the score is not stuck below 80 at
        # session start after a single spurious alert.
        prev = self._score_history[-1]
        if combined < prev:
            alpha_ema = 0.50   # responsive drop
        else:
            alpha_ema = 0.70   # faster recovery (was fixed 0.7 drop only)
        combined = alpha_ema * prev + (1.0 - alpha_ema) * combined
        self._score_history.append(combined)

        # ── 4. Verdict level ───────────────────────────────────────────
        verdict = self._score_to_verdict(combined)

        # ── 5. Suggestions & primary alert ────────────────────────────
        all_flags = {**rider_flags, **road_flags}
        suggestions, primary = self._generate_suggestions(
            rider_state, road_ctx, scene_report, all_flags, verdict
        )

        return RiderVerdict(
            verdict=verdict,
            score=combined,
            rider_state=rider_state,
            road_context=road_ctx,
            scene_score=scene_score,
            combined_score=combined,
            primary_alert=primary,
            suggestions=suggestions,
            rider_penalties=rider_pen,
            road_penalties=road_pen,
            flags=all_flags,
        )

    # ------------------------------------------------------------------
    def _rider_penalties(self, s: RiderState) -> Tuple[float, Dict]:
        pen   = 0.0
        flags = {}

        if abs(s.lean_angle_deg) > RiderStateEstimator.LEAN_CRITICAL_DEG:
            pen += self.RIDER_PENALTIES['lean_critical']
            flags['lean_critical'] = True
        elif abs(s.lean_angle_deg) > RiderStateEstimator.LEAN_HIGH_DEG:
            pen += self.RIDER_PENALTIES['lean_high']
            flags['lean_high'] = True

        if s.is_too_fast_for_corner:
            pen += self.RIDER_PENALTIES['too_fast_corner']
            flags['too_fast_corner'] = True

        if s.is_braking_hard:
            pen += self.RIDER_PENALTIES['hard_braking']
            flags['hard_braking'] = True

        if s.is_accelerating_hard:
            pen += self.RIDER_PENALTIES['hard_acceleration']
            flags['hard_acceleration'] = True

        if s.is_wobbling:
            pen += self.RIDER_PENALTIES['wobble']
            flags['wobble'] = True

        if s.speed_mps > self.HIGH_SPEED_MPS:
            pen += self.RIDER_PENALTIES['speed_very_high']
            flags['speed_very_high'] = True
        elif s.speed_mps > self.URBAN_SPEED_MPS:
            pen += self.RIDER_PENALTIES['speed_high_urban']
            flags['speed_high_urban'] = True

        return pen, flags

    # ------------------------------------------------------------------
    def _road_penalties(self, r: RoadContext,
                        s: RiderState) -> Tuple[float, Dict]:
        pen   = 0.0
        flags = {}

        # Obstacle ahead: only penalise when the rider is moving.
        # A stopped rider in a traffic jam with a vehicle 5 m ahead is
        # normal and not a safety event. The danger only exists when we
        # are approaching the obstacle at speed.
        if r.has_obstacle_ahead and s.speed_mps > 1.0:
            pen += self.ROAD_PENALTIES['obstacle_ahead']
            flags['obstacle_ahead'] = True

        # Clearance only penalised when moving
        if s.speed_mps > 1.0:
            if r.clearance_left_m < self.MIN_CLEARANCE_M:
                pen += self.ROAD_PENALTIES['narrow_clearance_l']
                flags['narrow_left'] = True
            if r.clearance_right_m < self.MIN_CLEARANCE_M:
                pen += self.ROAD_PENALTIES['narrow_clearance_r']
                flags['narrow_right'] = True

        if r.road_slope_deg < -8.0:
            pen += self.ROAD_PENALTIES['steep_downhill']
            flags['steep_downhill'] = True
        elif r.road_slope_deg > 12.0:
            pen += self.ROAD_PENALTIES['steep_uphill']
            flags['steep_uphill'] = True

        return pen, flags

    # ------------------------------------------------------------------
    def _generate_suggestions(
        self,
        s: RiderState,
        r: RoadContext,
        scene_report,
        flags: Dict[str, bool],
        verdict: SafetyVerdict,
    ) -> Tuple[List[str], str]:

        suggestions = []
        primary = "Riding safely"

        # ── At SAFE or CAUTION, only surface genuinely critical events ──
        # This prevents the suggestion bar from appearing on every normal
        # frame of city driving.
        warn_only = verdict in (SafetyVerdict.SAFE, SafetyVerdict.CAUTION)

        # ── Critical / immediate (always shown) ─────────────────────────
        if flags.get('lean_critical'):
            suggestions.append("REDUCE LEAN ANGLE – risk of lowside")
            primary = "CRITICAL LEAN – STRAIGHTEN UP"

        if flags.get('wobble'):
            suggestions.append("TANK-SLAPPER – grip firmly, do NOT brake hard")
            primary = "WOBBLE – HOLD STEADY"

        if flags.get('too_fast_corner'):
            suggestions.append(
                f"TOO FAST FOR CORNER ({s.speed_kmh:.0f} km/h) – "
                "ease throttle, do not brake mid-corner"
            )
            if primary == "Riding safely":
                primary = "SLOW DOWN – corner too fast"

        if flags.get('obstacle_ahead'):
            if r.clearance_left_m > r.clearance_right_m:
                suggestions.append("MOVE LEFT – obstacle ahead on your path")
            else:
                suggestions.append("MOVE RIGHT – obstacle ahead on your path")
            if primary == "Riding safely":
                primary = "OBSTACLE AHEAD"

        # ── Below here: suppress at SAFE / CAUTION ─────────────────────
        if not warn_only:
            if scene_report:
                violations = getattr(scene_report, 'violations', [])
                scene_recs = getattr(scene_report, 'recommendations', [])

                for v in violations:
                    if hasattr(v, 'violation_type'):
                        vname = (v.violation_type.value
                                 if hasattr(v.violation_type, 'value')
                                 else str(v.violation_type))
                        if 'cut_in' in vname.lower():
                            if r.clearance_left_m >= r.clearance_right_m:
                                suggestions.append("MOVE LEFT – vehicle cutting in from right")
                            else:
                                suggestions.append("MOVE RIGHT – vehicle cutting in from left")
                        if 'lane_encroachment' in vname.lower():
                            if r.clearance_left_m >= r.clearance_right_m:
                                suggestions.append("MOVE LEFT – oncoming vehicle in your lane")
                            else:
                                suggestions.append("MOVE RIGHT – oncoming vehicle in your lane")

                # Only include scene recommendations that are action-items,
                # not generic "stay alert" messages
                for rec in scene_recs[:1]:
                    if rec not in suggestions and "stay alert" not in rec.lower():
                        suggestions.append(rec)

            if flags.get('narrow_left') and not flags.get('narrow_right'):
                suggestions.append("MOVE RIGHT – narrow clearance on left")
            elif flags.get('narrow_right') and not flags.get('narrow_left'):
                suggestions.append("MOVE LEFT – narrow clearance on right")
            elif flags.get('narrow_left') and flags.get('narrow_right'):
                suggestions.append("NARROW ROAD – reduce speed, stay centred")

            if flags.get('speed_very_high'):
                suggestions.append(f"SPEED {s.speed_kmh:.0f} km/h – reduce speed significantly")
            elif flags.get('speed_high_urban'):
                suggestions.append(f"SPEED {s.speed_kmh:.0f} km/h – consider slowing down")

            if flags.get('hard_braking'):
                suggestions.append("HARD BRAKING – maintain both wheels on ground")

            if flags.get('steep_downhill'):
                suggestions.append(
                    f"STEEP DOWNHILL ({r.road_slope_deg:.1f} deg) - "
                    "use engine braking"
                )

            if flags.get('lean_high') and not flags.get('lean_critical'):
                suggestions.append(
                    f"HIGH LEAN ({abs(s.lean_angle_deg):.0f} deg) - "
                    "reduce speed or widen the line"
                )

        # Primary alert (if not yet set and verdict is not safe)
        if primary == "Riding safely" and verdict != SafetyVerdict.SAFE:
            if suggestions:
                primary = suggestions[0]

        return suggestions[:4], primary   # cap at 4

    # ------------------------------------------------------------------
    @staticmethod
    def _score_to_verdict(score: float) -> SafetyVerdict:
        if score >= 85:  return SafetyVerdict.SAFE
        if score >= 70:  return SafetyVerdict.CAUTION
        if score >= 50:  return SafetyVerdict.WARNING
        if score >= 25:  return SafetyVerdict.DANGER
        return SafetyVerdict.CRITICAL


# ──────────────────────────────────────────────────────────────────────────────
# OVERLAY RENDERER  (extends existing Visualizer)
# ──────────────────────────────────────────────────────────────────────────────

# Colours for overlay (BGR)
_VERDICT_COLORS = {
    SafetyVerdict.SAFE:     (0,   200,  0),
    SafetyVerdict.CAUTION:  (0,   200, 255),
    SafetyVerdict.WARNING:  (0,   140, 255),
    SafetyVerdict.DANGER:   (0,    60, 255),
    SafetyVerdict.CRITICAL: (0,     0, 255),
}


def render_rider_overlay(
    frame: np.ndarray,
    verdict: RiderVerdict,
) -> np.ndarray:
    """
    Draw the rider-state panel and suggestions onto frame (BGR).

    Designed to be called AFTER the existing Visualizer.render()
    so it adds a second panel without replacing anything.
    """
    import cv2

    vis = frame.copy()
    h, w = vis.shape[:2]
    font  = cv2.FONT_HERSHEY_SIMPLEX
    s     = verdict.rider_state
    r     = verdict.road_context
    color = _VERDICT_COLORS[verdict.verdict]

    # ── Right-side panel (rider telemetry only — scores shown in unified panel) ─
    panel_x = w - 240
    panel_y = 10
    panel_w = 230
    panel_h = 146

    overlay = vis.copy()
    cv2.rectangle(overlay, (panel_x, panel_y),
                  (panel_x + panel_w, panel_y + panel_h), (20, 20, 20), -1)
    cv2.addWeighted(overlay, 0.75, vis, 0.25, 0, vis)
    cv2.rectangle(vis, (panel_x, panel_y),
                  (panel_x + panel_w, panel_y + panel_h), (70, 70, 70), 1)

    # Section header
    cv2.putText(vis, "RIDER TELEMETRY", (panel_x + 6, panel_y + 16),
                font, 0.38, (160, 160, 160), 1, cv2.LINE_AA)
    cv2.line(vis, (panel_x + 4, panel_y + 22),
             (panel_x + panel_w - 4, panel_y + 22), (60, 60, 60), 1)

    # Telemetry rows
    rows = [
        f"Speed : {s.speed_kmh:.1f} km/h",
        f"Lean  : {s.lean_angle_deg:+.1f} deg",
        f"Pitch : {s.pitch_angle_deg:+.1f} deg",
    ]
    for i, row in enumerate(rows):
        yy = panel_y + 42 + i * 24
        cv2.putText(vis, row, (panel_x + 6, yy), font, 0.38,
                    (210, 210, 210), 1, cv2.LINE_AA)

    # Warning icons (compact, one line)
    icons = []
    if s.is_wobbling:                          icons.append("WOBBLE")
    if s.is_leaning_critically:                icons.append("LEAN!")
    if s.is_too_fast_for_corner:               icons.append("FAST CRN")
    if r.has_obstacle_ahead and s.speed_mps > 1.0: icons.append("OBSTACLE")
    if icons:
        icon_txt = "  ".join(icons[:3])
        cv2.putText(vis, icon_txt,
                    (panel_x + 6, panel_y + panel_h - 10),
                    font, 0.38, (0, 60, 255), 1, cv2.LINE_AA)

    # ── Bottom suggestion bar — only shown at WARNING level or worse ─────
    # Showing suggestions during SAFE or CAUTION causes fatigue because
    # they appear constantly during normal riding.
    show_suggestions = (verdict.verdict not in (SafetyVerdict.SAFE,
                                                 SafetyVerdict.CAUTION)
                        and verdict.suggestions)
    if show_suggestions:
        bar_h = 28 * min(len(verdict.suggestions), 3) + 10
        bar_y = h - bar_h - 5
        overlay2 = vis.copy()
        cv2.rectangle(overlay2, (0, bar_y), (w, h), (10, 10, 30), -1)
        cv2.addWeighted(overlay2, 0.72, vis, 0.28, 0, vis)

        for i, sg in enumerate(verdict.suggestions[:3]):
            cv2.putText(vis, sg, (10, bar_y + 24 + i * 28),
                        font, 0.5, (255, 255, 180), 1, cv2.LINE_AA)

    # ── Primary alert (large, centre-top) ────────────────────────────
    if verdict.verdict not in (SafetyVerdict.SAFE, SafetyVerdict.CAUTION):
        alert_text = verdict.primary_alert[:70]   # trim long strings
        (aw, ah), _ = cv2.getTextSize(alert_text, font, 0.75, 2)
        ax = (w - aw) // 2
        ay = 50
        cv2.rectangle(vis, (ax - 8, ay - ah - 6), (ax + aw + 8, ay + 6),
                      (0, 0, 180), -1)
        cv2.putText(vis, alert_text, (ax, ay), font, 0.75,
                    (255, 255, 255), 2, cv2.LINE_AA)

    return vis


# ──────────────────────────────────────────────────────────────────────────────
# REAL DEVICE PIPELINE  (drop-in for EgoRiderNetKITTI)
# ──────────────────────────────────────────────────────────────────────────────

class RealDevicePipeline:
    """
    Integrates all new modules with the existing EgoRiderNet pipeline.

    Typical usage
    -------------
        pipeline = RealDevicePipeline(config)
        for packet in sensor_stream:
            verdict, vis_frame = pipeline.process_packet(packet)
            cv2.imshow('EgoRiderNet', vis_frame)
    """

    def __init__(self, config):
        self.config  = config

        # New modules
        self.state_estimator = RiderStateEstimator()
        self.road_analyser   = RoadContextAnalyser()
        self.advisor         = RiderSafetyAdvisor()

        # Existing modules (lazy import to avoid circular)
        self._existing_pipeline = None
        self._init_existing(config)

    # ------------------------------------------------------------------
    def _init_existing(self, config):
        """Attempt to initialise the existing EgoRiderNet pipeline."""
        try:
            # These imports only work when the full project is installed
            from perception import Detector, ByteTracker, DepthEstimator, EgoMotionEstimator
            from fusion_updated import LiDARCameraFusion
            from safety_engine_updated import ReactiveSafetyEvaluator
            from scene_graph import SceneGraphManager
            # We create a minimal container instead of EgoRiderNetKITTI
            # to avoid requiring a KITTI loader
            self.detector       = Detector(config)
            self.tracker        = ByteTracker(config)
            self.depth_est      = DepthEstimator(config)
            self.ego_motion     = EgoMotionEstimator(config)
            self.fusion         = LiDARCameraFusion(config)
            self.scene_graph    = SceneGraphManager()
            self.safety_eval    = ReactiveSafetyEvaluator(config)
            self._existing_ok   = True
        except Exception as e:
            print(f"[RealDevicePipeline] Existing modules not available: {e}")
            print("[RealDevicePipeline] Running in IMU-only mode (no scene graph).")
            self._existing_ok = False
            self.safety_eval  = None

    # ------------------------------------------------------------------
    def process_packet(self, packet: SensorPacket):
        """
        Process one SensorPacket from the device.

        Returns
        -------
        verdict   : RiderVerdict
        vis_frame : np.ndarray  (BGR, annotated)
        """
        import cv2

        frame_rgb  = packet.image
        lidar      = packet.lidar_points
        imu_frames = packet.imu_buffer or [packet.imu]
        gps        = packet.gps

        # ── 1. Rider state from IMU ────────────────────────────────────
        rider_state = self.state_estimator.update(imu_frames, gps)

        # ── 2. Road context from LiDAR ────────────────────────────────
        road_ctx = self.road_analyser.analyse(lidar)

        # ── 3. Scene-graph pipeline (if available) ────────────────────
        scene_report = None
        frame_bgr    = cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2BGR) \
                       if frame_rgb is not None else None

        if self._existing_ok and frame_bgr is not None:
            try:
                detections      = self.detector.detect(frame_bgr)
                tracked_objects = self.tracker.update(detections, frame_bgr)
                depth_map       = None
                if lidar is None or len(lidar) == 0:
                    depth_map = self.depth_est.estimate(frame_bgr)
                self.fusion.project_lidar_to_image(lidar)
                tracked_objects = self.fusion.fuse_with_validation(
                    tracked_objects, depth_map)
                graph           = self.scene_graph.update(tracked_objects)
                scene_summary   = self.scene_graph.get_summary()
                scene_report    = self.safety_eval.evaluate(graph, scene_summary)
            except Exception as e:
                print(f"[RealDevicePipeline] Scene pipeline error: {e}")

        # ── 4. Fused verdict ──────────────────────────────────────────
        verdict = self.advisor.evaluate(rider_state, road_ctx, scene_report)

        # ── 5. Visualise ──────────────────────────────────────────────
        if frame_bgr is not None:
            vis = render_rider_overlay(frame_bgr, verdict)
        else:
            # Create a blank frame for IMU-only mode
            vis = np.zeros((480, 640, 3), dtype=np.uint8)
            _draw_text_summary(vis, verdict)

        return verdict, vis


def _draw_text_summary(frame: np.ndarray, verdict: RiderVerdict):
    """Minimal text summary for frames without camera."""
    import cv2
    font = cv2.FONT_HERSHEY_SIMPLEX
    lines = [
        f"VERDICT: {verdict.verdict.value}  Score: {verdict.combined_score:.0f}",
        f"Speed  : {verdict.rider_state.speed_kmh:.1f} km/h",
        f"Lean   : {verdict.rider_state.lean_angle_deg:+.1f} deg",
        f"Pitch  : {verdict.rider_state.pitch_angle_deg:+.1f} deg",
    ] + verdict.suggestions[:3]
    for i, line in enumerate(lines):
        cv2.putText(frame, line, (20, 40 + i * 36), font, 0.7,
                    (200, 255, 200), 2, cv2.LINE_AA)


# ──────────────────────────────────────────────────────────────────────────────
# DEMO / SELF-TEST
# ──────────────────────────────────────────────────────────────────────────────

def _run_demo():
    """Simulate 5 seconds of riding data and print verdicts."""
    print("=" * 60)
    print("  imu_rider_safety.py  –  DEMO MODE")
    print("=" * 60)

    dt    = 0.025   # 40 Hz IMU
    t_end = 5.0
    N     = int(t_end / dt)
    t_arr = np.linspace(0, t_end, N)

    # Simulate: ride straight, then corner hard, then wobble
    accel = np.zeros((N, 3))
    gyro  = np.zeros((N, 3))
    accel[:, 2] = 9.81   # gravity

    # 0-2 s: accelerate
    accel[:80, 0] = 3.5

    # 2-3.5 s: corner right (lean right, yaw right)
    accel[80:140, 1] =  4.0
    accel[80:140, 2] =  8.5
    gyro [80:140, 0] =  0.35   # roll rate right
    gyro [80:140, 2] = -0.25   # yaw right

    # 3.5-5 s: wobble
    wobble_t   = t_arr[140:]
    gyro[140:, 0] = 0.25 * np.sin(2 * np.pi * 4 * wobble_t)  # 4 Hz wobble

    imu_reader   = IMUReader.from_numpy(t_arr, accel, gyro)
    estimator    = RiderStateEstimator()
    road_anal    = RoadContextAnalyser()
    advisor      = RiderSafetyAdvisor()

    print(f"\n{'Time':>5}  {'Speed':>8}  {'Lean':>8}  {'Wobble':>8}  "
          f"{'Verdict':>10}  Primary")
    print("-" * 80)

    # Simulate camera frames at 10 Hz
    for frame_t in np.arange(0.1, t_end, 0.1):
        imu_batch = imu_reader.get_frames_until(frame_t)
        state     = estimator.update(imu_batch)

        # Synthetic lidar (flat road, no obstacles)
        n_pts = 500
        pts   = np.zeros((n_pts, 4), dtype=np.float32)
        pts[:, 0] = np.random.uniform(1, 20, n_pts)
        pts[:, 1] = np.random.uniform(-3, 3, n_pts)
        pts[:, 2] = np.random.uniform(-1.8, -1.4, n_pts)  # ground

        road  = road_anal.analyse(pts)
        v     = advisor.evaluate(state, road, None)

        print(f"{frame_t:5.1f}  {state.speed_kmh:7.1f}  "
              f"{state.lean_angle_deg:+7.1f} deg  "
              f"{state.wobble_index:8.3f}  "
              f"{v.verdict.value:>10}  {v.primary_alert[:50]}")

    print("\n" + "=" * 60)
    print("Demo complete.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument('--demo', action='store_true',
                        help='Run simulation demo')
    parser.add_argument('--imu-csv', type=str,
                        help='Path to IMU CSV file for offline replay')
    args = parser.parse_args()

    if args.demo or not args.imu_csv:
        _run_demo()
    else:
        print(f"Loading IMU from: {args.imu_csv}")
        reader = IMUReader(args.imu_csv, gyro_scale=math.pi/180,
                           time_unit='ns')
        print(f"Loaded {len(reader._frames)} frames.")
        print("Use RealDevicePipeline for full integration.")
