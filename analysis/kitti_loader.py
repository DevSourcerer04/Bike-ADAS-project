"""
kitti_loader.py - Real-World KITTI Dataset Integration
Supports synchronized image and LiDAR (.bin) loading with dynamic calibration
"""

import os
import math
import numpy as np
from typing import Tuple, Optional, Dict
from pathlib import Path
import cv2
import config


class KittiCalibration:
    """Parse and store KITTI calibration parameters."""
    
    def __init__(self, calib_file: str):
        """
        Load KITTI calibration from calib file.
        
        Args:
            calib_file: Path to calibration file (calib.txt or calib_cam_to_cam.txt)
        """
        self.data = {}
        self._parse_calib_file(calib_file)
        
    def _parse_calib_file(self, filepath: str):
        """Parse KITTI calibration file."""
        if not os.path.exists(filepath):
            print(f"[Warning] Calibration file not found: {filepath}")
            self._use_default_calib()
            return
            
        with open(filepath, 'r') as f:
            for line in f.readlines():
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                    
                key, value = line.split(':', 1)
                parts = value.split()
                try:
                    nums = [float(x) for x in parts]
                except ValueError:
                    # Line like 'calib_time: 09-Jan-2012 13:57:47' -> skip
                    continue
                self.data[key.strip()] = np.array(nums)
    
    def _use_default_calib(self):
        """Use default calibration when file not found."""
        print("[Info] Using default KITTI calibration parameters")
        # KITTI camera 2 (left color) typical calibration
        self.data['P2'] = np.array([
            721.5377, 0.0, 609.5593, 44.85728,
            0.0, 721.5377, 172.854, 0.2163791,
            0.0, 0.0, 1.0, 0.002745884
        ])
        # Velo to cam transformation
        self.data['Tr_velo_to_cam'] = np.array([
            7.533745e-03, -9.999714e-01, -6.166020e-04, -4.069766e-03,
            1.480249e-02, 7.280733e-04, -9.998902e-01, -7.631618e-02,
            9.998621e-01, 7.523790e-03, 1.480755e-02, -2.717806e-01
        ])
        
    @property
    def P2(self) -> np.ndarray:
        """Camera 2 projection matrix (3x4).

        Supports both:
        - 'P2'           (some KITTI calib.txt formats)
        - 'P_rect_02'    (calib_cam_to_cam.txt format)
        """
        if 'P2' in self.data:
            return self.data['P2'].reshape(3, 4)
        if 'P_rect_02' in self.data:
            return self.data['P_rect_02'].reshape(3, 4)
        # Fallback: identity (should not normally be used)
        return np.eye(3, 4)
    
    @property
    def intrinsic_matrix(self) -> np.ndarray:
        """Extract 3x3 intrinsic matrix from P2."""
        P2 = self.P2
        return P2[:3, :3]
    
    @property
    def R0_rect(self) -> np.ndarray:
        """Rectification matrix (3x3)."""
        if 'R0_rect' in self.data:
            return self.data['R0_rect'].reshape(3, 3)
        return np.eye(3)
    
    @property
    def Tr_velo_to_cam(self) -> np.ndarray:
        """Velodyne to camera transformation (4x4)."""
        if 'Tr_velo_to_cam' in self.data:
            T = np.eye(4)
            T[:3, :] = self.data['Tr_velo_to_cam'].reshape(3, 4)
            return T
        elif 'Tr_velo_cam' in self.data:  # Alternative naming
            T = np.eye(4)
            T[:3, :] = self.data['Tr_velo_cam'].reshape(3, 4)
            return T
        # Default KITTI transformation
        return config.LIDAR_TO_CAMERA


class KittiDataLoader:
    """
    Load synchronized KITTI dataset with images and LiDAR point clouds.
    Supports both KITTI Raw and KITTI Object dataset formats.
    """
    
    def __init__(self, 
                 data_root: str,
                 sequence: str = None,
                 dataset_type: str = 'raw'):
        """
        Initialize KITTI data loader.
        
        Args:
            data_root: Root directory of KITTI dataset
            sequence: Sequence name (e.g., '0001', '2011_09_26_drive_0001_sync')
            dataset_type: 'raw' or 'object'
        """
        self.data_root = Path(data_root)
        self.sequence = sequence
        self.dataset_type = dataset_type
        
        # Initialize paths
        self.image_dir = None
        self.lidar_dir = None
        self.oxts_dir  = None   # KITTI Raw GPS/IMU data folder
        self.calib_file = None
        self.calib = None
        
        # Frame tracking
        self.frame_list = []
        self.current_idx = 0
        
        self._setup_paths()
        self._load_calibration()
        self._scan_frames()
        
        print(f"[KITTI] Loaded {len(self.frame_list)} frames from {sequence}")
        print(f"[KITTI] Image dir: {self.image_dir}")
        print(f"[KITTI] LiDAR dir: {self.lidar_dir}")
    
    def _setup_paths(self):
        """Setup directory paths based on dataset type."""
        if self.dataset_type == 'raw':
            self._setup_raw_paths()
        elif self.dataset_type == 'object':
            self._setup_object_paths()
        else:
            raise ValueError(f"Unknown dataset type: {self.dataset_type}")
    
    def _setup_raw_paths(self):
        """Setup paths for KITTI Raw dataset."""
        # KITTI Raw structure:
        # data_root/2011_09_26/2011_09_26_drive_0001_sync/
        #   ├── image_02/data/*.png
        #   ├── velodyne_points/data/*.bin
        #   └── calib_cam_to_cam.txt (or in date folder)
        
        if self.sequence:
            # Extract date from sequence name
            date = self.sequence.split('_drive_')[0] if '_drive_' in self.sequence else None
            
            if date:
                seq_path = self.data_root / date / self.sequence
            else:
                seq_path = self.data_root / self.sequence
        else:
            # Auto-detect first available sequence
            seq_path = self._find_first_sequence()
        
        self.image_dir = seq_path / 'image_02' / 'data'
        self.lidar_dir = seq_path / 'velodyne_points' / 'data'
        self.oxts_dir  = seq_path / 'oxts' / 'data'
        
        # Try multiple calibration locations
        calib_options = [
            seq_path / 'calib_cam_to_cam.txt',
            seq_path / 'calib.txt',
            seq_path.parent / 'calib_cam_to_cam.txt',
        ]
        for calib_path in calib_options:
            if calib_path.exists():
                self.calib_file = calib_path
                break
    
    def _setup_object_paths(self):
        """Setup paths for KITTI Object Detection dataset."""
        # KITTI Object structure:
        # data_root/training/ or testing/
        #   ├── image_2/*.png
        #   ├── velodyne/*.bin
        #   └── calib/*.txt
        
        # Try training first, then testing
        for split in ['training', 'testing']:
            split_path = self.data_root / split
            if split_path.exists():
                self.image_dir = split_path / 'image_2'
                self.lidar_dir = split_path / 'velodyne'
                self.calib_file = split_path / 'calib' / '000000.txt'  # Use first calib
                break
    
    def _find_first_sequence(self) -> Path:
        """Find first available sequence in dataset."""
        for date_dir in sorted(self.data_root.iterdir()):
            if date_dir.is_dir() and date_dir.name.startswith('2011_'):
                for seq_dir in sorted(date_dir.iterdir()):
                    if seq_dir.is_dir() and '_sync' in seq_dir.name:
                        return seq_dir
        raise FileNotFoundError("No KITTI sequences found")
    
    def _load_calibration(self):
        """Load calibration parameters."""
        if self.calib_file and self.calib_file.exists():
            self.calib = KittiCalibration(str(self.calib_file))
            
            # Update config with loaded calibration
            K = self.calib.intrinsic_matrix
            config.CAMERA.fx = K[0, 0]
            config.CAMERA.fy = K[1, 1]
            config.CAMERA.cx = K[0, 2]
            config.CAMERA.cy = K[1, 2]
            config.LIDAR_TO_CAMERA = self.calib.Tr_velo_to_cam
            
            print(f"[KITTI] Loaded calibration from {self.calib_file.name}")
            print(f"[KITTI] Camera intrinsics: fx={K[0,0]:.1f}, fy={K[1,1]:.1f}, "
                  f"cx={K[0,2]:.1f}, cy={K[1,2]:.1f}")
        else:
            print("[KITTI] Using default calibration")
            self.calib = KittiCalibration("")  # Will use defaults
    
    def _scan_frames(self):
        """Scan available frames."""
        if not self.image_dir or not self.image_dir.exists():
            print(f"[Warning] Image directory not found: {self.image_dir}")
            return
        
        # Get image files
        image_files = sorted(self.image_dir.glob('*.png'))
        
        # Match with LiDAR files
        for img_file in image_files:
            # Extract frame ID
            frame_id = img_file.stem

            # Check for corresponding LiDAR file
            lidar_file = self.lidar_dir / f"{frame_id}.bin"

            # Check for corresponding OXTS (IMU/GPS) file
            oxts_file = None
            if self.oxts_dir and self.oxts_dir.exists():
                candidate = self.oxts_dir / f"{frame_id}.txt"
                if candidate.exists():
                    oxts_file = candidate

            if lidar_file.exists():
                self.frame_list.append({
                    'id':    frame_id,
                    'image': img_file,
                    'lidar': lidar_file,
                    'oxts':  oxts_file,   # None when oxts folder absent
                })
    
    def __len__(self) -> int:
        """Return number of available frames."""
        return len(self.frame_list)
    
    def __getitem__(self, idx: int) -> Tuple[np.ndarray, np.ndarray]:
        """
        Get frame by index.
        
        Returns:
            image: RGB image (H, W, 3)
            lidar_points: Point cloud (N, 4) with [x, y, z, intensity]
        """
        if idx < 0 or idx >= len(self.frame_list):
            raise IndexError(f"Frame index {idx} out of range [0, {len(self.frame_list)})")
        
        frame_info = self.frame_list[idx]
        
        # Load image
        image = cv2.imread(str(frame_info['image']))
        if image is None:
            raise IOError(f"Failed to load image: {frame_info['image']}")
        image = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        
        # Update config with actual image size
        h, w = image.shape[:2]
        config.CAMERA.height = h
        config.CAMERA.width = w
        
        # Load LiDAR
        lidar_points = self.load_lidar_bin(str(frame_info['lidar']))

        return image, lidar_points

    def get_oxts(self, idx: int):
        """
        Return the IMUFrame and GPSFrame for a given index, or (None, None)
        if no OXTS data exists for this sequence.

        Import is deferred so this file stays usable without imu_rider_safety.
        """
        if idx < 0 or idx >= len(self.frame_list):
            return None, None

        oxts_path = self.frame_list[idx].get('oxts')
        if oxts_path is None:
            return None, None

        return self.load_oxts_frame(str(oxts_path), idx)

    def load_oxts_frame(self, txt_file: str, idx: int = 0):
        """
        Parse one KITTI OXTS text file into an IMUFrame + GPSFrame.

        KITTI OXTS column layout (space-separated, all floats except last 5):
          0  lat       latitude (deg)
          1  lon       longitude (deg)
          2  alt       altitude (m)
          3  roll      roll angle  (rad)   0=level, +left side up
          4  pitch     pitch angle (rad)   0=level, +front down
          5  yaw       heading     (rad)   0=east,  +CCW
          6  vn        velocity north (m/s)
          7  ve        velocity east  (m/s)
          8  vf        forward velocity (m/s)
          9  vl        leftward velocity (m/s)
         10  vu        upward velocity (m/s)
         11  ax        acceleration x, body frame (m/s²)
         12  ay        acceleration y, body frame (m/s²)
         13  az        acceleration z, body frame (m/s²)
         14  af        forward acceleration (m/s²)
         15  al        leftward acceleration (m/s²)
         16  au        upward acceleration (m/s²)
         17  wx        angular rate x, body frame (rad/s)
         18  wy        angular rate y, body frame (rad/s)
         19  wz        angular rate z, body frame (rad/s)
         20  wf        angular rate forward axis (rad/s)
         21  wl        angular rate left axis (rad/s)
         22  wu        angular rate up axis (rad/s)
         ...  (accuracy / satellite fields follow)

        We use body-frame values (ax/ay/az, wx/wy/wz) to match the IMUFrame
        convention used by RiderStateEstimator.
        """
        try:
            from imu_rider_safety import IMUFrame, GPSFrame
        except ImportError:
            return None, None

        if not os.path.exists(txt_file):
            return None, None

        try:
            with open(txt_file) as f:
                vals = [float(v) for v in f.read().split()]
        except (ValueError, IOError):
            return None, None

        if len(vals) < 20:
            return None, None

        # Derive timestamp from the timestamps.txt file if available, else use index
        ts = self._get_frame_timestamp(idx)

        imu = IMUFrame(
            timestamp = ts,
            accel_x   = vals[11],   # ax  body-frame forward  (m/s²)
            accel_y   = vals[12],   # ay  body-frame left      (m/s²)
            accel_z   = vals[13],   # az  body-frame up        (m/s²)
            gyro_x    = vals[17],   # wx  roll  rate (rad/s)
            gyro_y    = vals[18],   # wy  pitch rate (rad/s)
            gyro_z    = vals[19],   # wz  yaw   rate (rad/s)
        )
        imu.real = True             # mark as real sensor data

        # Ground speed from OXTS forward velocity
        speed_mps = abs(vals[8])    # vf — always positive for forward motion

        # Heading: KITTI yaw is 0=east, CCW positive.
        # Convert to compass bearing: 0=North, CW positive.
        heading_deg = (90.0 - math.degrees(vals[5])) % 360.0

        gps = GPSFrame(
            timestamp   = ts,
            latitude    = vals[0],
            longitude   = vals[1],
            altitude    = vals[2],
            speed_mps   = speed_mps,
            heading_deg = heading_deg,
            hdop        = 1.0,      # KITTI RTK GPS is high quality
        )

        return imu, gps

    def _get_frame_timestamp(self, idx: int) -> float:
        """
        Read the per-frame timestamp from oxts/timestamps.txt (seconds).
        Falls back to frame_index / 10.0 (KITTI runs at ~10 Hz) if unavailable.
        """
        if self.oxts_dir is None:
            return idx / 10.0

        ts_file = self.oxts_dir.parent / 'timestamps.txt'
        if not ts_file.exists():
            return idx / 10.0

        try:
            with open(ts_file) as f:
                lines = f.readlines()
            if idx < len(lines):
                # Format: "2011-09-26 13:02:50.590207168"
                from datetime import datetime
                line = lines[idx].strip()
                dt = datetime.strptime(line, '%Y-%m-%d %H:%M:%S.%f')
                return dt.timestamp()
        except Exception:
            pass

        return idx / 10.0
    
    def load_lidar_bin(self, bin_file: str) -> np.ndarray:
        """
        Load KITTI LiDAR binary file.
        
        Args:
            bin_file: Path to .bin file
            
        Returns:
            points: Nx4 array [x, y, z, intensity] in Velodyne frame
        """
        if not os.path.exists(bin_file):
            print(f"[Warning] LiDAR file not found: {bin_file}")
            return np.zeros((0, 4), dtype=np.float32)
        
        # KITTI stores as float32: [x, y, z, intensity]
        points = np.fromfile(bin_file, dtype=np.float32).reshape(-1, 4)
        
        # Filter out points too close or too far
        distances = np.linalg.norm(points[:, :3], axis=1)
        valid_mask = (distances >= config.LIDAR['min_range']) & \
                     (distances <= config.LIDAR['max_range'])
        
        return points[valid_mask]
    
    def get_next_frame(self) -> Tuple[Optional[np.ndarray], Optional[np.ndarray]]:
        """
        Get next frame in sequence.
        
        Returns:
            image, lidar_points or (None, None) if exhausted
        """
        if self.current_idx >= len(self.frame_list):
            return None, None
        
        image, lidar = self[self.current_idx]
        self.current_idx += 1
        return image, lidar
    
    def reset(self):
        """Reset to beginning of sequence."""
        self.current_idx = 0
    
    def get_calibration(self) -> KittiCalibration:
        """Get calibration object."""
        return self.calib


def auto_detect_kitti_dataset(search_paths: list = None) -> Optional[str]:
    """
    Auto-detect KITTI dataset in common locations.
    
    Args:
        search_paths: Optional list of paths to search
        
    Returns:
        Path to KITTI dataset or None
    """
    if search_paths is None:
        search_paths = [
            './data/kitti',
            './kitti',
            '../kitti',
            '~/datasets/kitti',
            '/data/kitti',
            '/mnt/data/kitti',
        ]
    
    for path in search_paths:
        expanded = os.path.expanduser(path)
        if os.path.exists(expanded):
            # Check for KITTI structure
            path_obj = Path(expanded)
            
            # Check for Raw dataset
            for item in path_obj.iterdir():
                if item.is_dir() and item.name.startswith('2011_'):
                    print(f"[KITTI] Found Raw dataset at: {expanded}")
                    return expanded
            
            # Check for Object dataset
            if (path_obj / 'training').exists() or (path_obj / 'testing').exists():
                print(f"[KITTI] Found Object dataset at: {expanded}")
                return expanded
    
    return None


# =============================================================================
# TESTING
# =============================================================================

if __name__ == "__main__":
    """Test KITTI data loader."""
    print("=" * 60)
    print("KITTI Data Loader Test")
    print("=" * 60)
    
    # Try to auto-detect
    kitti_path = auto_detect_kitti_dataset()
    
    if kitti_path is None:
        print("\n[Error] KITTI dataset not found!")
        print("Please download KITTI dataset and place it in one of:")
        print("  - ./data/kitti")
        print("  - ./kitti")
        print("  - ~/datasets/kitti")
        exit(1)
    
    # Load dataset
    try:
        loader = KittiDataLoader(
            data_root=kitti_path,
            dataset_type='raw'  # or 'object'
        )
        
        print(f"\n✓ Successfully loaded {len(loader)} frames")
        
        # Test loading first frame
        print("\nLoading first frame...")
        image, lidar = loader[0]
        
        print(f"  Image shape: {image.shape}")
        print(f"  LiDAR points: {len(lidar)}")
        print(f"  LiDAR range: [{lidar[:, :3].min():.1f}, {lidar[:, :3].max():.1f}]")
        
        # Test iteration
        print("\nTesting iteration...")
        for i in range(min(3, len(loader))):
            img, pts = loader.get_next_frame()
            print(f"  Frame {i}: {img.shape}, {len(pts)} points")
        
        print("\n✓ All tests passed!")
        
    except Exception as e:
        print(f"\n✗ Error: {e}")
        import traceback
        traceback.print_exc()
