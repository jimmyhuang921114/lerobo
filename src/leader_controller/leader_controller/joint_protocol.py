"""Shared, dependency-free joint command conversion and validation."""

import math
from pathlib import Path

JOINT_LIMITS = {
    "shoulder_pan": (-110.0, 110.0),
    "shoulder_lift": (-100.0, 100.0),
    "elbow_flex": (-96.8298, 96.8298),
    "wrist_flex": (-95.0, 95.0),
    "wrist_roll": (-157.2110, 162.7893),
    "gripper": (-10.0, 100.0),
}
JOINTS = tuple(JOINT_LIMITS)
ARM_JOINTS = JOINTS[:-1]


def calibration_path(value):
    """Require an existing calibration; never silently recalibrate hardware."""
    path = Path(value).expanduser().resolve()
    if path.suffix != ".json" or not path.is_file():
        raise ValueError(f"Calibration JSON does not exist: {path}")
    return path


def topic_namespace(target, arm):
    return f"/vla/{arm}" if target == "sim" else f"/so101/{arm}"


def named_positions(names, positions):
    """Reject incomplete, duplicate, unknown or non-finite joint commands."""
    if len(names) != len(JOINTS) or len(positions) != len(JOINTS) or set(names) != set(JOINTS):
        raise ValueError("Expected exactly the six unique SO-101 joint names and positions")
    values = dict(zip(names, positions))
    if not all(math.isfinite(value) for value in values.values()):
        raise ValueError("Joint positions must be finite")
    return values


def action_to_radians(action, *, simulation=False):
    """Canonical gripper 0..100 percent maps to 0..100 degrees on the wire."""
    degrees = {joint: float(action[f"{joint}.pos"]) for joint in JOINTS}
    named_positions(list(degrees), list(degrees.values()))
    degrees["gripper"] = min(100.0, max(0.0, degrees["gripper"]))
    if simulation:
        degrees = {j: min(hi, max(lo, degrees[j])) for j, (lo, hi) in JOINT_LIMITS.items()}
    return {joint: math.radians(value) for joint, value in degrees.items()}


def radians_to_action(values):
    """Invert the canonical interface (gripper radians encode opening, not measured geometry)."""
    named_positions(list(values), list(values.values()))
    degrees = {joint: math.degrees(values[joint]) for joint in JOINTS}
    if not -1e-6 <= degrees["gripper"] <= 100.0 + 1e-6:
        raise ValueError("Gripper command must encode 0..100 percent as 0..100 degrees in radians")
    degrees["gripper"] = min(100.0, max(0.0, degrees["gripper"]))
    return {f"{joint}.pos": value for joint, value in degrees.items()}


def limit_step(current, target, dt, arm_speed, gripper_speed):
    """Limit each target step from measured position; cap dt after scheduling stalls."""
    dt = min(0.05, max(0.0, dt))
    result = {}
    for joint in JOINTS:
        key = f"{joint}.pos"
        step = (gripper_speed if joint == "gripper" else arm_speed) * dt
        result[key] = current[key] + max(-step, min(step, target[key] - current[key]))
    return result


def verify_calibration(device):
    """Check stored motor calibration before configure() can enable torque."""
    device.bus.connect()
    try:
        if not device.bus.is_calibrated:
            raise RuntimeError("Calibration JSON does not match this arm's motor settings")
        if set(device.calibration) != set(JOINTS):
            raise RuntimeError("Calibration must contain all six SO-101 joints")
        if any(c.range_max <= c.range_min for c in device.calibration.values()):
            raise RuntimeError("Invalid calibration range")
    finally:
        device.bus.disconnect(disable_torque=False)
