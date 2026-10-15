"""
fusion_updated.py - Enhanced Sensor Fusion with Consistency Validation
LiDAR-Visual Consistency Checking for KITTI Dataset
"""

import numpy as np
from dataclasses import dataclass, field
from typing import List, Tuple, Optional, Dict
from collections import deque


@dataclass
class DistanceMeasurement:
    """Single distance measurement with metadata."""
    value: float
    confidence: float
    source: str  # 'lidar', 'depth_nn', 'monocular'
    std: float = 0.0
    num_points: int = 0


@dataclass
class ValidationResult:
    """Result of sensor fusion validation."""
    is_valid: bool
    confidence_adjustment: float
    warnings: List[str]
    dimension_match: float  # 0-1 score
    distance_match: float   # 0-1 score


class SensorFusionValidator:
    """
    Validates consistency between LiDAR and visual detections.
    Checks if detected object dimensions match expected LiDAR point distributions.
    """
    
    def __init__(self, config):
        self.config = config
        self.validation_history = {}
        
    def validate_detection(
        self,
        obj_class: str,
        bbox: np.ndarray,
        lidar_points: np.ndarray,
        lidar_depth: float,
        visual_depth: float
    ) -> ValidationResult:
        """
        Validate if LiDAR and visual information are consistent.
        
        Args:
            obj_class: Object class name
            bbox: Bounding box [x1, y1, x2, y2]
            lidar_points: LiDAR points within bbox (N, 3)
            lidar_depth: Distance from LiDAR
            visual_depth: Distance from visual estimation
            
        Returns:
            ValidationResult with consistency scores
        """
        warnings = []
        dimension_match = 1.0
        distance_match = 1.0
        confidence_adjustment = 1.0
        
        # Check 1: Distance consistency
        if lidar_depth > 0 and visual_depth > 0:
            distance_diff = abs(lidar_depth - visual_depth)
            distance_tolerance = self.config.FUSION.get('distance_tolerance', 2.0)
            
            if distance_diff > distance_tolerance:
                distance_match = max(0, 1.0 - distance_diff / (distance_tolerance * 2))
                warnings.append(f"Distance mismatch: LiDAR={lidar_depth:.1f}m, Visual={visual_depth:.1f}m")
                confidence_adjustment *= 0.7
        
        # Check 2: Point cloud density check
        if len(lidar_points) > 0 and lidar_depth > 0:
            expected_dims = self.config.CLASS_DIMENSIONS.get(obj_class, {})
            
            if expected_dims:
                # Estimate expected number of points based on distance
                # Closer objects should have more points
                distance_factor = max(0.1, 10.0 / lidar_depth)
                expected_area = expected_dims.get('width', 1.5) * expected_dims.get('height', 1.5)
                expected_points = expected_area * distance_factor * 100  # Rough heuristic
                
                point_ratio = len(lidar_points) / max(1, expected_points)
                
                if point_ratio < 0.1:  # Too few points
                    warnings.append(f"Low LiDAR density: {len(lidar_points)} points (expected ~{expected_points:.0f})")
                    confidence_adjustment *= 0.8
                elif point_ratio > 5.0:  # Too many points (might be background)
                    warnings.append(f"High LiDAR density: {len(lidar_points)} points (might include background)")
                    confidence_adjustment *= 0.9
        
        # Check 3: Dimensional consistency from LiDAR extent
        if len(lidar_points) >= 10:
            dimension_match = self._validate_dimensions(obj_class, lidar_points)
            
            if dimension_match < 0.5:
                warnings.append(f"Dimension mismatch: score={dimension_match:.2f}")
                confidence_adjustment *= 0.75
        
        # Overall validation
        is_valid = (dimension_match > 0.3 and distance_match > 0.4 and 
                   len(warnings) < 3)
        
        return ValidationResult(
            is_valid=is_valid,
            confidence_adjustment=confidence_adjustment,
            warnings=warnings,
            dimension_match=dimension_match,
            distance_match=distance_match
        )
    
    def _validate_dimensions(self, obj_class: str, points: np.ndarray) -> float:
        """
        Validate if LiDAR point cloud extent matches expected object dimensions.
        
        Returns:
            Score 0-1, where 1 is perfect match
        """
        if len(points) < 10:
            return 0.5  # Not enough points
        
        expected_dims = self.config.CLASS_DIMENSIONS.get(obj_class)
        if not expected_dims:
            return 0.5  # Unknown class
        
        # Compute point cloud extents
        min_pts = points.min(axis=0)
        max_pts = points.max(axis=0)
        extent = max_pts - min_pts
        
        # Compare with expected dimensions
        # Note: extent[0] = x (lateral), extent[1] = y (depth), extent[2] = z (height)
        width_diff = abs(extent[0] - expected_dims.get('width', 1.5))
        height_diff = abs(extent[2] - expected_dims.get('height', 1.5))
        
        tolerance = self.config.FUSION.get('dimension_tolerance', 0.3)
        expected_width = expected_dims.get('width', 1.5)
        expected_height = expected_dims.get('height', 1.5)
        
        width_score = max(0, 1.0 - width_diff / (expected_width * (1 + tolerance)))
        height_score = max(0, 1.0 - height_diff / (expected_height * (1 + tolerance)))
        
        return (width_score + height_score) / 2.0


class DistanceKalmanFilter:
    """1D Kalman filter for distance estimation and smoothing."""
    
    def __init__(self, process_noise: float = 0.1, measurement_noise: float = 0.5):
        self.x = 0.0  # Distance
        self.v = 0.0  # Velocity (distance change rate)
        self.P = np.array([[1.0, 0], [0, 1.0]])  # Covariance
        self.Q = np.eye(2) * process_noise  # Process noise
        self.R = measurement_noise  # Measurement noise
        self.initialized = False
    
    def predict(self, dt: float = 1/30) -> float:
        """Predict next distance."""
        F = np.array([[1, dt], [0, 1]])
        
        self.x = self.x + self.v * dt
        self.P = F @ self.P @ F.T + self.Q
        
        return self.x
    
    def update(self, measurement: float, measurement_noise: float = None) -> float:
        """Update with new measurement."""
        if not self.initialized:
            self.x = measurement
            self.initialized = True
            return self.x
        
        R = measurement_noise if measurement_noise else self.R
        
        # Innovation
        y = measurement - self.x
        S = self.P[0, 0] + R
        
        # Kalman gain
        K = np.array([self.P[0, 0] / S, self.P[1, 0] / S])
        
        # Update velocity estimate
        self.v = 0.8 * self.v + 0.2 * y * 30  # Assuming 30fps
        
        # Update state
        self.x = self.x + K[0] * y
        self.P = self.P - np.outer(K, np.array([self.P[0, 0], self.P[0, 1]]))
        
        return self.x
    
    def get_state(self) -> Tuple[float, float, float]:
        """Return distance, velocity, and uncertainty."""
        return self.x, self.v, np.sqrt(self.P[0, 0])


class LiDARCameraFusion:
    """
    Enhanced multi-modal fusion with consistency validation.
    Supports KITTI real-world data with quality checks.
    """
    
    def __init__(self, config):
        self.config = config
        self.camera_matrix = config.CAMERA.intrinsic_matrix
        self.extrinsics = config.LIDAR_TO_CAMERA
        self.img_size = (config.CAMERA.width, config.CAMERA.height)
        
        # Cached projections
        self.projected_points = None
        self.projected_depths = None
        self.valid_mask = None
        
        # Per-object Kalman filters
        self.distance_filters: Dict[int, DistanceKalmanFilter] = {}
        
        # Validation
        self.validator = SensorFusionValidator(config) if config.FUSION.get('enable_validation') else None
        self.validation_stats = {
            'total': 0,
            'valid': 0,
            'warnings': []
        }
    
    def project_lidar_to_image(self, point_cloud: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """
        Project LiDAR points to image plane.
        """
        if point_cloud is None or len(point_cloud) == 0:
            return np.array([]), np.array([]), np.array([])
        
        # Handle both Nx3 and Nx4 formats (KITTI has intensity as 4th column)
        if point_cloud.shape[1] == 4:
            point_cloud = point_cloud[:, :3]
        
        n_points = len(point_cloud)
        
        # To homogeneous coordinates
        points_homo = np.hstack([point_cloud, np.ones((n_points, 1))])
        
        # Transform to camera frame
        points_cam = (self.extrinsics @ points_homo.T).T[:, :3]
        
        # Filter points behind camera
        valid_mask = points_cam[:, 2] > 0.1
        
        # Apply range filter
        depths = points_cam[:, 2]
        valid_mask &= (depths >= self.config.LIDAR['min_range'])
        valid_mask &= (depths <= self.config.LIDAR['max_range'])
        
        # Apply height filter
        heights = points_cam[:, 1]
        h_range = self.config.LIDAR['height_filter']
        valid_mask &= (heights >= h_range[0]) & (heights <= h_range[1])
        
        # Project to image
        pixels = np.zeros((n_points, 2))
        valid_points = points_cam[valid_mask]
        
        if len(valid_points) > 0:
            fx, fy = self.camera_matrix[0, 0], self.camera_matrix[1, 1]
            cx, cy = self.camera_matrix[0, 2], self.camera_matrix[1, 2]
            
            u = fx * valid_points[:, 0] / valid_points[:, 2] + cx
            v = fy * valid_points[:, 1] / valid_points[:, 2] + cy
            
            # Check bounds
            in_bounds = (u >= 0) & (u < self.img_size[0]) & \
                       (v >= 0) & (v < self.img_size[1])
            
            valid_indices = np.where(valid_mask)[0]
            valid_mask[valid_indices[~in_bounds]] = False
            
            pixels[valid_mask] = np.column_stack([u[in_bounds], v[in_bounds]])
        
        self.projected_points = pixels
        self.projected_depths = depths
        self.valid_mask = valid_mask
        
        return pixels, depths, valid_mask
    
    def get_lidar_distance(self, bbox: np.ndarray, shrink: float = 0.15) -> DistanceMeasurement:
        """Get distance estimate from LiDAR points within bbox."""
        if self.projected_points is None or len(self.projected_points) == 0:
            return DistanceMeasurement(-1, 0, 'lidar')
        
        x1, y1, x2, y2 = bbox
        w, h = x2 - x1, y2 - y1
        
        # Shrink bbox to focus on object center
        x1_inner = x1 + w * shrink
        x2_inner = x2 - w * shrink
        y1_inner = y1 + h * 0.3  # More aggressive top shrink
        y2_inner = y2 - h * shrink
        
        # Find points in bbox
        pixels = self.projected_points[self.valid_mask]
        depths = self.projected_depths[self.valid_mask]
        
        if len(pixels) == 0:
            return DistanceMeasurement(-1, 0, 'lidar')
        
        in_bbox = (pixels[:, 0] >= x1_inner) & (pixels[:, 0] <= x2_inner) & \
                  (pixels[:, 1] >= y1_inner) & (pixels[:, 1] <= y2_inner)
        
        bbox_depths = depths[in_bbox]
        
        if len(bbox_depths) < 3:
            return DistanceMeasurement(-1, 0, 'lidar', num_points=len(bbox_depths))
        
        # Robust estimation: trimmed mean
        sorted_depths = np.sort(bbox_depths)
        trim = max(1, len(sorted_depths) // 10)
        trimmed = sorted_depths[trim:-trim] if len(sorted_depths) > 2*trim else sorted_depths
        
        median_dist = float(np.median(trimmed))
        std_dist = float(np.std(trimmed))
        confidence = min(1.0, len(bbox_depths) / 30.0) * 0.9  # High conf for LiDAR
        
        return DistanceMeasurement(median_dist, confidence, 'lidar', std_dist, len(bbox_depths))
    
    def fuse_with_validation(
        self,
        tracked_objects: list,
        depth_map: np.ndarray = None
    ) -> list:
        """
        Enhanced fusion with consistency validation.
        """
        for obj in tracked_objects:
            measurements = []
            
            # LiDAR measurement
            lidar_meas = self.get_lidar_distance(obj.bbox)
            if lidar_meas.value > 0:
                measurements.append(lidar_meas)
            
            # Depth map measurement
            if depth_map is not None:
                depth_meas = self._get_depth_map_distance(obj.bbox, depth_map)
                if depth_meas.value > 0:
                    measurements.append(depth_meas)
            
            # Monocular fallback
            mono_meas = self._get_monocular_distance(obj.bbox, obj.class_name)
            if mono_meas.value > 0:
                measurements.append(mono_meas)
            
            # Fuse measurements
            if measurements:
                fused_dist, fused_conf = self.fuse_distances(measurements)
                
                # Validate if enabled
                if self.validator and lidar_meas.value > 0:
                    # Get LiDAR points for validation
                    lidar_points = self._get_lidar_points_in_bbox(obj.bbox)
                    visual_depth = next((m.value for m in measurements if m.source != 'lidar'), -1)
                    
                    validation = self.validator.validate_detection(
                        obj.class_name,
                        obj.bbox,
                        lidar_points,
                        lidar_meas.value,
                        visual_depth
                    )
                    
                    # Adjust confidence based on validation
                    fused_conf *= validation.confidence_adjustment
                    
                    # Track validation stats
                    self.validation_stats['total'] += 1
                    if validation.is_valid:
                        self.validation_stats['valid'] += 1
                    if validation.warnings:
                        self.validation_stats['warnings'].extend(validation.warnings)
                    
                    # Store validation result
                    obj.fusion_validation = validation
                
                # Apply Kalman filtering
                if obj.track_id not in self.distance_filters:
                    self.distance_filters[obj.track_id] = DistanceKalmanFilter()
                
                kf = self.distance_filters[obj.track_id]
                kf.predict()
                
                if fused_dist > 0:
                    smoothed_dist = kf.update(fused_dist, 1.0 - fused_conf)
                else:
                    smoothed_dist = kf.x
                
                obj.distance = smoothed_dist
                obj.depth_confidence = fused_conf
                
                # Compute relative velocity
                if len(obj.history) >= 2:
                    prev_dist = obj.history[-2].get('distance', -1)
                    if prev_dist > 0 and obj.distance > 0:
                        obj.relative_velocity = (prev_dist - obj.distance) * 30
                
                # Compute 3D position
                obj.position_3d = self._backproject_to_3d(obj.center, obj.distance)
        
        return tracked_objects
    
    def _get_lidar_points_in_bbox(self, bbox: np.ndarray) -> np.ndarray:
        """Get 3D LiDAR points that project into bbox."""
        if self.projected_points is None:
            return np.zeros((0, 3))
        
        x1, y1, x2, y2 = bbox
        pixels = self.projected_points[self.valid_mask]
        
        if len(pixels) == 0:
            return np.zeros((0, 3))
        
        in_bbox = (pixels[:, 0] >= x1) & (pixels[:, 0] <= x2) & \
                  (pixels[:, 1] >= y1) & (pixels[:, 1] <= y2)
        
        # Return corresponding 3D points (need to store these)
        # For now, return empty - would need to modify projection to store 3D coords
        return np.zeros((0, 3))
    
    def _get_depth_map_distance(self, bbox: np.ndarray, depth_map: np.ndarray) -> DistanceMeasurement:
        """Extract distance from depth estimation network."""
        if depth_map is None:
            return DistanceMeasurement(-1, 0, 'depth_nn')
        
        x1, y1, x2, y2 = bbox.astype(int)
        roi = depth_map[max(0, y1):min(depth_map.shape[0], y2),
                       max(0, x1):min(depth_map.shape[1], x2)]
        
        if roi.size == 0:
            return DistanceMeasurement(-1, 0, 'depth_nn')
        
        # Use median of center region
        h, w = roi.shape
        center_roi = roi[h//4:3*h//4, w//4:3*w//4]
        
        if center_roi.size > 0:
            dist = float(np.median(center_roi))
            conf = 0.6  # Moderate confidence for depth network
            std = float(np.std(center_roi))
            return DistanceMeasurement(dist, conf, 'depth_nn', std)
        
        return DistanceMeasurement(-1, 0, 'depth_nn')
    
    def _get_monocular_distance(self, bbox: np.ndarray, class_name: str) -> DistanceMeasurement:
        """Estimate distance from bbox size (monocular cue)."""
        dims = self.config.CLASS_DIMENSIONS.get(class_name, {'height': 1.5})
        bbox_h = bbox[3] - bbox[1]
        
        if bbox_h < 10:
            return DistanceMeasurement(-1, 0, 'monocular')
        
        fy = self.camera_matrix[1, 1]
        distance = (fy * dims['height']) / bbox_h
        distance = max(1.0, min(80.0, distance))
        
        confidence = 0.3  # Low confidence for monocular
        return DistanceMeasurement(distance, confidence, 'monocular')
    
    def fuse_distances(self, measurements: List[DistanceMeasurement]) -> Tuple[float, float]:
        """Fuse multiple distance measurements with confidence weighting."""
        if not measurements:
            return -1.0, 0.0
        
        valid = [m for m in measurements if m.value > 0]
        if not valid:
            return -1.0, 0.0
        
        # Confidence-weighted fusion
        total_weight = sum(m.confidence for m in valid)
        if total_weight == 0:
            return float(np.mean([m.value for m in valid])), 0.3
        
        fused = sum(m.value * m.confidence for m in valid) / total_weight
        max_conf = max(m.confidence for m in valid)
        
        return fused, max_conf
    
    def _backproject_to_3d(self, pixel: np.ndarray, depth: float) -> np.ndarray:
        """Backproject pixel to 3D point in camera frame."""
        if depth <= 0:
            return np.zeros(3)
        
        fx, fy = self.camera_matrix[0, 0], self.camera_matrix[1, 1]
        cx, cy = self.camera_matrix[0, 2], self.camera_matrix[1, 2]
        
        x = (pixel[0] - cx) * depth / fx
        y = (pixel[1] - cy) * depth / fy
        z = depth
        
        return np.array([x, y, z])
    
    def get_visualization_data(self) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Get projected points for visualization."""
        if self.projected_points is None:
            return np.array([]), np.array([]), np.array([])
        
        valid_pixels = self.projected_points[self.valid_mask]
        valid_depths = self.projected_depths[self.valid_mask]
        
        if len(valid_depths) == 0:
            return np.array([]), np.array([]), np.array([])
        
        # Color by depth
        normalized = np.clip(valid_depths / 50.0, 0, 1)
        colors = np.zeros((len(valid_depths), 3), dtype=np.uint8)
        colors[:, 0] = (255 * (1 - normalized)).astype(np.uint8)  # Blue for close
        colors[:, 2] = (255 * normalized).astype(np.uint8)       # Red for far
        
        return valid_pixels, valid_depths, colors
    
    def get_validation_stats(self) -> Dict:
        """Get validation statistics."""
        if self.validation_stats['total'] == 0:
        # Return full dict even when no checks happened
            return {
                'validation_rate': 0.0,
                'total_checks': 0,
                'valid_detections': 0,
                'warnings': [],
                'recent_warnings': []
            }
    
        return {
            'validation_rate': self.validation_stats['valid'] / self.validation_stats['total'],
            'total_checks': self.validation_stats['total'],
            'valid_detections': self.validation_stats['valid'],
            'recent_warnings': self.validation_stats['warnings'][-10:]
        }
