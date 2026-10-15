"""
config.py - Research-Grade Configuration for EgoRiderNet (UPDATED)
Motorcycle Safety Score Prediction System - KITTI Integration
"""

import numpy as np
from dataclasses import dataclass, field
from typing import Dict, List, Tuple, Optional
from enum import Enum

# =============================================================================
# MODEL ARCHITECTURE CONFIGURATION (UPGRADED TO SOTA)
# =============================================================================

@dataclass
class ModelConfig:
    """Configuration for neural network models."""
    # UPGRADED: Use largest YOLO model for maximum accuracy
    detector_backbone: str = "yolov8x"  # yolov8n/s/m/l/x - USING X FOR SOTA
    depth_model: str = "depth_anything_v2_vitl"  # vitl/vitb/vits
    tracker_type: str = "bytetrack"  # bytetrack, ocsort, botsort
    
    # Feature dimensions
    bev_feature_dim: int = 256
    scene_graph_dim: int = 128
    temporal_dim: int = 64
    
    # Transformer settings
    num_attention_heads: int = 8
    num_transformer_layers: int = 6
    dropout: float = 0.1
    
    # Input resolution
    input_height: int = 720
    input_width: int = 1280
    depth_input_size: int = 518  # DepthAnything V2 optimal

MODEL = ModelConfig()

# =============================================================================
# CAMERA INTRINSICS & EXTRINSICS (DYNAMIC FOR KITTI)
# =============================================================================

@dataclass
class CameraConfig:
    """Camera calibration parameters - will be updated by KITTI loader."""
    # Default KITTI-like intrinsics (will be overwritten)
    fx: float = 721.5377
    fy: float = 721.5377
    cx: float = 609.5593
    cy: float = 172.854
    
    # Distortion coefficients [k1, k2, p1, p2, k3]
    dist_coeffs: np.ndarray = field(default_factory=lambda: np.zeros(5))
    
    # Image dimensions (will be updated from actual images)
    width: int = 1242
    height: int = 375
    
    @property
    def intrinsic_matrix(self) -> np.ndarray:
        return np.array([
            [self.fx, 0, self.cx],
            [0, self.fy, self.cy],
            [0, 0, 1]
        ], dtype=np.float64)

CAMERA = CameraConfig()

# KITTI Velodyne to Camera Extrinsics (default, will be updated by loader)
LIDAR_TO_CAMERA = np.array([
    [7.533745e-03, -9.999714e-01, -6.166020e-04, -4.069766e-03],
    [1.480249e-02, 7.280733e-04, -9.998902e-01, -7.631618e-02],
    [9.998621e-01, 7.523790e-03, 1.480755e-02, -2.717806e-01],
    [0.0, 0.0, 0.0, 1.0]
], dtype=np.float64)

# =============================================================================
# OBJECT DETECTION CONFIGURATION
# =============================================================================

class ObjectClass(Enum):
    """Object classes for detection."""
    PEDESTRIAN = 0
    BICYCLE = 1
    CAR = 2
    MOTORCYCLE = 3
    BUS = 5
    TRUCK = 7
    
TRACKED_CLASSES = [0, 1, 2, 3, 5, 7]

CLASS_NAMES = {
    0: 'Pedestrian', 1: 'Bicycle', 2: 'Car',
    3: 'Motorcycle', 5: 'Bus', 7: 'Truck'
}

# Class-specific 3D dimensions (meters) - KITTI-aligned
CLASS_DIMENSIONS = {
    'Pedestrian': {'height': 1.75, 'width': 0.6, 'length': 0.6},
    'Bicycle': {'height': 1.2, 'width': 0.6, 'length': 1.7},
    'Car': {'height': 1.52, 'width': 1.63, 'length': 3.88},  # KITTI average
    'Motorcycle': {'height': 1.4, 'width': 0.8, 'length': 2.11},
    'Bus': {'height': 3.44, 'width': 2.84, 'length': 12.7},
    'Truck': {'height': 3.0, 'width': 2.5, 'length': 8.34},
}

# Detection thresholds - ADJUSTED for KITTI with YOLOv8x
DETECTION = {
    'confidence_threshold': 0.35,  # Slightly lower for real-world
    'nms_iou_threshold': 0.5,
    'max_detections': 100,
    'min_box_area': 100,  # pixels^2
}

# =============================================================================
# TRACKING CONFIGURATION (ByteTrack-style)
# =============================================================================

TRACKING = {
    'max_age': 30,           # Max frames to keep lost track
    'min_hits': 3,           # Min detections before confirmed
    'iou_threshold': 0.3,    # IOU for matching
    'high_thresh': 0.6,      # High confidence threshold
    'low_thresh': 0.1,       # Low confidence for second association
    'new_track_thresh': 0.7, # Threshold for new track creation
    'buffer_size': 30,       # Frame buffer for re-ID
}

# =============================================================================
# DEPTH ESTIMATION CONFIGURATION
# =============================================================================

DEPTH = {
    'model': 'depth_anything_v2',
    'encoder': 'vitl',  # vits, vitb, vitl, vitg
    'input_size': 518,
    'max_depth': 80.0,  # meters - KITTI range
    'min_depth': 0.5,
    'scale_recovery': True,  # Use LiDAR for metric scale
}

# =============================================================================
# SENSOR FUSION CONFIGURATION (WITH VALIDATION)
# =============================================================================

FUSION = {
    'method': 'late_fusion',  # early_fusion, late_fusion, deep_fusion
    'lidar_weight': 0.7,
    'depth_weight': 0.3,
    'confidence_fusion': True,
    'temporal_smoothing': True,
    'kalman_process_noise': 0.1,
    'kalman_measurement_noise': 0.3,
    
    # NEW: Consistency validation
    'enable_validation': True,
    'dimension_tolerance': 0.3,  # 30% tolerance for size matching
    'distance_tolerance': 2.0,    # meters tolerance between sensors
}

# LiDAR configuration (KITTI Velodyne HDL-64E)
LIDAR = {
    'max_range': 80.0,
    'min_range': 1.0,  # KITTI starts from 1m
    'height_filter': (-3.0, 2.0),  # meters - ground and above
    'voxel_size': (0.1, 0.1, 0.2),  # for voxelization
}

# =============================================================================
# SCENE GRAPH CONFIGURATION
# =============================================================================

SCENE_GRAPH = {
    'spatial_resolution': 0.5,  # meters
    'max_objects': 50,
    'temporal_window': 10,  # frames
    'edge_distance_threshold': 30.0,  # meters
    
    # GNN configuration
    'gnn_layers': 3,
    'gnn_hidden_dim': 128,
    'gnn_output_dim': 64,
    'use_attention': True,
    'num_heads': 4,
}

# Spatial zones (angles in degrees from forward direction)
SPATIAL_ZONES = {
    'front': (-30, 30),
    'front_left': (-60, -30),
    'front_right': (30, 60),
    'left': (-120, -60),
    'right': (60, 120),
    'rear': (120, 180),  # and (-180, -120)
}

# =============================================================================
# MOTION PREDICTION CONFIGURATION
# =============================================================================

MOTION = {
    'prediction_horizon': 3.0,  # seconds
    'prediction_steps': 30,     # at 10Hz
    'num_modes': 6,             # multimodal predictions
    'history_length': 2.0,      # seconds
    'history_steps': 20,
}

# =============================================================================
# RISK FIELD CONFIGURATION (Novel Contribution)
# =============================================================================

@dataclass
class RiskFieldConfig:
    """Configuration for asymmetric risk field model."""
    # Distance-based risk
    critical_distance: float = 1.0     # meters
    danger_distance: float = 2.0
    warning_distance: float = 5.0
    safe_distance: float = 10.0
    
    # Velocity-based risk
    high_closing_speed: float = 5.0    # m/s
    critical_closing_speed: float = 10.0
    
    # Time-to-collision thresholds - MORE AGGRESSIVE
    ttc_critical: float = 1.5          # seconds
    ttc_warning: float = 3.0
    
    # Anisotropic weights (direction-dependent)
    front_weight: float = 1.5          # Higher risk in front
    side_weight: float = 1.0
    rear_weight: float = 0.5           # Lower risk behind
    
    # Class-specific risk weights
    class_weights: Dict[str, float] = field(default_factory=lambda: {
        'Pedestrian': 1.5,   # Highest priority
        'Bicycle': 1.3,
        'Motorcycle': 1.2,
        'Car': 1.0,
        'Truck': 1.1,
        'Bus': 1.1,
    })

RISK_FIELD = RiskFieldConfig()

# =============================================================================
# TEMPORAL FILTERING PARAMETERS
# =============================================================================

TEMPORAL = {
    'enabled': True,
    'process_noise_pos': 0.1,
    'process_noise_vel': 0.5,
    'measurement_noise': 0.3,
    'confidence_decay': 0.95,
    'confidence_boost': 1.1,
    'min_confidence': 0.3,
    'history_length': 15,
    'prediction_horizon': 30,
}

# =============================================================================
# SAFETY THRESHOLDS
# =============================================================================

SAFETY_THRESHOLDS = {
    'ttc_critical': 1.5,
    'ttc_warning': 3.0,
    'ttc_safe': 5.0,
    'distance_critical': 5.0,
    'distance_warning': 10.0,
    'distance_safe': 20.0,
    'speed_threshold_slow': 20.0,
    'speed_threshold_fast': 60.0,
    'min_detection_conf': 0.25,
    'min_tracking_conf': 0.5,
    'safety_score_alpha': 0.3,  # EMA smoothing factor
    'safety_score_window': 5,
}

# =============================================================================
# SAFETY SCORING CONFIGURATION (HIGHLY REACTIVE)
# =============================================================================

SAFETY = {
    'initial_score': 100.0,
    'min_score': 0.0,
    'max_score': 100.0,
    'recovery_rate': 0.5,        # INCREASED: Faster recovery when safe
    'smoothing_factor': 0.75,    # REDUCED: More reactive (was 0.95)
}

# Violation penalties (points deducted per frame) - NON-LINEAR FOR CRITICAL
PENALTIES = {
    'critical_collision': 30.0,      # INCREASED for critical threats
    'imminent_collision': 20.0,      # INCREASED
    'tailgating': 5.0,
    'high_closing_speed': 10.0,      # INCREASED
    'lane_departure': 4.0,
    'pedestrian_proximity': 12.0,    # INCREASED
    'cut_off': 12.0,
    'multiple_threats': 4.0,         # INCREASED per additional threat
}

# Non-linear penalty multipliers for critical situations
PENALTY_MULTIPLIERS = {
    'ttc_critical': 3.0,    # 3x penalty when TTC < 1.5s
    'ttc_warning': 1.5,     # 1.5x penalty when TTC < 3.0s
    'distance_critical': 2.5,  # 2.5x when distance < 2m
    'closing_speed': 2.0,   # 2x when high closing speed
}

# Risk level thresholds
RISK_LEVELS = {
    'safe': (85, 100),
    'caution': (70, 85),
    'warning': (50, 70),
    'danger': (25, 50),
    'critical': (0, 25),
}

# =============================================================================
# EGO VEHICLE (MOTORCYCLE) CONFIGURATION
# =============================================================================

EGO_VEHICLE = {
    'type': 'motorcycle',
    'length': 2.2,           # meters
    'width': 0.8,
    'height': 1.5,
    'camera_height': 1.2,    # From ground
    'camera_pitch': -5.0,    # Degrees, slight downward tilt
}

# =============================================================================
# OPTICAL FLOW / EGO-MOTION CONFIGURATION
# =============================================================================

EGO_MOTION = {
    'method': 'optical_flow',  # optical_flow, imu, visual_odometry
    'lk_win_size': (21, 21),
    'lk_max_level': 3,
    'feature_max_corners': 200,
    'feature_quality': 0.01,
    'feature_min_distance': 20,
    'background_roi': {
        'y_start': 0.6,  # Ratio of image height
        'y_end': 0.95,
        'x_margin': 0.1,
    },
    'static_threshold': 2.0,    # pixels
    'dynamic_threshold': 5.0,
}

# =============================================================================
# VISUALIZATION CONFIGURATION (FIXED UI SCALING)
# =============================================================================

VISUALIZATION = {
    'show_bboxes': True,
    'show_tracks': True,
    'show_depth': True,
    'show_scene_graph': True,
    'show_risk_field': True,
    'show_predictions': True,
    'bbox_thickness': 2,
    'font_scale': 0.5,
    
    # FIXED: Window scaling for standard displays
    'window_name': 'EgoRiderNet - Motorcycle Safety',
    'use_normalized_window': True,
    'target_display_width': 1280,
    'target_display_height': 720,
    'maintain_aspect_ratio': True,
}

# Color scheme (BGR for OpenCV)
COLORS = {
    'ego': (0, 255, 0),
    'pedestrian': (0, 255, 255),
    'bicycle': (255, 255, 0),
    'car': (255, 100, 0),
    'motorcycle': (255, 0, 255),
    'bus': (0, 100, 255),
    'truck': (100, 100, 255),
    'safe': (0, 255, 0),
    'caution': (0, 200, 255),
    'warning': (0, 165, 255),
    'danger': (0, 100, 255),
    'critical': (0, 0, 255),
    'prediction': (255, 200, 0),
    'graph_edge': (180, 180, 180),
}

# =============================================================================
# PERFORMANCE & HARDWARE CONFIGURATION
# =============================================================================

PERFORMANCE = {
    'target_fps': 30,
    'use_gpu': True,
    'gpu_id': 0,
    'use_tensorrt': False,
    'use_fp16': True,
    'num_workers': 4,
    'batch_size': 1,  # For real-time inference
}

# =============================================================================
# LOGGING & OUTPUT CONFIGURATION  
# =============================================================================

OUTPUT = {
    'save_video': False,
    'save_logs': True,
    'log_interval': 100,  # frames
    'output_dir': './output',
    'video_codec': 'mp4v',
}

# =============================================================================
# KITTI DATASET CONFIGURATION
# =============================================================================

KITTI = {
    'data_root': './data/kitti',  # Default location
    'sequence': None,  # Auto-detect if None
    'dataset_type': 'raw',  # 'raw' or 'object'
    'use_kitti': True,  # Set to False to use mock data
    'auto_detect': True,  # Try to auto-detect dataset
}
