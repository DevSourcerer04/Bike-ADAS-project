"""
scene_graph.py - Scene Graph Construction and Reasoning
Builds spatial relationships between tracked objects for safety assessment
"""

import numpy as np
import networkx as nx
from typing import List, Dict, Tuple, Optional, Any
from dataclasses import dataclass
from collections import defaultdict


@dataclass
class SpatialRelation:
    """Spatial relationship between two objects."""
    object_id_a: str
    object_id_b: str
    distance: float
    relative_angle: float  # degrees
    relative_velocity: float  # m/s
    zone: str  # 'front', 'left', 'right', 'rear'
    is_approaching: bool
    ttc: float = float('inf')
    lane_encroachment: float = 0.0   # fraction of ego lane overlapped (0–1)
    is_encroaching: bool = False     # True when encroachment >= 20 %


# ---------------------------------------------------------------------------
# Lane geometry constants (no lane-detection camera required).
# Based on standard road geometry; can be overridden per-sequence.
# ---------------------------------------------------------------------------
LANE_HALF_WIDTH_M   = 1.75   # half of a standard 3.5 m lane
ENCROACHMENT_THRESH = 0.20   # flag when object overlaps ≥ 20 % of lane width

# Known half-widths per class (metres) — used to compute object lateral extent.
# Falls back to 0.4 m for unknown classes.
_CLASS_HALF_WIDTH = {
    'Pedestrian':  0.30,
    'Bicycle':     0.30,
    'Car':         0.815,
    'Motorcycle':  0.40,
    'Bus':         1.42,
    'Truck':       1.25,
}


class SceneGraphManager:
    """
    Builds and maintains a scene graph of object relationships.
    Uses NetworkX for graph operations.
    """
    
    def __init__(self, max_distance: float = 50.0):
        """
        Initialize scene graph manager.
        
        Args:
            max_distance: Maximum distance to consider for edges (meters)
        """
        self.max_distance = max_distance
        self.graph = nx.Graph()
        self.relations = []
        self.scene_stats = {}
        
    def update(self, tracked_objects: List,
               ego_speed_mps: float = 0.0,
               ego_heading_rate_dps: float = 0.0) -> nx.Graph:
        """
        Update scene graph with current tracked objects.

        Args:
            tracked_objects      : List of TrackedObject instances
            ego_speed_mps        : Forward speed of the motorcycle (m/s).
                                   Pass this from RiderState.speed_mps when
                                   IMU data is available so TTC is accurate.
            ego_heading_rate_dps : Yaw rate (deg/s) — used to flag cornering.

        Returns:
            NetworkX DiGraph with an "ego" node at the origin and directed
            edges from "ego" to every tracked object carrying distance, TTC,
            relative velocity, zone, risk_score, and risk_level.
        """
        # Use a directed graph so ego→object edges are distinct from
        # object→ego edges (which we don't need).
        self.graph = nx.DiGraph()
        self.relations.clear()

        # ── Ego node at the origin ──────────────────────────────────────
        # ego velocity is along the forward axis (+Z in camera/lidar frame)
        ego_vel = np.array([0.0, 0.0, ego_speed_mps])
        self.graph.add_node(
            "ego",
            position=np.zeros(3),
            velocity=ego_vel,
            class_name="Ego",
            speed_mps=ego_speed_mps,
        )

        if len(tracked_objects) == 0:
            self._compute_statistics(tracked_objects)
            return self.graph

        # ── Object nodes ────────────────────────────────────────────────
        for obj in tracked_objects:
            pos = obj.position_3d if hasattr(obj, 'position_3d') else np.zeros(3)
            vel = obj.velocity    if hasattr(obj, 'velocity')    else np.zeros(2)

            if pos.shape[0] == 2:
                pos = np.array([pos[0], 0.0, pos[1]])
            elif pos.shape[0] < 3:
                pos = np.zeros(3)

            if vel.shape[0] == 2:
                vel = np.array([vel[0], 0.0, vel[1]])
            elif vel.shape[0] < 3:
                vel = np.zeros(3)

            self.graph.add_node(
                obj.track_id,
                position=pos,
                velocity=vel,
                class_name=obj.class_name if hasattr(obj, 'class_name') else 'Unknown',
                bbox=obj.bbox if hasattr(obj, 'bbox') else None,
            )

        # ── Ego → Object directed edges ─────────────────────────────────
        for obj in tracked_objects:
            obj_data  = self.graph.nodes[obj.track_id]
            pos_obj   = obj_data['position']
            vel_obj   = obj_data['velocity']

            diff      = pos_obj - np.zeros(3)   # vector from ego to object
            distance  = float(np.linalg.norm(diff))

            if distance < 0.1:
                continue

            # Direction angle (horizontal plane)
            angle    = np.arctan2(diff[0], diff[2]) * 180.0 / np.pi
            zone     = self._determine_zone(angle)

            # Closing speed: positive = object approaching ego
            # We project the relative velocity onto the ego→object direction
            rel_vel_vec      = vel_obj - ego_vel          # object vel relative to ego
            unit_dir         = diff / distance
            closing_speed    = float(-np.dot(unit_dir, rel_vel_vec))
            is_approaching   = closing_speed > 0.3        # m/s threshold

            # TTC: only meaningful when the object is actually approaching
            if is_approaching and closing_speed > 0.1:
                ttc = distance / closing_speed
            else:
                ttc = float('inf')

            # ── Travel-direction classification ─────────────────────────
            # Distinguish three situations:
            #   'same_dir'   – object moving with us (overtaking or being overtaken)
            #   'oncoming'   – object approaching head-on from front zone
            #   'crossing'   – object moving transversely (side zones)
            #
            # Key insight: for a same-direction vehicle, its absolute speed is
            # roughly ego_speed ± delta.  For an oncoming vehicle the closing
            # speed ≈ ego_speed + object_speed, which is >> ego_speed.
            # We use the ratio closing_speed / max(ego_speed_mps, 1.0) to
            # classify — a ratio > 1.6 in the front zone means oncoming.
            ego_spd_safe = max(ego_speed_mps, 1.0)
            closing_ratio = closing_speed / ego_spd_safe

            if 'front' in zone or zone == 'rear':
                if closing_ratio > 1.6 and 'front' in zone:
                    travel_dir = 'oncoming'
                elif closing_speed < -0.5:
                    # Negative closing speed → object moving away (we're being overtaken
                    # or same-dir vehicle is faster than us)
                    travel_dir = 'same_dir'
                else:
                    travel_dir = 'same_dir'
            else:
                travel_dir = 'crossing'

            # ── Risk score ───────────────────────────────────────────────
            # Calibration: normal city traffic (10-20 m, TTC 2-5 s) → 'low'.
            # Only objects both close (<10 m) AND low TTC (<3 s) → 'medium'.
            # 'high'/'critical' require <5 m / <2 s.
            #
            # Oncoming vehicles in their own lane get a large distance
            # discount so their TTC (which is artificially low due to combined
            # closing speed) does not dominate the risk score.
            oncoming_discount = 0.3 if travel_dir == 'oncoming' else 1.0

            dist_risk  = max(0.0, 1.0 - distance / 15.0) * oncoming_discount
            ttc_finite = min(ttc, 5.0) if ttc < float('inf') else 5.0
            ttc_risk   = max(0.0, 1.0 - ttc_finite / 4.0) * oncoming_discount
            zone_mult  = 1.3 if 'front' in zone else (0.5 if zone == 'rear' else 0.85)
            risk_score = float(np.clip(
                zone_mult * (0.55 * dist_risk + 0.45 * ttc_risk), 0.0, 1.0
            ))

            # Discrete risk level — tighter bands than before
            if   risk_score > 0.80: risk_level = 'critical'
            elif risk_score > 0.60: risk_level = 'high'
            elif risk_score > 0.35: risk_level = 'medium'
            elif risk_score > 0.15: risk_level = 'low'
            else:                   risk_level = 'safe'

            # ── Lane encroachment ────────────────────────────────────────
            # Only flag when the vehicle is coming from the OPPOSITE direction.
            # Same-direction vehicles sharing the lane are handled by TTC/distance.
            # Crossing traffic (pedestrians, side-street) does not count either.
            if travel_dir == 'oncoming':
                encroachment, is_encroaching = self._lane_encroachment(
                    lateral_m  = float(pos_obj[0]),
                    class_name = obj_data.get('class_name', 'Unknown'),
                )
            else:
                encroachment, is_encroaching = 0.0, False

            # When an oncoming vehicle is actively encroaching into our lane,
            # restore full risk weight (remove the oncoming discount).
            if is_encroaching:
                # Recompute without discount — this IS a real threat
                dist_risk_full = max(0.0, 1.0 - distance / 15.0)
                ttc_risk_full  = max(0.0, 1.0 - ttc_finite / 4.0)
                risk_score = float(np.clip(
                    zone_mult * (0.55 * dist_risk_full + 0.45 * ttc_risk_full), 0.0, 1.0
                ))
                risk_score = float(np.clip(max(risk_score, 0.40), 0.0, 1.0))

            # Discrete risk level
            if   risk_score > 0.80: risk_level = 'critical'
            elif risk_score > 0.60: risk_level = 'high'
            elif risk_score > 0.35: risk_level = 'medium'
            elif risk_score > 0.15: risk_level = 'low'
            else:                   risk_level = 'safe'

            self.graph.add_edge(
                "ego", obj.track_id,
                distance          = distance,
                ttc               = ttc,
                relative_velocity = closing_speed,
                zone              = zone,
                is_approaching    = is_approaching,
                risk_score        = risk_score,
                risk_level        = risk_level,
                temporal          = 'approaching' if is_approaching else 'moving_away',
                lane_encroachment = encroachment,
                is_encroaching    = is_encroaching,
                travel_dir        = travel_dir,
                lateral_m         = float(pos_obj[0]),  # raw lateral offset, metres
            )
            self.relations.append(SpatialRelation(
                object_id_a       = 'ego',
                object_id_b       = str(obj.track_id),
                distance          = distance,
                relative_angle    = angle,
                relative_velocity = closing_speed,
                zone              = zone,
                is_approaching    = is_approaching,
                ttc               = ttc,
                lane_encroachment = encroachment,
                is_encroaching    = is_encroaching,
            ))

        # ── Object–Object edges (kept for scene context) ─────────────────
        for i, obj_a in enumerate(tracked_objects):
            for obj_b in tracked_objects[i + 1:]:
                relation = self._compute_relation(obj_a, obj_b)
                if relation and relation.distance < self.max_distance:
                    self.graph.add_edge(
                        obj_a.track_id, obj_b.track_id,
                        distance      = relation.distance,
                        zone          = relation.zone,
                        is_approaching= relation.is_approaching,
                        ttc           = relation.ttc,
                    )

        self._compute_statistics(tracked_objects)
        return self.graph
    
    def _compute_relation(self, obj_a, obj_b) -> Optional[SpatialRelation]:
        """Compute spatial relation between two objects."""
        # Get positions (ensure 3D)
        pos_a = obj_a.position_3d if hasattr(obj_a, 'position_3d') else np.array([0, 0, 0])
        pos_b = obj_b.position_3d if hasattr(obj_b, 'position_3d') else np.array([0, 0, 0])
        
        # Ensure positions are 3D
        if pos_a.shape[0] == 2:
            pos_a = np.array([pos_a[0], 0, pos_a[1]])
        if pos_b.shape[0] == 2:
            pos_b = np.array([pos_b[0], 0, pos_b[1]])
        
        # Get velocities (ensure 3D)
        vel_a = obj_a.velocity if hasattr(obj_a, 'velocity') else np.array([0, 0, 0])
        vel_b = obj_b.velocity if hasattr(obj_b, 'velocity') else np.array([0, 0, 0])
        
        # Handle 2D velocities (x, z) -> (x, 0, z)
        if vel_a.shape[0] == 2:
            vel_a = np.array([vel_a[0], 0, vel_a[1]])
        elif vel_a.shape[0] < 3:
            vel_a = np.array([0, 0, 0])
        
        if vel_b.shape[0] == 2:
            vel_b = np.array([vel_b[0], 0, vel_b[1]])
        elif vel_b.shape[0] < 3:
            vel_b = np.array([0, 0, 0])
        
        # Distance
        diff = pos_b - pos_a
        distance = np.linalg.norm(diff)
        
        if distance < 0.1:  # Too close, likely same object
            return None
        
        # Relative angle (in x-z plane)
        angle = np.arctan2(diff[0], diff[2]) * 180 / np.pi
        
        # Relative velocity
        rel_vel = vel_b - vel_a
        rel_speed = np.linalg.norm(rel_vel)
        
        # Check if approaching
        velocity_towards = -np.dot(diff / distance, rel_vel)
        is_approaching = velocity_towards > 0.5
        
        # Time to collision (simplified)
        if is_approaching and rel_speed > 0.1:
            ttc = distance / rel_speed
        else:
            ttc = float('inf')
        
        # Determine zone
        zone = self._determine_zone(angle)
        
        return SpatialRelation(
            object_id_a=obj_a.track_id if hasattr(obj_a, 'track_id') else 'unknown',
            object_id_b=obj_b.track_id if hasattr(obj_b, 'track_id') else 'unknown',
            distance=distance,
            relative_angle=angle,
            relative_velocity=rel_speed,
            zone=zone,
            is_approaching=is_approaching,
            ttc=ttc
        )
    
    def _determine_zone(self, angle: float) -> str:
        """Determine spatial zone based on angle."""
        # Normalize angle to [-180, 180]
        while angle > 180:
            angle -= 360
        while angle < -180:
            angle += 360
        
        if -30 <= angle <= 30:
            return 'front'
        elif 30 < angle <= 90:
            return 'front_right'
        elif 90 < angle <= 150:
            return 'right'
        elif angle > 150 or angle < -150:
            return 'rear'
        elif -150 <= angle < -90:
            return 'left'
        elif -90 <= angle < -30:
            return 'front_left'
        else:
            return 'unknown'

    @staticmethod
    def _lane_encroachment(lateral_m: float, class_name: str) -> tuple:
        """
        Detect whether a vehicle that is primarily in an *adjacent* lane
        is crossing into the ego lane by ≥ 20 % of the lane width.

        A vehicle whose centre is already inside the ego lane
        (|lateral_m| < LANE_HALF_WIDTH_M) is treated as normal same-lane
        traffic and is NOT flagged as an encroacher — it will be handled
        by the distance / TTC violation checks instead.

        Only vehicles whose centre is in an adjacent lane
        (|lateral_m| >= LANE_HALF_WIDTH_M) but whose body overlaps the
        ego lane boundary are evaluated here.

        Returns
        -------
        (encroachment_fraction : float,   # 0.0 – 1.0  (fraction of lane width)
         is_encroaching        : bool)    # True when fraction >= ENCROACHMENT_THRESH
        """
        half_obj = _CLASS_HALF_WIDTH.get(class_name, 0.40)

        # Vehicle is already centred inside the ego lane → not "encroachment"
        if abs(lateral_m) < LANE_HALF_WIDTH_M:
            return 0.0, False

        # Left and right edges of the object
        obj_left  = lateral_m - half_obj
        obj_right = lateral_m + half_obj

        # Ego lane spans [-LANE_HALF_WIDTH_M, +LANE_HALF_WIDTH_M]
        lane_left  = -LANE_HALF_WIDTH_M
        lane_right =  LANE_HALF_WIDTH_M

        # How many metres of the object's body are inside the ego lane
        overlap = max(0.0, min(obj_right, lane_right) - max(obj_left, lane_left))

        # Express as a fraction of the full lane width (3.5 m)
        lane_width = 2.0 * LANE_HALF_WIDTH_M
        fraction   = overlap / lane_width

        return float(fraction), bool(fraction >= ENCROACHMENT_THRESH)
    
    def _compute_statistics(self, tracked_objects: List):
        """Compute scene statistics."""
        if len(tracked_objects) == 0:
            self.scene_stats = {
                'num_objects': 0,
                'num_relations': 0,
                'avg_distance': 0.0,
                'closest_distance': float('inf'),
                'objects_by_zone': {},
                'approaching_count': 0
            }
            return
        
        # Count objects by zone (relative to ego at origin)
        zone_counts = defaultdict(int)
        distances = []
        approaching_count = 0
        
        for obj in tracked_objects:
            pos = obj.position_3d if hasattr(obj, 'position_3d') else np.array([0, 0, 10])
            
            # Handle 2D positions
            if pos.shape[0] == 2:
                pos = np.array([pos[0], 0, pos[1]])
            elif pos.shape[0] < 2:
                pos = np.array([0, 0, 10])
            
            # Distance from ego (at origin)
            dist = np.linalg.norm(pos)
            distances.append(dist)
            
            # Angle from ego
            angle = np.arctan2(pos[0], pos[2]) * 180 / np.pi
            zone = self._determine_zone(angle)
            zone_counts[zone] += 1
            
            # Check if approaching ego
            vel = obj.velocity if hasattr(obj, 'velocity') else np.array([0, 0, 0])
            
            # Handle 2D velocities
            if vel.shape[0] == 2:
                vel = np.array([vel[0], 0, vel[1]])
            elif vel.shape[0] < 2:
                vel = np.array([0, 0, 0])
            
            if np.dot(pos, vel) < 0:  # Moving towards origin
                approaching_count += 1
        
        self.scene_stats = {
            'num_objects': len(tracked_objects),
            'num_relations': len(self.relations),
            'avg_distance': np.mean(distances) if distances else 0.0,
            'closest_distance': np.min(distances) if distances else float('inf'),
            'objects_by_zone': dict(zone_counts),
            'approaching_count': approaching_count,
            'density': len(tracked_objects) / (50.0 * 30.0)  # objects per m² (50m x 30m FOV)
        }
    
    def get_summary(self) -> Dict[str, Any]:
        """Get scene summary statistics."""
        return self.scene_stats
    
    def get_closest_objects(self, n: int = 5) -> List[Tuple[str, float]]:
        """
        Get N closest objects to ego.
        
        Returns:
            List of (object_id, distance) tuples
        """
        if self.graph.number_of_nodes() == 0:
            return []
        
        objects_with_dist = []
        for node_id, data in self.graph.nodes(data=True):
            pos = data.get('position', np.array([0, 0, 0]))
            dist = np.linalg.norm(pos)
            objects_with_dist.append((node_id, dist))
        
        # Sort by distance
        objects_with_dist.sort(key=lambda x: x[1])
        
        return objects_with_dist[:n]
    
    def get_approaching_objects(self, ttc_threshold: float = 5.0) -> List[str]:
        """
        Get objects approaching with TTC below threshold.
        
        Args:
            ttc_threshold: Maximum TTC to consider (seconds)
        
        Returns:
            List of object IDs
        """
        approaching = []
        
        for relation in self.relations:
            if relation.is_approaching and relation.ttc < ttc_threshold:
                approaching.append(relation.object_id_b)
        
        return approaching
    
    def get_objects_in_zone(self, zone: str) -> List[str]:
        """Get all object IDs in a specific zone."""
        objects_in_zone = []
        
        for node_id, data in self.graph.nodes(data=True):
            pos = data.get('position', np.array([0, 0, 0]))
            
            # Handle 2D positions
            if pos.shape[0] == 2:
                pos = np.array([pos[0], 0, pos[1]])
            elif pos.shape[0] < 2:
                pos = np.array([0, 0, 10])
            
            angle = np.arctan2(pos[0], pos[2]) * 180 / np.pi
            obj_zone = self._determine_zone(angle)
            
            if obj_zone == zone:
                objects_in_zone.append(node_id)
        
        return objects_in_zone
    
    def visualize_graph(self) -> str:
        """Get text visualization of graph."""
        lines = ["Scene Graph:"]
        lines.append(f"  Nodes: {self.graph.number_of_nodes()}")
        lines.append(f"  Edges: {self.graph.number_of_edges()}")
        
        for zone, count in self.scene_stats.get('objects_by_zone', {}).items():
            lines.append(f"  {zone}: {count} objects")
        
        return "\n".join(lines)


# =============================================================================
# TESTING
# =============================================================================

if __name__ == "__main__":
    """Test scene graph manager."""
    print("Testing Scene Graph Manager...")
    
    # Mock TrackedObject
    class MockTrackedObject:
        def __init__(self, track_id, position, velocity, class_name):
            self.track_id = track_id
            self.position_3d = np.array(position)
            self.velocity = np.array(velocity)
            self.class_name = class_name
            self.bbox = np.array([100, 100, 200, 200])
    
    # Create test objects
    objects = [
        MockTrackedObject(1, [0, 0, 10], [0, 0, -2], 'Car'),
        MockTrackedObject(2, [5, 0, 15], [0, 0, -1], 'Car'),
        MockTrackedObject(3, [-3, 0, 20], [0, 0, 0], 'Pedestrian'),
        MockTrackedObject(4, [0, 0, 30], [0, 0, 1], 'Truck'),
    ]
    
    # Create and update graph
    manager = SceneGraphManager()
    graph = manager.update(objects)
    
    print(f"\n✓ Graph created:")
    print(f"  Nodes: {graph.number_of_nodes()}")
    print(f"  Edges: {graph.number_of_edges()}")
    
    # Get summary
    summary = manager.get_summary()
    print(f"\n✓ Scene summary:")
    for key, value in summary.items():
        print(f"  {key}: {value}")
    
    # Get closest objects
    closest = manager.get_closest_objects(3)
    print(f"\n✓ Closest objects:")
    for obj_id, dist in closest:
        print(f"  Object {obj_id}: {dist:.1f}m")
    
    # Get approaching
    approaching = manager.get_approaching_objects(ttc_threshold=10.0)
    print(f"\n✓ Approaching objects: {approaching}")
    
    print("\n✓ Scene graph test complete!")
