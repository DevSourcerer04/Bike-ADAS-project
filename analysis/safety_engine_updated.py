"""
safety_engine_updated.py  –  Calibrated Safety Score Engine
============================================================

Design philosophy
-----------------
Previous versions fired too many violations on normal city driving because:
  1. TTC warning threshold (3 s) triggers at normal following distances.
  2. base_mult x sit_mult stacked to 3x+ on routine front-zone detections.
  3. Any car within 25 m counted as a "threat" via risk_score > 0.2.
  4. Tailgating fired whenever ego was closing on anything ahead.

This version uses a tiered gate structure:

  Gate 1: Distance gate — only objects within a zone-dependent horizon
          are evaluated. Objects beyond that are ignored.
  Gate 2: Situation check — within the horizon, violations only fire
          when BOTH distance AND TTC/closing-speed are simultaneously bad.
          A car 10 m ahead moving with you at the same speed is not flagged.
  Gate 3: Severity scaling — penalties scale linearly within each tier,
          not via stacking multipliers.

Multipliers (class weight, direction weight) are kept but capped at 2x
combined so a pedestrian ahead does not produce 4x+ penalties.
"""

import numpy as np
import networkx as nx
from dataclasses import dataclass, field
from typing import List, Dict, Any, Tuple, Optional
from collections import deque
from enum import Enum


class ViolationType(Enum):
    IMMINENT_COLLISION  = "imminent_collision"
    CRITICAL_PROXIMITY  = "critical_proximity"
    TAILGATING          = "tailgating"
    HIGH_CLOSING_SPEED  = "high_closing_speed"
    LOW_TTC             = "low_ttc"
    PEDESTRIAN_RISK     = "pedestrian_risk"
    CUT_IN              = "cut_in"
    LANE_DEPARTURE      = "lane_departure"
    MULTIPLE_THREATS    = "multiple_threats"
    ERRATIC_BEHAVIOR    = "erratic_behavior"
    LANE_ENCROACHMENT   = "lane_encroachment"   # vehicle crossing into ego lane
    TRAFFIC_DENSITY     = "traffic_density"      # many vehicles in close proximity


@dataclass
class Violation:
    violation_type: ViolationType
    severity:       float
    penalty:        float
    object_id:      str
    object_class:   str
    description:    str
    distance:       float = -1.0
    ttc:            float = -1.0
    risk_score:     float = 0.0


@dataclass
class SafetyReport:
    timestamp:        int
    current_score:    float
    score_delta:      float
    violations:       List[Violation]
    threat_count:     int
    critical_threats: int
    closest_distance: float
    min_ttc:          float
    risk_level:       str
    recommendations:  List[str]
    scene_summary:    Dict[str, Any]


# ---------------------------------------------------------------------------
# Calibrated thresholds
# ---------------------------------------------------------------------------
_TTC_CRITICAL   = 1.5    # seconds — genuine emergency
_TTC_WARNING    = 2.5    # seconds — concern only when also close (was 3.0)
_DIST_CRITICAL  = 2.0    # metres  — always a violation
_DIST_TAILGATE  = 4.0    # metres  — only flagged when closing AND TTC low
_DIST_PED       = 6.0    # metres  — pedestrian concern (was 8 m)
_CLOSING_EXCESS = 8.0    # m/s above ego speed to flag "high closing speed"
_MAX_WEIGHT     = 2.0    # cap on class_w x dir_w
_RECOVERY_RATE  = 1.5    # points per clean frame
_ALPHA_FALL     = 0.60   # EMA alpha when score is dropping
_ALPHA_RISE     = 0.90   # EMA alpha when score is recovering

# Traffic density thresholds
# The proximity bubble scales with speed (2-second rule) with a minimum floor.
# Objects beyond the bubble are far enough away to not matter for density.
_DENSITY_MIN_BUBBLE_M  = 15.0   # metres — minimum proximity radius
_DENSITY_SECS_RULE     = 2.0    # bubble = ego_speed * this, at minimum 15 m
_DENSITY_THRESHOLD     = 3      # objects inside bubble before penalty starts
_DENSITY_MAX_EXTRA     = 3      # cap extra count to prevent runaway penalty
_DENSITY_PENALTY_BASE  = 1.5    # points per extra object above threshold
_DENSITY_MAX_PENALTY   = 8.0    # hard cap: dense traffic alone cannot drop score >8 pts/frame


class ReactiveSafetyEvaluator:
    """Calibrated safety evaluator. Works correctly on KITTI city/road driving."""

    def __init__(self, config):
        self.config  = config
        self.current_score = float(config.SAFETY['initial_score'])
        self.target_score  = float(config.SAFETY['initial_score'])

        self.score_history     = deque(maxlen=300)
        self.violation_history = deque(maxlen=100)
        self.threat_history    = deque(maxlen=30)

        self.frames_processed  = 0
        self.total_violations  = 0
        self.violation_counts  = {v: 0 for v in ViolationType}
        self.min_score_reached = 100.0
        self.max_risk_seen     = 0.0

        self.penalties           = config.PENALTIES
        self.penalty_multipliers = config.PENALTY_MULTIPLIERS

    def evaluate(
        self,
        graph:         nx.DiGraph,
        scene_summary: Dict = None,
        ego_speed_mps: float = 0.0,
    ) -> SafetyReport:
        """
        Evaluate the scene graph from SceneGraphManager.update().

        Parameters
        ----------
        graph         : DiGraph with 'ego' node and directed ego->object edges.
        scene_summary : Optional dict from SceneGraphManager.get_summary().
        ego_speed_mps : Motorcycle forward speed in m/s from IMU/GPS.
        """
        self.frames_processed += 1
        violations = []

        ego_edges = [
            (v, d)
            for u, v, d in graph.edges(data=True)
            if u == "ego"
        ]

        threat_count     = 0
        critical_count   = 0
        closest_distance = float('inf')
        min_ttc          = float('inf')

        for target, edge_data in ego_edges:
            target_data = graph.nodes.get(target, {})
            distance    = edge_data.get('distance',         -1.0)
            ttc         = edge_data.get('ttc',   float('inf'))
            risk_score  = edge_data.get('risk_score',        0.0)
            risk_level  = edge_data.get('risk_level',     'safe')

            if distance > 0:
                closest_distance = min(closest_distance, distance)
            if 0 < ttc < float('inf'):
                min_ttc = min(min_ttc, ttc)

            # Only count genuine threats
            if risk_level in ('critical', 'high'):
                threat_count   += 1
                critical_count += 1
            elif risk_level == 'medium' and risk_score > 0.45:
                threat_count   += 1

            evs = self._check_violations(
                target, target_data, edge_data, ego_speed_mps
            )
            violations.extend(evs)

        # Multiple simultaneous critical threats (3+)
        if critical_count >= 3:
            violations.append(Violation(
                violation_type = ViolationType.MULTIPLE_THREATS,
                severity       = min(0.8, critical_count * 0.15),
                penalty        = self.penalties['multiple_threats'] * (critical_count - 2),
                object_id      = "multiple",
                object_class   = "N/A",
                description    = f"{critical_count} simultaneous critical threats",
                risk_score     = critical_count * 0.15,
            ))

        # ── Traffic density penalty ──────────────────────────────────────
        # Count how many objects are within the speed-dependent proximity
        # bubble.  Objects far away do not count — only nearby crowd matters.
        # Penalty scales with how many extra objects are above the threshold,
        # capped so dense-but-distant traffic cannot collapse the score alone.
        #
        # Bubble radius: max(15 m, ego_speed * 2 s).
        # At 30 km/h (8.3 m/s): bubble = max(15, 16.6) = 16.6 m
        # At 60 km/h (16.7 m/s): bubble = max(15, 33.3) = 33.3 m
        # At  0 km/h (stopped):  bubble = 15 m (parked cars still count)
        bubble_m = max(_DENSITY_MIN_BUBBLE_M, ego_speed_mps * _DENSITY_SECS_RULE)
        objects_in_bubble = sum(
            1 for _, ed in ego_edges
            if 0 < ed.get('distance', -1.0) <= bubble_m
        )
        if objects_in_bubble > _DENSITY_THRESHOLD:
            extra    = min(objects_in_bubble - _DENSITY_THRESHOLD, _DENSITY_MAX_EXTRA)
            # Severity: how overloaded is the bubble?
            sev      = float(np.clip(extra / float(_DENSITY_MAX_EXTRA), 0.0, 1.0))
            # Penalty scales with ego speed: fast riding in dense traffic is riskier.
            # speed_factor is 0.5 at 0 km/h and 2.0 at 100+ km/h.
            speed_factor = float(np.clip(ego_speed_mps / 14.0, 0.5, 2.0))
            penalty  = float(np.clip(
                _DENSITY_PENALTY_BASE * extra * speed_factor,
                0.0, _DENSITY_MAX_PENALTY
            ))
            violations.append(Violation(
                violation_type = ViolationType.TRAFFIC_DENSITY,
                severity       = sev,
                penalty        = penalty,
                object_id      = "scene",
                object_class   = "N/A",
                description    = (f"{objects_in_bubble} vehicles within "
                                  f"{bubble_m:.0f} m "
                                  f"(speed={ego_speed_mps*3.6:.0f} km/h)"),
                risk_score     = sev,
            ))

        total_penalty = sum(v.penalty for v in violations)

        # Determine whether any genuine safety violations fired (not just density).
        genuine_violations = [v for v in violations
                               if v.violation_type != ViolationType.TRAFFIC_DENSITY]
        density_violations = [v for v in violations
                               if v.violation_type == ViolationType.TRAFFIC_DENSITY]
        density_only = (len(genuine_violations) == 0 and len(density_violations) > 0)

        if density_only:
            # Traffic density alone should not cause a runaway score collapse.
            # Instead we use a floor model: density defines a score floor below
            # which the score will not be pushed by density alone.
            # The floor = 100 - (density_penalty / density_weight).
            # density_weight = 0.20 means a max-penalty (8 pt) density gives a
            # floor of 100 - 40 = 60.  Normal city density (2-3 pt) gives ~85.
            density_pen = sum(v.penalty for v in density_violations)
            _density_weight = 0.20
            density_floor   = max(60.0, 100.0 - density_pen / _density_weight)

            if self.current_score > density_floor:
                # Pull score down toward the floor, not past it
                self.target_score = max(density_floor,
                                        self.current_score - density_pen)
            else:
                # Already at or below floor: no further density pull; allow recovery
                self.target_score = min(density_floor,
                                        self.current_score + _RECOVERY_RATE)
        else:
            self.target_score = self.current_score - total_penalty
            if not violations and threat_count == 0:
                # Fully clean scene: recover toward 100
                self.target_score = min(100.0, self.target_score + _RECOVERY_RATE)

        alpha = _ALPHA_FALL if self.target_score < self.current_score else _ALPHA_RISE
        old_score          = self.current_score
        self.current_score = alpha * self.current_score + (1 - alpha) * self.target_score
        self.current_score = float(np.clip(self.current_score, 0.0, 100.0))
        score_delta        = self.current_score - old_score

        self.score_history.append(self.current_score)
        self.violation_history.extend(violations)
        self.threat_history.append(threat_count)
        self.total_violations  += len(violations)
        self.min_score_reached  = min(self.min_score_reached, self.current_score)
        if violations:
            self.max_risk_seen = max(
                self.max_risk_seen, max(v.risk_score for v in violations)
            )
        for v in violations:
            self.violation_counts[v.violation_type] += 1

        risk_level = self._get_risk_level(self.current_score)
        recs = self._generate_recommendations(
            violations, closest_distance, min_ttc, threat_count
        )

        return SafetyReport(
            timestamp        = self.frames_processed,
            current_score    = self.current_score,
            score_delta      = score_delta,
            violations       = violations,
            threat_count     = threat_count,
            critical_threats = critical_count,
            closest_distance = closest_distance if closest_distance != float('inf') else -1,
            min_ttc          = min_ttc          if min_ttc          != float('inf') else -1,
            risk_level       = risk_level,
            recommendations  = recs,
            scene_summary    = scene_summary or {},
        )

    def _check_violations(
        self,
        target_id:     str,
        target_data:   Dict,
        edge_data:     Dict,
        ego_speed_mps: float,
    ) -> List[Violation]:
        """
        Violation checks for one ego->object edge.

        Every check has a primary gate AND a secondary gate.
        Both must be true for the violation to fire.
        """
        violations    = []
        distance      = edge_data.get('distance',          -1.0)
        ttc           = edge_data.get('ttc',    float('inf'))
        risk_score    = edge_data.get('risk_score',          0.0)
        temporal      = edge_data.get('temporal',             '')
        closing_speed = edge_data.get('relative_velocity',   0.0)
        class_name    = target_data.get('class_name',  'Unknown')
        zone          = edge_data.get('zone',            'front')
        travel_dir    = edge_data.get('travel_dir',   'same_dir')

        # Combined weight, capped to avoid penalty pile-up
        class_w = self.config.RISK_FIELD.class_weights.get(class_name, 1.0)
        if 'front' in zone:
            dir_w = self.config.RISK_FIELD.front_weight
        elif zone == 'rear':
            dir_w = self.config.RISK_FIELD.rear_weight
        else:
            dir_w = self.config.RISK_FIELD.side_weight
        weight = min(_MAX_WEIGHT, class_w * dir_w)

        # Speed-relative safe following distance (2-second rule, 4-25 m)
        speed_safe_dist = float(np.clip(ego_speed_mps * 2.0, 4.0, 25.0))

        # ── Oncoming / overtaking exemptions ────────────────────────────
        # Oncoming vehicles in their own lane are NOT a violation — their
        # high closing speed is normal road physics.
        #
        # Same-direction vehicles that are laterally outside the ego lane
        # (overtaking or being overtaken) should not trigger TTC/speed
        # alerts because they are not on a collision course with us.
        # We use the raw lateral offset stored in the edge to determine
        # whether a vehicle is truly in an adjacent lane.
        is_encroaching    = edge_data.get('is_encroaching', False)
        lane_encroachment = edge_data.get('lane_encroachment', 0.0)
        lateral_m         = abs(edge_data.get('lateral_m', 0.0))

        # Vehicle is laterally outside the ego lane when its centre is
        # beyond the lane half-width AND it is not encroaching into ours.
        # Import the constant inline to avoid a module-level dependency.
        try:
            from scene_graph import LANE_HALF_WIDTH_M as _LHW
        except ImportError:
            _LHW = 1.75
        in_adjacent_lane = (lateral_m >= _LHW and not is_encroaching)

        oncoming_in_own_lane = (travel_dir == 'oncoming' and in_adjacent_lane)

        # Overtaking: same direction, adjacent lane.
        # Exception: if the vehicle is directly ahead in the same lane
        # (lateral_m < _LHW) it is ordinary same-lane traffic, not overtaking.
        overtaking = (travel_dir == 'same_dir' and in_adjacent_lane)

        # Skip proximity/TTC/speed checks for safe oncoming + clean overtaking.
        # Lane encroachment check still runs for both.
        if oncoming_in_own_lane or overtaking:
            if is_encroaching and 'front' in zone:
                sev = float(np.clip((lane_encroachment - 0.20) / 0.80, 0.0, 1.0))
                violations.append(Violation(
                    violation_type = ViolationType.LANE_ENCROACHMENT,
                    severity       = max(0.3, sev),
                    penalty        = self.penalties.get('lane_departure', 4.0)
                                     * max(0.3, sev) * weight,
                    object_id=target_id, object_class=class_name,
                    description    = (f"{'Oncoming' if travel_dir == 'oncoming' else 'Overtaking'} "
                                      f"{class_name} encroaching "
                                      f"{lane_encroachment*100:.0f}% into lane"),
                    distance=distance, risk_score=risk_score,
                ))
            return violations

        # 1. Critical proximity: always a violation, no secondary gate needed
        if 0 < distance < _DIST_CRITICAL:
            sev = min(1.0, (_DIST_CRITICAL - distance) / _DIST_CRITICAL)
            violations.append(Violation(
                violation_type = ViolationType.CRITICAL_PROXIMITY,
                severity       = sev,
                penalty        = self.penalties['imminent_collision'] * sev * weight,
                object_id=target_id, object_class=class_name,
                description    = f"Critical proximity {distance:.1f} m",
                distance=distance, risk_score=risk_score,
            ))

        # 2. Critical TTC: any direction, no secondary gate
        if 0 < ttc < _TTC_CRITICAL:
            sev = min(1.0, float(np.exp(-ttc / 0.5)))
            violations.append(Violation(
                violation_type = ViolationType.LOW_TTC,
                severity       = sev,
                penalty        = self.penalties['imminent_collision'] * sev * 1.5 * weight,
                object_id=target_id, object_class=class_name,
                description    = f"Critical TTC {ttc:.1f} s ({class_name})",
                ttc=ttc, distance=distance, risk_score=risk_score,
            ))

        # 3. Warning TTC: front zone only AND must also be within safe dist.
        # This stops normal city traffic from constantly triggering this.
        elif ('front' in zone
              and _TTC_CRITICAL <= ttc < _TTC_WARNING
              and 0 < distance < speed_safe_dist):
            sev = min(0.6, (_TTC_WARNING - ttc) / _TTC_WARNING)
            violations.append(Violation(
                violation_type = ViolationType.LOW_TTC,
                severity       = sev,
                penalty        = self.penalties['imminent_collision'] * sev * 0.35 * weight,
                object_id=target_id, object_class=class_name,
                description    = f"Low TTC {ttc:.1f} s",
                ttc=ttc, distance=distance, risk_score=risk_score,
            ))

        # 4. Tailgating: ALL three gates must be true simultaneously:
        #    front zone, very close, approaching, AND TTC is low.
        if ('front' in zone
                and 0 < distance < _DIST_TAILGATE
                and temporal == 'approaching'
                and 0 < ttc < _TTC_WARNING):
            sev = min(0.8, (_DIST_TAILGATE - distance) / _DIST_TAILGATE)
            violations.append(Violation(
                violation_type = ViolationType.TAILGATING,
                severity       = sev,
                penalty        = self.penalties['tailgating'] * sev * weight,
                object_id=target_id, object_class=class_name,
                description    = f"Tailgating {distance:.1f} m",
                distance=distance, risk_score=risk_score,
            ))

        # 5. High closing speed: other object must be closing FASTER than
        #    ego speed + buffer (not just ego catching up to slow traffic)
        if closing_speed > ego_speed_mps + _CLOSING_EXCESS:
            excess = closing_speed - ego_speed_mps
            sev = min(1.0, excess / 20.0)
            violations.append(Violation(
                violation_type = ViolationType.HIGH_CLOSING_SPEED,
                severity       = sev,
                penalty        = self.penalties['high_closing_speed'] * sev * weight,
                object_id=target_id, object_class=class_name,
                description    = f"Object closing at {closing_speed:.1f} m/s",
                distance=distance, risk_score=risk_score,
            ))

        # 6. Pedestrian proximity: tighter zone than before
        if class_name == 'Pedestrian' and 0 < distance < _DIST_PED:
            sev = min(1.0, (_DIST_PED - distance) / _DIST_PED)
            violations.append(Violation(
                violation_type = ViolationType.PEDESTRIAN_RISK,
                severity       = sev,
                penalty        = self.penalties['pedestrian_proximity'] * sev * weight,
                object_id=target_id, object_class=class_name,
                description    = f"Pedestrian {distance:.1f} m",
                distance=distance, risk_score=risk_score,
            ))

        # 7. Cut-in
        if temporal == 'cutting_in':
            violations.append(Violation(
                violation_type = ViolationType.CUT_IN,
                severity       = 0.7,
                penalty        = self.penalties['cut_off'] * weight,
                object_id=target_id, object_class=class_name,
                description    = f"{class_name} cutting in",
                distance=distance, risk_score=risk_score,
            ))

        # 8. Lane encroachment — same-direction vehicle crossing into our lane.
        #    Oncoming encroachment is handled above in the early-return block.
        #    This fires for same-lane vehicles that drift across the lane mark.
        encroachment = edge_data.get('lane_encroachment', 0.0)
        if is_encroaching and 'front' in zone:
            sev = float(np.clip((encroachment - 0.20) / 0.80, 0.0, 1.0))
            violations.append(Violation(
                violation_type = ViolationType.LANE_ENCROACHMENT,
                severity       = max(0.3, sev),
                penalty        = self.penalties.get('lane_departure', 4.0)
                                 * max(0.3, sev) * weight,
                object_id=target_id, object_class=class_name,
                description    = (f"{class_name} encroaching "
                                  f"{encroachment*100:.0f}% into lane"),
                distance=distance, risk_score=risk_score,
            ))

        return violations

    def _get_risk_level(self, score: float) -> str:
        for level, (lo, hi) in self.config.RISK_LEVELS.items():
            if lo <= score <= hi:
                return level
        return 'unknown'

    def _generate_recommendations(
        self,
        violations:       List[Violation],
        closest_distance: float,
        min_ttc:          float,
        threat_count:     int,
    ) -> List[str]:
        """
        Generate actionable recommendations.
        Only returns non-empty list when the situation is genuinely dangerous
        (WARNING level or worse) to avoid suggestion fatigue.
        """
        recs = []
        risk_level = self._get_risk_level(self.current_score)

        # Only generate suggestions at WARNING or worse.  SAFE and CAUTION
        # are normal driving — cluttering the screen with tips at those levels
        # is exactly what caused suggestion fatigue.
        if risk_level in ('safe', 'caution'):
            return recs

        if 0 < min_ttc < _TTC_CRITICAL:
            recs.append("IMMEDIATE ACTION – Emergency braking may be required")
        if 0 < closest_distance < _DIST_CRITICAL:
            recs.append("CRITICAL PROXIMITY – Maintain safe distance immediately")

        vtypes = {v.violation_type for v in violations}
        if ViolationType.PEDESTRIAN_RISK    in vtypes:
            recs.append("Pedestrian nearby – reduce speed")
        if ViolationType.TAILGATING         in vtypes:
            recs.append("Following too close – increase following distance")
        if ViolationType.HIGH_CLOSING_SPEED in vtypes:
            recs.append("Object closing fast – prepare to brake")
        if ViolationType.CUT_IN             in vtypes:
            recs.append("Vehicle cutting in – be ready to react")
        if ViolationType.LANE_ENCROACHMENT  in vtypes:
            recs.append("Oncoming vehicle crossing into lane – move aside")
        if ViolationType.TRAFFIC_DENSITY    in vtypes:
            recs.append("Dense traffic nearby – reduce speed and increase gaps")
        if threat_count >= 3:
            recs.append("Multiple threats – heightened caution")

        if risk_level == 'critical':
            recs.append("CRITICAL RISK – consider stopping if safe")
        elif risk_level == 'danger':
            recs.append("HIGH RISK – reduce speed and scan surroundings")

        return recs[:4]

    def get_session_summary(self) -> Dict[str, Any]:
        avg_score = np.mean(self.score_history) if self.score_history else 100.0
        if   avg_score >= 85: rating = "EXCELLENT"
        elif avg_score >= 70: rating = "GOOD"
        elif avg_score >= 50: rating = "FAIR"
        elif avg_score >= 30: rating = "POOR"
        else:                 rating = "CRITICAL"
        return {
            'frames_processed':      self.frames_processed,
            'final_score':           self.current_score,
            'average_score':         avg_score,
            'min_score':             self.min_score_reached,
            'max_risk_seen':         self.max_risk_seen,
            'total_violations':      self.total_violations,
            'violation_breakdown':   {
                v.value: c
                for v, c in self.violation_counts.items() if c > 0
            },
            'safety_rating':         rating,
            'avg_threats_per_frame': np.mean(self.threat_history) if self.threat_history else 0,
        }
