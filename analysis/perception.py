"""
perception.py - Research-Grade Perception Module
Integrates SOTA: YOLOv8/RT-DETR, ByteTrack, DepthAnything V2, Ego-Motion
"""

import cv2
import numpy as np
from dataclasses import dataclass, field
from typing import List, Dict, Tuple, Optional, Any
from collections import deque
from abc import ABC, abstractmethod
import config

# Optional imports with fallbacks
try:
    import torch
    import torch.nn.functional as F
    TORCH_AVAILABLE = True
except ImportError:
    TORCH_AVAILABLE = False

try:
    from ultralytics import YOLO
    YOLO_AVAILABLE = True
except ImportError:
    YOLO_AVAILABLE = False

# =============================================================================
# DATA CLASSES
# =============================================================================

@dataclass
class Detection:
    """Single detection with rich attributes."""
    bbox: np.ndarray              # [x1, y1, x2, y2]
    confidence: float
    class_id: int
    class_name: str
    center: np.ndarray = None
    embedding: np.ndarray = None  # Re-ID feature
    
    def __post_init__(self):
        if self.center is None:
            self.center = np.array([
                (self.bbox[0] + self.bbox[2]) / 2,
                (self.bbox[1] + self.bbox[3]) / 2
            ])

@dataclass
class TrackedObject:
    """Tracked object with full state estimation."""
    track_id: int
    bbox: np.ndarray
    class_id: int
    class_name: str
    confidence: float
    center: np.ndarray
    
    # Kinematics
    velocity: np.ndarray = field(default_factory=lambda: np.zeros(2))
    acceleration: np.ndarray = field(default_factory=lambda: np.zeros(2))
    
    # 3D state (from fusion)
    distance: float = -1.0
    depth_confidence: float = 0.0
    position_3d: np.ndarray = None
    velocity_3d: np.ndarray = None
    relative_velocity: float = 0.0
    
    # Classification
    class_history: Dict[int, int] = field(default_factory=dict)
    smoothed_class_id: int = -1
    is_static: bool = False
    
    # Tracking state
    age: int = 0
    hits: int = 1
    time_since_update: int = 0
    state: str = "tentative"  # tentative, confirmed, lost
    
    # History
    history: deque = field(default_factory=lambda: deque(maxlen=50))
    
    def predict(self, dt: float = 1/30):
        """Kalman-style prediction step."""
        # Update velocity with acceleration
        self.velocity = self.velocity + self.acceleration * dt
        
        # Update position
        self.center = self.center + self.velocity
        self.bbox[:2] += self.velocity
        self.bbox[2:] += self.velocity
        
        self.age += 1
        self.time_since_update += 1
        
        # Decay acceleration
        self.acceleration *= 0.9
    
    def update(self, detection: Detection, dt: float = 1/30):
        """Update track with new detection."""
        new_center = detection.center.copy()
        
        # Compute velocity and acceleration
        old_velocity = self.velocity.copy()
        self.velocity = 0.7 * self.velocity + 0.3 * (new_center - self.center) / dt
        self.acceleration = 0.7 * self.acceleration + 0.3 * (self.velocity - old_velocity) / dt
        
        # Update state
        self.bbox = detection.bbox.copy()
        self.center = new_center
        self.confidence = detection.confidence
        self.hits += 1
        self.time_since_update = 0
        
        # Update class voting
        self.class_history[detection.class_id] = self.class_history.get(detection.class_id, 0) + 1
        self.smoothed_class_id = max(self.class_history, key=self.class_history.get)
        
        # State transition
        if self.hits >= config.TRACKING['min_hits']:
            self.state = "confirmed"
        
        # Store history
        self.history.append({
            'center': self.center.copy(),
            'bbox': self.bbox.copy(),
            'velocity': self.velocity.copy(),
            'distance': self.distance,
            'timestamp': self.age
        })

# =============================================================================
# DETECTOR (YOLOv8 / RT-DETR)
# =============================================================================

class Detector:
    """High-performance object detector using YOLOv8 or RT-DETR."""
    
    def __init__(self, model_name: str = None):
        model_name = model_name or config.MODEL.detector_backbone
        self.model = None
        self.device = 'cuda' if config.PERFORMANCE['use_gpu'] and TORCH_AVAILABLE else 'cpu'
        
        if YOLO_AVAILABLE:
            try:
                self.model = YOLO(f"{model_name}.pt")
                if self.device == 'cuda':
                    self.model.to('cuda')
                print(f"[Detector] Loaded {model_name} on {self.device}")
            except Exception as e:
                print(f"[Detector] Failed to load model: {e}")
        else:
            print("[Detector] YOLO not available, using mock detector")
    
    def detect(self, frame: np.ndarray) -> List[Detection]:
        """Run detection on frame."""
        if self.model is None:
            return self._mock_detect(frame)
        
        results = self.model(
            frame,
            conf=config.DETECTION['confidence_threshold'],
            iou=config.DETECTION['nms_iou_threshold'],
            max_det=config.DETECTION['max_detections'],
            classes=config.TRACKED_CLASSES,
            verbose=False
        )[0]
        
        detections = []
        for box in results.boxes:
            cls_id = int(box.cls[0])
            bbox = box.xyxy[0].cpu().numpy()
            conf = float(box.conf[0])
            
            # Filter small boxes
            area = (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
            if area < config.DETECTION['min_box_area']:
                continue
            
            detections.append(Detection(
                bbox=bbox,
                confidence=conf,
                class_id=cls_id,
                class_name=config.CLASS_NAMES.get(cls_id, 'Unknown')
            ))
        
        return detections
    
    def _mock_detect(self, frame: np.ndarray) -> List[Detection]:
        """Generate mock detections for testing."""
        h, w = frame.shape[:2]
        return [
            Detection(
                bbox=np.array([w*0.35, h*0.4, w*0.65, h*0.7]),
                confidence=0.85, class_id=2, class_name='Car'
            ),
            Detection(
                bbox=np.array([w*0.08, h*0.5, w*0.15, h*0.8]),
                confidence=0.75, class_id=0, class_name='Pedestrian'
            ),
        ]

# =============================================================================
# TRACKER (ByteTrack-style with Kalman Filter)
# =============================================================================

class KalmanBoxTracker:
    """Kalman filter for bounding box tracking."""
    
    count = 0
    
    def __init__(self, detection: Detection):
        # State: [x, y, w, h, vx, vy, vw, vh]
        self.kf_state = np.zeros(8)
        bbox = detection.bbox
        self.kf_state[:4] = [
            (bbox[0] + bbox[2]) / 2,  # cx
            (bbox[1] + bbox[3]) / 2,  # cy
            bbox[2] - bbox[0],        # w
            bbox[3] - bbox[1]         # h
        ]
        
        # Covariance
        self.kf_cov = np.eye(8) * 10
        self.kf_cov[4:, 4:] *= 100  # High uncertainty on velocity
        
        self.id = KalmanBoxTracker.count
        KalmanBoxTracker.count += 1
        
        self.hits = 1
        self.age = 0
        self.time_since_update = 0
        self.history = []
    
    def predict(self) -> np.ndarray:
        """Predict next state."""
        # Simple constant velocity model
        F = np.eye(8)
        F[:4, 4:] = np.eye(4)  # Position += Velocity
        
        self.kf_state = F @ self.kf_state
        self.kf_cov = F @ self.kf_cov @ F.T + np.eye(8) * 0.01
        
        self.age += 1
        self.time_since_update += 1
        
        return self.get_bbox()
    
    def update(self, detection: Detection):
        """Update with measurement."""
        bbox = detection.bbox
        z = np.array([
            (bbox[0] + bbox[2]) / 2,
            (bbox[1] + bbox[3]) / 2,
            bbox[2] - bbox[0],
            bbox[3] - bbox[1]
        ])
        
        H = np.zeros((4, 8))
        H[:4, :4] = np.eye(4)
        
        R = np.eye(4) * 1.0  # Measurement noise
        
        # Kalman update
        y = z - H @ self.kf_state
        S = H @ self.kf_cov @ H.T + R
        K = self.kf_cov @ H.T @ np.linalg.inv(S)
        
        self.kf_state = self.kf_state + K @ y
        self.kf_cov = (np.eye(8) - K @ H) @ self.kf_cov
        
        self.hits += 1
        self.time_since_update = 0
        self.history.append(self.get_bbox())
    
    def get_bbox(self) -> np.ndarray:
        """Get current bbox [x1, y1, x2, y2]."""
        cx, cy, w, h = self.kf_state[:4]
        return np.array([cx - w/2, cy - h/2, cx + w/2, cy + h/2])
    
    def get_velocity(self) -> np.ndarray:
        """Get velocity [vx, vy]."""
        return self.kf_state[4:6]

class ByteTracker:
    """ByteTrack-style multi-object tracker."""
    
    def __init__(self):
        self.trackers: List[KalmanBoxTracker] = []
        self.frame_count = 0
        self.track_objects: Dict[int, TrackedObject] = {}
    
    def update(self, detections: List[Detection]) -> List[TrackedObject]:
        """Update tracks with new detections."""
        self.frame_count += 1
        
        # Predict existing tracks
        for tracker in self.trackers:
            tracker.predict()
        
        # Split detections by confidence
        high_dets = [d for d in detections if d.confidence >= config.TRACKING['high_thresh']]
        low_dets = [d for d in detections if config.TRACKING['low_thresh'] <= d.confidence < config.TRACKING['high_thresh']]
        
        # First association: high confidence detections
        unmatched_trackers = list(range(len(self.trackers)))
        unmatched_dets = list(range(len(high_dets)))
        
        if len(self.trackers) > 0 and len(high_dets) > 0:
            matched, unmatched_dets, unmatched_trackers = self._associate(
                high_dets, [self.trackers[i] for i in range(len(self.trackers))],
                config.TRACKING['iou_threshold']
            )
            
            for det_idx, trk_idx in matched:
                self.trackers[trk_idx].update(high_dets[det_idx])
                self._update_track_object(self.trackers[trk_idx], high_dets[det_idx])
        
        # Second association: low confidence detections with remaining trackers
        remaining_trackers = [self.trackers[i] for i in unmatched_trackers]
        if len(remaining_trackers) > 0 and len(low_dets) > 0:
            matched2, _, still_unmatched = self._associate(
                low_dets, remaining_trackers, config.TRACKING['iou_threshold']
            )
            
            for det_idx, trk_idx in matched2:
                remaining_trackers[trk_idx].update(low_dets[det_idx])
                self._update_track_object(remaining_trackers[trk_idx], low_dets[det_idx])
                unmatched_trackers.remove(self.trackers.index(remaining_trackers[trk_idx]))
        
        # Create new tracks for unmatched high-confidence detections
        for det_idx in unmatched_dets:
            if high_dets[det_idx].confidence >= config.TRACKING['new_track_thresh']:
                new_tracker = KalmanBoxTracker(high_dets[det_idx])
                self.trackers.append(new_tracker)
                self._create_track_object(new_tracker, high_dets[det_idx])
        
        # Remove dead tracks
        self.trackers = [t for t in self.trackers if t.time_since_update <= config.TRACKING['max_age']]
        
        # Return confirmed tracks
        results = []
        for tracker in self.trackers:
            if tracker.id in self.track_objects:
                obj = self.track_objects[tracker.id]
                if obj.state == "confirmed" and tracker.time_since_update == 0:
                    results.append(obj)
        
        return results
    
    def _associate(self, detections: List[Detection], trackers: List[KalmanBoxTracker], 
                   iou_thresh: float) -> Tuple[List, List, List]:
        """Associate detections to trackers using IOU."""
        if len(trackers) == 0:
            return [], list(range(len(detections))), []
        if len(detections) == 0:
            return [], [], list(range(len(trackers)))
        
        # Compute IOU matrix
        iou_matrix = np.zeros((len(detections), len(trackers)))
        for d, det in enumerate(detections):
            for t, trk in enumerate(trackers):
                iou_matrix[d, t] = self._iou(det.bbox, trk.get_bbox())
        
        # Greedy matching
        matched = []
        unmatched_dets = set(range(len(detections)))
        unmatched_trks = set(range(len(trackers)))
        
        while iou_matrix.size > 0 and iou_matrix.max() >= iou_thresh:
            d, t = np.unravel_index(iou_matrix.argmax(), iou_matrix.shape)
            matched.append((d, t))
            unmatched_dets.discard(d)
            unmatched_trks.discard(t)
            iou_matrix[d, :] = 0
            iou_matrix[:, t] = 0
        
        return matched, list(unmatched_dets), list(unmatched_trks)
    
    @staticmethod
    def _iou(bbox1: np.ndarray, bbox2: np.ndarray) -> float:
        """Compute IOU between two bboxes."""
        x1 = max(bbox1[0], bbox2[0])
        y1 = max(bbox1[1], bbox2[1])
        x2 = min(bbox1[2], bbox2[2])
        y2 = min(bbox1[3], bbox2[3])
        
        inter = max(0, x2 - x1) * max(0, y2 - y1)
        area1 = (bbox1[2] - bbox1[0]) * (bbox1[3] - bbox1[1])
        area2 = (bbox2[2] - bbox2[0]) * (bbox2[3] - bbox2[1])
        union = area1 + area2 - inter
        
        return inter / union if union > 0 else 0
    
    def _create_track_object(self, tracker: KalmanBoxTracker, detection: Detection):
        """Create TrackedObject from new tracker."""
        self.track_objects[tracker.id] = TrackedObject(
            track_id=tracker.id,
            bbox=tracker.get_bbox(),
            class_id=detection.class_id,
            class_name=detection.class_name,
            confidence=detection.confidence,
            center=tracker.kf_state[:2].copy()
        )
    
    def _update_track_object(self, tracker: KalmanBoxTracker, detection: Detection):
        """Update TrackedObject from tracker."""
        if tracker.id not in self.track_objects:
            self._create_track_object(tracker, detection)
            return
        
        obj = self.track_objects[tracker.id]
        obj.update(detection)
        obj.bbox = tracker.get_bbox()
        obj.center = tracker.kf_state[:2].copy()
        obj.velocity = tracker.get_velocity()

# =============================================================================
# DEPTH ESTIMATOR (DepthAnything V2)
# =============================================================================

class DepthEstimator:
    """Monocular depth estimation using DepthAnything V2."""
    
    def __init__(self):
        self.model = None
        self.device = 'cuda' if config.PERFORMANCE['use_gpu'] and TORCH_AVAILABLE else 'cpu'
        self.transform = None
        
        self._load_model()
    
    def _load_model(self):
        """Load DepthAnything V2 model."""
        if not TORCH_AVAILABLE:
            print("[DepthEstimator] PyTorch not available")
            return
        
        try:
            # Try to load from HuggingFace hub
            from transformers import pipeline
            self.model = pipeline(
                task="depth-estimation",
                model="depth-anything/Depth-Anything-V2-Large-hf",
                device=0 if self.device == 'cuda' else -1
            )
            print("[DepthEstimator] Loaded DepthAnything V2 Large")
        except Exception as e:
            print(f"[DepthEstimator] Could not load DepthAnything: {e}")
            print("[DepthEstimator] Using fallback depth estimation")
    
    def estimate(self, frame: np.ndarray) -> np.ndarray:
        """Estimate depth map from RGB frame."""
        if self.model is None:
            return self._fallback_depth(frame)
        
        try:
            from PIL import Image
            pil_image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            result = self.model(pil_image)
            depth = np.array(result["depth"])
            
            # Resize to match input
            depth = cv2.resize(depth, (frame.shape[1], frame.shape[0]))
            return depth
        except Exception as e:
            return self._fallback_depth(frame)
    
    def _fallback_depth(self, frame: np.ndarray) -> np.ndarray:
        """Simple gradient-based depth fallback."""
        h, w = frame.shape[:2]
        depth = np.zeros((h, w), dtype=np.float32)
        
        # Assume depth increases with y (lower = farther in road scenes)
        for y in range(h):
            depth[y, :] = config.DEPTH['max_depth'] * (1 - y / h)
        
        return depth
    
    def get_depth_at_bbox(self, depth_map: np.ndarray, bbox: np.ndarray, 
                          shrink: float = 0.2) -> Tuple[float, float]:
        """Get depth statistics within a bounding box."""
        x1, y1, x2, y2 = bbox.astype(int)
        h, w = depth_map.shape[:2]
        
        # Shrink bbox to focus on center
        bw, bh = x2 - x1, y2 - y1
        x1 = max(0, int(x1 + bw * shrink))
        x2 = min(w, int(x2 - bw * shrink))
        y1 = max(0, int(y1 + bh * shrink))
        y2 = min(h, int(y2 - bh * shrink))
        
        if x2 <= x1 or y2 <= y1:
            return -1.0, 0.0
        
        roi = depth_map[y1:y2, x1:x2]
        if roi.size == 0:
            return -1.0, 0.0
        
        median_depth = float(np.median(roi))
        std_depth = float(np.std(roi))
        
        return median_depth, std_depth

# =============================================================================
# EGO-MOTION ESTIMATOR
# =============================================================================

class EgoMotionEstimator:
    """Estimate camera ego-motion using optical flow on background."""
    
    def __init__(self):
        self.prev_gray = None
        self.prev_points = None
        self.ego_motion = np.zeros(2)
        self.ego_speed = 0.0
        
        cfg = config.EGO_MOTION
        self.lk_params = dict(
            winSize=cfg['lk_win_size'],
            maxLevel=cfg['lk_max_level'],
            criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 10, 0.03)
        )
        self.feature_params = dict(
            maxCorners=cfg['feature_max_corners'],
            qualityLevel=cfg['feature_quality'],
            minDistance=cfg['feature_min_distance'],
            blockSize=7
        )
    
    def update(self, frame: np.ndarray) -> np.ndarray:
        """Update ego-motion estimate from new frame."""
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        h, w = gray.shape
        
        if self.prev_gray is None:
            self.prev_gray = gray.copy()
            self._detect_features(gray)
            return self.ego_motion
        
        if self.prev_points is None or len(self.prev_points) < 10:
            self._detect_features(gray)
            if self.prev_points is None or len(self.prev_points) < 10:
                self.prev_gray = gray.copy()
                return self.ego_motion
        
        # Compute optical flow
        curr_points, status, _ = cv2.calcOpticalFlowPyrLK(
            self.prev_gray, gray, self.prev_points, None, **self.lk_params
        )
        
        if curr_points is not None and status is not None:
            good_mask = status.ravel() == 1
            
            if np.sum(good_mask) > 5:
                prev_good = self.prev_points[good_mask].reshape(-1, 2)
                curr_good = curr_points[good_mask].reshape(-1, 2)
                
                flow = curr_good - prev_good
                self.ego_motion = np.median(flow, axis=0).flatten()
                
                # Estimate speed from lower image region
                lower_mask = prev_good[:, 1] > h * 0.7
                if np.sum(lower_mask) > 3:
                    lower_flow = flow[lower_mask]
                    self.ego_speed = np.median(np.linalg.norm(lower_flow, axis=1))
                
                self.prev_points = curr_good.reshape(-1, 1, 2).astype(np.float32)
        
        if self.prev_points is None or len(self.prev_points) < 30:
            self._detect_features(gray)
        
        self.prev_gray = gray.copy()
        return self.ego_motion
    
    def _detect_features(self, gray: np.ndarray):
        """Detect features in background region."""
        h, w = gray.shape
        cfg = config.EGO_MOTION['background_roi']
        
        mask = np.zeros_like(gray)
        y1 = int(h * cfg['y_start'])
        y2 = int(h * cfg['y_end'])
        x_margin = int(w * cfg['x_margin'])
        mask[y1:y2, x_margin:w-x_margin] = 255
        
        points = cv2.goodFeaturesToTrack(gray, mask=mask, **self.feature_params)
        
        if points is not None and len(points) > 0:
            self.prev_points = points.reshape(-1, 1, 2).astype(np.float32)
        else:
            self.prev_points = None
    
    def compensate_motion(self, obj: TrackedObject) -> Tuple[bool, np.ndarray]:
        """Classify object as static/dynamic after ego-motion compensation."""
        velocity = np.asarray(obj.velocity).flatten()[:2]
        if len(velocity) < 2:
            velocity = np.zeros(2)
        
        h, w = config.CAMERA.height, config.CAMERA.width
        center = np.asarray(obj.center).flatten()[:2]
        
        # Expected flow based on position (focus of expansion model)
        dist_from_center = np.linalg.norm(center - np.array([w/2, h/2])) / (w/2)
        scale = 0.5 + 0.5 * dist_from_center
        
        y_ratio = center[1] / h if h > 0 else 0.5
        if y_ratio > 0.5:
            scale *= (1.0 + (y_ratio - 0.5))
        
        expected_flow = self.ego_motion * scale
        compensated = velocity - expected_flow
        is_static = np.linalg.norm(compensated) < config.EGO_MOTION['static_threshold']
        
        return is_static, compensated