"""
run.py  –  EgoRiderNet  |  unified entry point
===============================================
Run on KITTI data:
    python run.py --kitti /path/to/kitti_root

Run on device-collected data (recommended):
    python run.py --session /path/to/session_folder

Run on device data where gyro was logged in deg/s:
    python run.py --session /path/to/session_folder --gyro-degs

Save annotated video:
    python run.py --session /path/to/session_folder --save-video output.mp4

Keyboard shortcuts while running:
    Q  – quit
    P  – pause / resume
    S  – save screenshot of current frame
"""

from __future__ import annotations

import sys
import time
import argparse
import traceback
from collections import deque
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

# ── project imports ──────────────────────────────────────────────────────────
try:
    import config
except ImportError:
    print("[ERROR] config.py not found. Make sure all files are in the same folder.")
    sys.exit(1)

try:
    from perception import Detector, ByteTracker, DepthEstimator, EgoMotionEstimator
    from fusion_updated import LiDARCameraFusion
    from safety_engine_updated import ReactiveSafetyEvaluator, SafetyReport
    from scene_graph import SceneGraphManager, LANE_HALF_WIDTH_M
    PERCEPTION_OK = True
except ImportError as e:
    print(f"[WARNING] Perception modules not fully available: {e}")
    print("[WARNING] Running in IMU-only mode (no object detection).")
    PERCEPTION_OK = False
    LANE_HALF_WIDTH_M = 1.75   # fallback so the render method doesn't crash

try:
    from imu_rider_safety import (
        RiderStateEstimator, RoadContextAnalyser,
        RiderSafetyAdvisor, render_rider_overlay,
        SensorPacket, IMUFrame,
    )
    IMU_OK = True
except ImportError as e:
    print(f"[WARNING] imu_rider_safety.py not found: {e}")
    IMU_OK = False

try:
    from device_loader import DeviceDataLoader
    DEVICE_LOADER_OK = True
except ImportError as e:
    print(f"[WARNING] device_loader.py not found: {e}")
    DEVICE_LOADER_OK = False

try:
    from kitti_loader import KittiDataLoader, auto_detect_kitti_dataset
    KITTI_OK = True
except ImportError:
    KITTI_OK = False


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _apply_device_calibration(calib):
    """Push DeviceCalibration values into the shared config so fusion uses them."""
    config.CAMERA.fx = calib.fx
    config.CAMERA.fy = calib.fy
    config.CAMERA.cx = calib.cx
    config.CAMERA.cy = calib.cy
    config.LIDAR_TO_CAMERA = calib.lidar_to_camera
    print(f"[Calibration] fx={calib.fx:.1f}  fy={calib.fy:.1f}  "
          f"cx={calib.cx:.1f}  cy={calib.cy:.1f}")


def _make_writer(path: str, frame_shape, fps: float = 10.0):
    h, w = frame_shape[:2]
    fourcc = cv2.VideoWriter_fourcc(*'mp4v')
    writer = cv2.VideoWriter(path, fourcc, fps, (w, h))
    if not writer.isOpened():
        print(f"[WARNING] Could not open video writer at {path}")
        return None
    print(f"[Video] Writing to {path}")
    return writer


# ─────────────────────────────────────────────────────────────────────────────
# Core pipeline
# ─────────────────────────────────────────────────────────────────────────────

class EgoRiderPipeline:
    """
    Unified processing pipeline that works for both KITTI and device data.
    Initialise once, then call  process_packet()  per frame.
    """

    def __init__(self):
        # Scene-graph pipeline (if available)
        if PERCEPTION_OK:
            print("[Init] Loading perception modules ...")
            self.detector    = Detector()
            self.tracker     = ByteTracker()
            self.depth_est   = DepthEstimator()
            self.ego_motion  = EgoMotionEstimator()
            self.fusion      = LiDARCameraFusion(config)
            self.scene_graph = SceneGraphManager()
            self.safety_eval = ReactiveSafetyEvaluator(config)
        else:
            self.detector = self.tracker = self.depth_est = None
            self.ego_motion = self.fusion = self.scene_graph = None
            self.safety_eval = None

        # Rider / road modules (if available)
        if IMU_OK:
            print("[Init] Loading IMU rider safety modules ...")
            self.state_estimator = RiderStateEstimator()
            self.road_analyser   = RoadContextAnalyser()
            self.advisor         = RiderSafetyAdvisor()
        else:
            self.state_estimator = self.road_analyser = self.advisor = None

        # Visualisation window
        self._win = config.VISUALIZATION['window_name']
        cv2.namedWindow(self._win, cv2.WINDOW_NORMAL)
        cv2.resizeWindow(self._win,
                         config.VISUALIZATION['target_display_width'],
                         config.VISUALIZATION['target_display_height'])

        # Separate scene-graph window
        self._sg_win = 'EgoRiderNet - Scene Graph'
        cv2.namedWindow(self._sg_win, cv2.WINDOW_NORMAL)
        cv2.resizeWindow(self._sg_win, 700, 700)

        self.frame_count = 0
        self.fps_history = deque(maxlen=30)
        print("[Init] Pipeline ready.\n")

    # ── single-frame processing ──────────────────────────────────────────────

    def process_packet(self, packet: 'SensorPacket'):
        """
        Process one SensorPacket.

        Returns
        -------
        vis_frame : np.ndarray (BGR, annotated)
        report    : SafetyReport or None
        verdict   : RiderVerdict or None
        """
        t0 = time.perf_counter()
        self.frame_count += 1

        image_rgb  = packet.image
        lidar_pts  = packet.lidar_points
        imu_frames = packet.imu_buffer or ([packet.imu] if packet.imu else [])
        gps        = packet.gps
        # True only when the packet carries real recorded IMU samples.
        # KITTI packets have imu_buffer=[] and imu.real=False, so this stays False
        # and the rider overlay is suppressed — avoiding the duplicate score panel.
        has_real_imu = bool(imu_frames) and getattr(packet.imu, 'real', True)

        frame_bgr  = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2BGR)

        # ── 1. Rider state from IMU  (done first so ego speed feeds scene graph) ──
        rider_state = None
        verdict     = None
        if self.advisor is not None:
            try:
                rider_state = self.state_estimator.update(imu_frames, gps)
            except Exception as e:
                print(f"[WARNING] IMU state error frame {self.frame_count}: {e}")

        ego_spd = rider_state.speed_mps if rider_state is not None else 0.0

        # ── 2. Scene-graph pipeline ──────────────────────────────────
        scene_report = None
        tracked_objects = []
        graph = None

        if self.detector is not None:
            try:
                detections      = self.detector.detect(frame_bgr)
                tracked_objects = self.tracker.update(detections)

                depth_map = None
                if lidar_pts is None or len(lidar_pts) == 0:
                    depth_map = self.depth_est.estimate(frame_bgr)

                self.fusion.project_lidar_to_image(lidar_pts)
                tracked_objects = self.fusion.fuse_with_validation(
                    tracked_objects, depth_map)

                # Use real ego speed for scene graph and safety engine
                graph        = self.scene_graph.update(tracked_objects,
                                                       ego_speed_mps=ego_spd)
                scene_sum    = self.scene_graph.get_summary()
                scene_report = self.safety_eval.evaluate(graph, scene_sum,
                                                         ego_speed_mps=ego_spd)

                # Render and show the scene graph in its own window
                sg_frame = self._render_scene_graph_window(
                    tracked_objects, graph, scene_sum)
                cv2.imshow(self._sg_win, sg_frame)

                # Periodic console log
                if self.frame_count % 30 == 1:
                    print(f"[Frame {self.frame_count:05d}] "
                          f"objects={len(tracked_objects)}  "
                          f"score={scene_report.current_score:.1f}  "
                          f"risk={scene_report.risk_level}")

            except Exception as e:
                print(f"[WARNING] Scene pipeline error frame {self.frame_count}: {e}")

        # ── 2. Rider state + road context ────────────────────────────
        verdict = None
        if self.advisor is not None:
            try:
                rider_state = self.state_estimator.update(imu_frames, gps)
                road_ctx    = self.road_analyser.analyse(lidar_pts)
                verdict     = self.advisor.evaluate(rider_state, road_ctx,
                                                    scene_report)

                # Console alert for non-safe states
                if verdict.verdict.value not in ('SAFE',):
                    print(f"  → {verdict.verdict.value}  "
                          f"score={verdict.combined_score:.0f}  "
                          f"{verdict.primary_alert}")

            except Exception as e:
                print(f"[WARNING] Rider module error frame {self.frame_count}: {e}")

        # ── 3. Visualise ─────────────────────────────────────────────
        vis = frame_bgr.copy()

        # Draw tracked objects + scene graph overlays
        if tracked_objects and graph is not None:
            vis = self._draw_objects(vis, tracked_objects, graph)

        # Draw safety dashboard — unified panel showing all scores
        if scene_report is not None:
            imu_verdict = verdict if (verdict is not None and IMU_OK and has_real_imu) else None
            vis = self._draw_safety_panel(vis, scene_report, imu_verdict)

        # Draw rider overlay (IMU telemetry panel) — only when real IMU present.
        if verdict is not None and IMU_OK and has_real_imu:
            vis = render_rider_overlay(vis, verdict)

        # FPS counter
        elapsed = time.perf_counter() - t0
        fps = 1.0 / elapsed if elapsed > 0 else 0
        self.fps_history.append(fps)
        avg_fps = float(np.mean(self.fps_history))
        cv2.putText(vis, f"FPS {avg_fps:.1f}", (10, vis.shape[0] - 10),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (180, 180, 180), 1)

        return vis, scene_report, verdict

    # ── drawing helpers ──────────────────────────────────────────────────────

    def _draw_objects(self, frame, objects, graph):
        font = cv2.FONT_HERSHEY_SIMPLEX
        colors = config.COLORS
        for obj in objects:
            x1, y1, x2, y2 = obj.bbox.astype(int)
            # Scene graph stores nodes as the raw track_id (integer), not
            # "obj_N".  Using the wrong key meant has_edge() always returned
            # False and every box was drawn in the default (non-risk) colour.
            raw_id = obj.track_id
            risk = 0.0
            if graph.has_edge("ego", raw_id):
                risk = graph.edges["ego", raw_id].get('risk_score', 0)

            if   risk > 0.6: color = colors['critical']
            elif risk > 0.4: color = colors['danger']
            elif risk > 0.2: color = colors['warning']
            else:            color = colors.get(obj.class_name.lower(), colors['car'])

            cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
            label = f"{obj.class_name}#{obj.track_id}"
            if obj.distance > 0:
                label += f" {obj.distance:.1f}m"
            (lw, lh), _ = cv2.getTextSize(label, font, 0.45, 1)
            cv2.rectangle(frame, (x1, y1 - lh - 6), (x1 + lw + 4, y1), color, -1)
            cv2.putText(frame, label, (x1 + 2, y1 - 3), font, 0.45,
                        (255, 255, 255), 1)
        return frame

    def _draw_safety_panel(self, frame, scene_report, verdict=None):
        """
        Unified safety score panel — top-left corner.

        Shows three rows when rider IMU data is available:
          Scene  score  (from scene graph / object detection)
          Rider  score  (from IMU dynamics)
          Combined score (weighted blend of the two)

        When only scene data is available (KITTI / no IMU), shows one row.
        Each score has a coloured fill bar for at-a-glance reading.
        """
        font   = cv2.FONT_HERSHEY_SIMPLEX
        has_rider = verdict is not None

        # Panel geometry
        pw   = 230
        ph   = 110 if has_rider else 58
        px0, py0 = 8, 8

        # Semi-transparent black background
        overlay = frame.copy()
        cv2.rectangle(overlay, (px0, py0), (px0 + pw, py0 + ph), (10, 10, 10), -1)
        cv2.addWeighted(overlay, 0.70, frame, 0.30, 0, frame)
        cv2.rectangle(frame, (px0, py0), (px0 + pw, py0 + ph), (60, 60, 60), 1)

        def score_color(s):
            if s >= 80: return (0, 200, 60)
            if s >= 60: return (0, 180, 255)
            if s >= 40: return (20, 120, 255)
            return (0, 0, 220)

        def draw_score_row(y, label, score, bar_w=160):
            col = score_color(score)
            # Label
            cv2.putText(frame, label, (px0 + 6, y),
                        font, 0.40, (180, 180, 180), 1, cv2.LINE_AA)
            # Numeric score (right-aligned within label area)
            val_txt = f"{score:.0f}"
            cv2.putText(frame, val_txt, (px0 + 68, y),
                        font, 0.50, col, 1, cv2.LINE_AA)
            # Bar
            bx, by_, bh = px0 + 6, y + 4, 7
            cv2.rectangle(frame, (bx, by_), (bx + bar_w, by_ + bh), (50, 50, 50), -1)
            cv2.rectangle(frame, (bx, by_),
                          (bx + int(bar_w * np.clip(score, 0, 100) / 100), by_ + bh),
                          col, -1)

        scene_score = scene_report.current_score

        if has_rider:
            rider_score    = verdict.rider_state  # not the score yet — see below
            rider_score_v  = verdict.combined_score   # combined already blended
            # Derive scene-only and rider-only components from the verdict
            scene_contrib  = scene_report.current_score
            rider_contrib  = getattr(verdict, 'score', verdict.combined_score)
            combined       = verdict.combined_score

            draw_score_row(py0 + 20, "Scene :", scene_contrib)
            draw_score_row(py0 + 52, "Rider :", rider_contrib)
            # Divider
            cv2.line(frame, (px0 + 4, py0 + 66), (px0 + pw - 4, py0 + 66),
                     (70, 70, 70), 1)
            draw_score_row(py0 + 90, "Safety:", combined)
        else:
            draw_score_row(py0 + 22, "Scene :", scene_score)
            # Risk level text
            risk_col = score_color(scene_score)
            cv2.putText(frame, scene_report.risk_level.upper(),
                        (px0 + 6, py0 + 50),
                        font, 0.38, risk_col, 1, cv2.LINE_AA)
            if scene_report.threat_count > 0:
                cv2.putText(frame,
                            f"{scene_report.threat_count} threat(s)",
                            (px0 + 90, py0 + 50),
                            font, 0.35, (180, 180, 180), 1, cv2.LINE_AA)

        return frame

    def _render_scene_graph_window(self, objects, graph, scene_summary) -> np.ndarray:
        """
        Render a top-down 2-D BEV scene graph on a white background.
        White background + dark ink for high contrast and readability.
        """
        SIZE     = 700    # canvas pixels
        PX_PER_M = 7.0    # pixels per metre  ->  view radius ≈ 41 m
        MARGIN   = 60     # clear pixel margin at canvas edge

        canvas = np.full((SIZE, SIZE, 3), 245, dtype=np.uint8)   # white background

        font   = cv2.FONT_HERSHEY_SIMPLEX
        cx, cy = SIZE // 2, SIZE // 2   # ego pixel position

        # ── concentric range rings every 10 m ───────────────────────────
        for d_m in range(10, 50, 10):
            r_px = int(d_m * PX_PER_M)
            if r_px >= SIZE // 2 - MARGIN:
                break
            cv2.circle(canvas, (cx, cy), r_px, (200, 200, 200), 1)
            cv2.putText(canvas, f"{d_m}m",
                        (cx + r_px + 3, cy - 4),
                        font, 0.30, (160, 160, 160), 1)

        # Axis cross-hairs
        cv2.line(canvas, (cx, MARGIN), (cx, SIZE - MARGIN), (210, 210, 210), 1)
        cv2.line(canvas, (MARGIN, cy), (SIZE - MARGIN, cy), (210, 210, 210), 1)
        cv2.putText(canvas, "FWD", (cx - 14, MARGIN - 8), font, 0.36, (140, 140, 140), 1)

        # ── ego lane boundary (dashed dark-yellow lines) ─────────────────
        lane_px = int(LANE_HALF_WIDTH_M * PX_PER_M)
        for y in range(cy, MARGIN, -14):
            cv2.line(canvas, (cx - lane_px, y), (cx - lane_px, y - 8), (160, 140, 0), 1)
            cv2.line(canvas, (cx + lane_px, y), (cx + lane_px, y - 8), (160, 140, 0), 1)
        cv2.putText(canvas, "Lane", (cx + lane_px + 3, cy - 10),
                    font, 0.28, (160, 140, 0), 1)

        # ── risk-level colour map (dark on white background) ────────────
        _risk_color = {
            'safe':     (0,   160,   0),
            'low':      (30,  160,  30),
            'medium':   (0,   130, 200),
            'high':     (0,    60, 220),
            'critical': (0,     0, 200),
        }

        def world_to_px(x_m: float, z_m: float):
            """Camera frame: x=lateral(right+), z=forward -> canvas pixel.
            Forward (z+) maps upward on screen (smaller py).
            Clamps to canvas bounds so off-screen objects don't crash."""
            px = cx + int(round(x_m * PX_PER_M))
            py = cy - int(round(z_m * PX_PER_M))
            return (int(np.clip(px, 1, SIZE - 2)),
                    int(np.clip(py, 1, SIZE - 2)))

        def get_obj_pixel(obj, edata):
            """
            Return (px, py) for an object node.

            Priority:
              1. Use position_3d from the graph node (set by fusion when depth
                 is available). Both x and z must be non-zero.
              2. Fall back to edge 'distance' (forward only, x=0) so the
                 object at least appears at the correct depth even without
                 lateral info.  This prevents objects clustering at ego.
            """
            ndata = graph.nodes.get(obj.track_id, {})
            pos   = ndata.get('position', None)
            if pos is not None:
                x_m = float(pos[0])
                z_m = float(pos[2])
                # Only trust it if z is non-trivially set (fusion ran)
                if abs(z_m) > 0.1 or abs(x_m) > 0.1:
                    return world_to_px(x_m, z_m)
            # Fallback: place on the forward axis at the measured distance
            dist = edata.get('distance', -1.0)
            if dist > 0:
                return world_to_px(0.0, dist)
            return None   # genuinely no position info — skip

        # ── edges (drawn first so nodes sit on top) ──────────────────────
        for obj in objects:
            raw_id = obj.track_id
            if not graph.has_edge("ego", raw_id):
                continue
            edata    = graph.edges["ego", raw_id]
            px_tuple = get_obj_pixel(obj, edata)
            if px_tuple is None:
                continue
            risk_level = edata.get('risk_level', 'safe')
            edge_color = _risk_color.get(risk_level, (0, 160, 0))
            thickness  = 2 if risk_level in ('critical', 'high') else 1
            cv2.line(canvas, (cx, cy), px_tuple, edge_color, thickness)

        # ── object nodes ─────────────────────────────────────────────────
        for obj in objects:
            raw_id = obj.track_id
            edata  = (graph.edges["ego", raw_id]
                      if graph.has_edge("ego", raw_id) else {})
            px_tuple = get_obj_pixel(obj, edata)
            if px_tuple is None:
                continue
            opx, opy = px_tuple

            risk_level     = edata.get('risk_level', 'safe')
            dist_m         = edata.get('distance',  -1.0)
            ttc            = edata.get('ttc', float('inf'))
            encroachment   = edata.get('lane_encroachment', 0.0)
            is_encroaching = edata.get('is_encroaching', False)
            node_color     = _risk_color.get(risk_level, (0, 160, 0))

            # Filled circle with white fill, coloured border
            cv2.circle(canvas, (opx, opy), 12, (255, 255, 255), -1)    # white fill
            border_thk = 3 if is_encroaching else 2
            cv2.circle(canvas, (opx, opy), 12, node_color, border_thk) # colour ring

            cls_short = (obj.class_name[:3]
                         if hasattr(obj, 'class_name') else 'Obj')
            label1 = f"{cls_short}#{raw_id}"
            label2 = f"{dist_m:.0f}m" if dist_m > 0 else "?m"
            if 0 < ttc < 10.0:
                label2 += f" T:{ttc:.1f}s"
            label3 = f"ENCR {encroachment*100:.0f}%" if is_encroaching else ""

            lx = opx + 15
            if lx + 80 > SIZE - 5:
                lx = opx - 78
            cv2.putText(canvas, label1, (lx, opy - 2), font, 0.34, (30, 30, 30), 1)
            cv2.putText(canvas, label2, (lx, opy + 13), font, 0.30, node_color, 1)
            if label3:
                cv2.putText(canvas, label3, (lx, opy + 26),
                            font, 0.30, (0, 0, 180), 1)

        # ── ego triangle (always on top) ─────────────────────────────────
        ego_pts = np.array([
            [cx,      cy - 18],
            [cx - 11, cy + 11],
            [cx + 11, cy + 11],
        ], dtype=np.int32)
        cv2.fillPoly(canvas, [ego_pts], (0, 180, 0))
        cv2.polylines(canvas, [ego_pts], True, (0, 80, 0), 2)
        cv2.putText(canvas, "EGO", (cx - 13, cy + 28), font, 0.33, (0, 120, 0), 1)

        # ── summary panel (bottom-left, light grey box) ──────────────────
        n_obj       = scene_summary.get('num_objects',       0)
        avg_d       = scene_summary.get('avg_distance',      0.0)
        closest     = scene_summary.get('closest_distance',  float('inf'))
        approaching = scene_summary.get('approaching_count', 0)
        encroach_n  = sum(
            1 for _, _, ed in graph.edges("ego", data=True)
            if ed.get('is_encroaching', False)
        )
        panel_lines = [
            f"Objects    : {n_obj}",
            (f"Closest    : {closest:.1f} m"
             if closest < float('inf') else "Closest    : --"),
            f"Avg dist   : {avg_d:.1f} m",
            f"Approaching: {approaching}",
            f"Encroaching: {encroach_n}",
        ]
        zones = scene_summary.get('objects_by_zone', {})
        if zones:
            panel_lines.append("Zones:")
            for z, cnt in sorted(zones.items()):
                panel_lines.append(f"  {z:<12}: {cnt}")

        line_h = 16
        py0 = SIZE - 10 - line_h * len(panel_lines)
        cv2.rectangle(canvas, (4, py0 - 14), (200, SIZE - 4), (225, 225, 225), -1)
        cv2.rectangle(canvas, (4, py0 - 14), (200, SIZE - 4), (180, 180, 180),  1)
        for i, ln in enumerate(panel_lines):
            cv2.putText(canvas, ln, (8, py0 + i * line_h),
                        font, 0.32, (50, 50, 50), 1)

        # ── legend (bottom-right, light grey box) ────────────────────────
        legend_items = [
            ('safe',     (0, 160, 0),   'Safe'),
            ('low',      (30, 160, 30), 'Low risk'),
            ('medium',   (0, 130, 200), 'Medium'),
            ('high',     (0, 60, 220),  'High risk'),
            ('critical', (0, 0, 200),   'Critical'),
        ]
        n_leg = len(legend_items) + 2   # +2 for encroach + lane lines
        lx0   = SIZE - 140
        ly0   = SIZE - 12 - 18 * n_leg
        cv2.rectangle(canvas, (lx0 - 6, ly0 - 18), (SIZE - 4, SIZE - 4),
                      (225, 225, 225), -1)
        cv2.rectangle(canvas, (lx0 - 6, ly0 - 18), (SIZE - 4, SIZE - 4),
                      (180, 180, 180),  1)
        for i, (_, lc, lbl) in enumerate(legend_items):
            ly = ly0 + i * 18
            cv2.circle(canvas, (lx0 + 7, ly - 4), 6, (255, 255, 255), -1)
            cv2.circle(canvas, (lx0 + 7, ly - 4), 6, lc, 2)
            cv2.putText(canvas, lbl, (lx0 + 18, ly), font, 0.31, (40, 40, 40), 1)
        # Encroachment marker
        ly = ly0 + len(legend_items) * 18
        cv2.circle(canvas, (lx0 + 7, ly - 4), 6, (255, 255, 255), -1)
        cv2.circle(canvas, (lx0 + 7, ly - 4), 6, (0, 0, 180), 3)
        cv2.putText(canvas, "Lane encroach", (lx0 + 18, ly), font, 0.31, (40, 40, 40), 1)
        # Lane boundary marker
        ly += 18
        for dx in range(0, 16, 5):
            cv2.line(canvas, (lx0 + 3 + dx, ly - 4), (lx0 + 3 + dx + 3, ly - 4),
                     (160, 140, 0), 2)
        cv2.putText(canvas, "Lane boundary", (lx0 + 18, ly), font, 0.31, (40, 40, 40), 1)

        # ── title bar ────────────────────────────────────────────────────
        cv2.putText(canvas, "Scene Graph  (Bird's-Eye View)",
                    (8, 18), font, 0.44, (50, 50, 50), 1)
        cv2.putText(canvas, f"1 px = {1.0/PX_PER_M:.2f} m",
                    (8, 34), font, 0.30, (120, 120, 120), 1)

        return canvas

    # ── session print ────────────────────────────────────────────────────────

    def print_summary(self):
        print("\n" + "=" * 60)
        print("  SESSION SUMMARY")
        print("=" * 60)
        print(f"  Frames processed : {self.frame_count}")
        if self.fps_history:
            print(f"  Average FPS      : {np.mean(self.fps_history):.1f}")
        if self.safety_eval:
            s = self.safety_eval.get_session_summary()
            print(f"  Final score      : {s['final_score']:.1f}")
            print(f"  Average score    : {s['average_score']:.1f}")
            print(f"  Min score        : {s['min_score']:.1f}")
            print(f"  Safety rating    : {s['safety_rating']}")
            print(f"  Total violations : {s['total_violations']}")
        print("=" * 60)


# ─────────────────────────────────────────────────────────────────────────────
# Run loops
# ─────────────────────────────────────────────────────────────────────────────

def run_device_session(args):
    """Main loop for device-collected data."""
    if not DEVICE_LOADER_OK:
        print("[ERROR] device_loader.py is missing. Cannot load device data.")
        sys.exit(1)

    print(f"\n{'='*60}")
    print(f"  EgoRiderNet  –  Device Session")
    print(f"  Session : {args.session}")
    print(f"{'='*60}\n")

    loader = DeviceDataLoader(
        session_path  = args.session,
        gyro_in_degs  = args.gyro_degs,
        accel_in_mg   = args.accel_mg,
        lidar_suffix  = args.lidar_suffix,
    )

    # Push calibration from session into config
    _apply_device_calibration(loader.get_calibration())

    pipeline = EgoRiderPipeline()

    writer  = None
    paused  = False
    vis_frame = None

    max_frames = args.max_frames or len(loader)
    print(f"Processing {min(max_frames, len(loader))} frames.")
    print("Press  Q=quit  P=pause  S=screenshot\n")

    try:
        while True:
            if not paused:
                packet = loader.get_next_packet()
                if packet is None or pipeline.frame_count >= max_frames:
                    print("\n[Done] End of session.")
                    break

                vis_frame, report, verdict = pipeline.process_packet(packet)

                if writer is None and args.save_video:
                    writer = _make_writer(args.save_video, vis_frame.shape)
                if writer:
                    writer.write(vis_frame)

            if vis_frame is not None:
                cv2.imshow(config.VISUALIZATION['window_name'], vis_frame)

            key = cv2.waitKey(1) & 0xFF
            if key == ord('q'):
                print("\n[Quit] User requested stop.")
                break
            elif key == ord('p'):
                paused = not paused
                print(f"[{'Paused' if paused else 'Resumed'}]")
            elif key == ord('s') and vis_frame is not None:
                fname = f"screenshot_{pipeline.frame_count:05d}.png"
                cv2.imwrite(fname, vis_frame)
                print(f"[Screenshot] {fname}")

    except KeyboardInterrupt:
        print("\n[Interrupted]")
    finally:
        if writer:
            writer.release()
        cv2.destroyAllWindows()
        pipeline.print_summary()


def run_kitti_session(args):
    """Main loop for KITTI dataset."""
    if not KITTI_OK:
        print("[ERROR] kitti_loader.py is missing.")
        sys.exit(1)

    kitti_path = args.kitti or auto_detect_kitti_dataset()
    if not kitti_path:
        print("[ERROR] KITTI path not found. Use --kitti /path/to/kitti")
        sys.exit(1)

    print(f"\n{'='*60}")
    print(f"  EgoRiderNet  –  KITTI Mode")
    print(f"  Path : {kitti_path}")
    print(f"{'='*60}\n")

    loader = KittiDataLoader(
        data_root    = kitti_path,
        sequence     = args.sequence,
        dataset_type = 'raw',
    )

    pipeline  = EgoRiderPipeline()
    writer    = None
    paused    = False
    vis_frame = None

    max_frames = args.max_frames or len(loader)
    print(f"Processing {min(max_frames, len(loader))} frames.")
    print("Press  Q=quit  P=pause  S=screenshot\n")

    # Wrap KITTI frames into SensorPackets (no IMU — zeros)
    try:
        idx = 0
        while idx < min(max_frames, len(loader)):
            if not paused:
                image_rgb, lidar_pts = loader[idx]

                # Try to get real IMU + GPS from the OXTS folder.
                # If the sequence has no oxts/ directory get_oxts() returns (None, None)
                # and we fall back to the dummy packet so the system still runs.
                imu_frame, gps_frame = loader.get_oxts(idx)

                if imu_frame is not None and IMU_OK:
                    # Real OXTS data — build a proper SensorPacket.
                    # imu.real=True is already set inside load_oxts_frame so
                    # the rider overlay will be shown.
                    packet = SensorPacket(
                        timestamp_ns = int(imu_frame.timestamp * 1e9),
                        image        = image_rgb,
                        lidar_points = lidar_pts,
                        imu          = imu_frame,
                        imu_buffer   = [imu_frame],  # one sample per camera frame
                        gps          = gps_frame,
                    )
                elif IMU_OK:
                    # No OXTS folder — dummy packet, overlay suppressed.
                    dummy_imu = IMUFrame(timestamp=time.time())
                    dummy_imu.real = False
                    packet = SensorPacket(
                        timestamp_ns = int(time.time_ns()),
                        image        = image_rgb,
                        lidar_points = lidar_pts,
                        imu          = dummy_imu,
                        imu_buffer   = [],
                        gps          = None,
                    )
                else:
                    # Minimal duck-typed packet
                    class _Pkt:
                        pass
                    packet = _Pkt()
                    packet.image        = image_rgb
                    packet.lidar_points = lidar_pts
                    packet.imu          = None
                    packet.imu_buffer   = []
                    packet.gps          = None
                    packet.timestamp_ns = int(time.time_ns())

                vis_frame, report, verdict = pipeline.process_packet(packet)
                idx += 1

                if writer is None and args.save_video:
                    writer = _make_writer(args.save_video, vis_frame.shape)
                if writer:
                    writer.write(vis_frame)

            if vis_frame is not None:
                cv2.imshow(config.VISUALIZATION['window_name'], vis_frame)

            key = cv2.waitKey(1) & 0xFF
            if key == ord('q'):
                break
            elif key == ord('p'):
                paused = not paused
                print(f"[{'Paused' if paused else 'Resumed'}]")
            elif key == ord('s') and vis_frame is not None:
                fname = f"screenshot_{pipeline.frame_count:05d}.png"
                cv2.imwrite(fname, vis_frame)
                print(f"[Screenshot] {fname}")

    except KeyboardInterrupt:
        print("\n[Interrupted]")
    finally:
        if writer:
            writer.release()
        cv2.destroyAllWindows()
        pipeline.print_summary()


# ─────────────────────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────────────────────

def main():
    p = argparse.ArgumentParser(
        description="EgoRiderNet – run on device or KITTI data",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )

    # --- Data source (mutually exclusive) ---
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument(
        '--session', '-s', metavar='FOLDER',
        help='Path to device-collected session folder  (recommended)',
    )
    src.add_argument(
        '--kitti', '-k', metavar='PATH',
        help='Path to KITTI dataset root',
    )

    # --- Device data options ---
    p.add_argument(
        '--gyro-degs', action='store_true',
        help='IMU gyroscope was logged in degrees/s (will be converted to rad/s)',
    )
    p.add_argument(
        '--accel-mg', action='store_true',
        help='IMU accelerometer was logged in milli-g (will be converted to m/s²)',
    )
    p.add_argument(
        '--lidar-suffix', default='_rotating', metavar='SUFFIX',
        help='Suffix of LiDAR .bin files, e.g. "_rotating" → 000001_rotating.bin  '
             '(default: _rotating). Use empty string "" if files are plain 000001.bin',
    )

    # --- KITTI options ---
    p.add_argument(
        '--sequence', metavar='SEQ',
        help='KITTI sequence name (e.g. 2011_09_26_drive_0001_sync)',
    )

    # --- Common options ---
    p.add_argument(
        '--save-video', metavar='OUTPUT.mp4',
        help='Save annotated output to a video file',
    )
    p.add_argument(
        '--max-frames', type=int, default=None, metavar='N',
        help='Stop after N frames',
    )
    p.add_argument(
        '--no-gpu', action='store_true',
        help='Disable GPU even if available (useful for the Raspberry Pi)',
    )

    args = p.parse_args()

    if args.no_gpu:
        config.PERFORMANCE['use_gpu'] = False
        print("[Config] GPU disabled.")

    if args.session:
        run_device_session(args)
    else:
        run_kitti_session(args)


if __name__ == '__main__':
    main()
