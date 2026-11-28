"""Receive canonical ROS 2 joint targets and drive a calibrated physical SO-101."""

import argparse
import math
import time

import rclpy
from rclpy.node import Node
from lerobot.robots.so_follower import SO101Follower, SO101FollowerConfig
from sensor_msgs.msg import JointState

from leader_controller.common.joint_protocol import (
    ARM_JOINTS, JOINTS, action_to_radians, calibration_path, limit_step,
    named_positions, radians_to_action, topic_namespace, verify_calibration,
)


class FollowerReceiver(Node):
    def __init__(self, follower, args):
        super().__init__(f"so101_follower_{args.arm}")
        self.follower = follower
        self.args = args
        self.target = None
        self.received_at = 0.0
        self.last_tick = time.monotonic()
        self.hold = None
        self.commanded = None
        self.last_stamp = -math.inf
        self.clipped_joints = set()
        self.first_command_logged = False
        torque = follower.bus.sync_read("Torque_Enable", normalize=False)
        modes = follower.bus.sync_read("Operating_Mode", normalize=False)
        self.get_logger().info(f"Follower motor registers: torque={torque}, mode={modes}")
        # LeRobot DEGREES normalization uses midpoint and resolution-1.
        scale = 360.0 / (follower.bus.resolution("sts3215") - 1)
        self.limits = {
            j: (follower.calibration[j].range_max - follower.calibration[j].range_min) * scale / 2
            for j in ARM_JOINTS
        }
        namespace = topic_namespace("real", args.arm)
        self.state_publisher = self.create_publisher(JointState, namespace + "/joint_states", 1)
        self.create_subscription(JointState, namespace + "/joint_commands", self.receive, 1)
        self.create_timer(1 / args.fps, self.tick)
        self.get_logger().info(f"Listening on {namespace}/joint_commands; waiting for fresh commands.")

    def receive(self, message):
        try:
            values = named_positions(message.name, message.position)
            action = radians_to_action(values)
            stamp = message.header.stamp.sec + message.header.stamp.nanosec * 1e-9
            now_ros = self.get_clock().now().nanoseconds * 1e-9
            if not 0 <= now_ros - stamp <= self.args.timeout or stamp <= self.last_stamp:
                raise ValueError("Stale, future, zero or out-of-order timestamp; synchronize host clocks")
            for joint, limit in self.limits.items():
                key = f"{joint}.pos"
                target = action[key]
                bounded = min(limit, max(-limit, target))
                if bounded != target:
                    if joint not in self.clipped_joints:
                        self.get_logger().warning(
                            f"{joint} target exceeds follower calibration range; "
                            f"limiting to +/-{limit:.1f} degrees."
                        )
                    self.clipped_joints.add(joint)
                else:
                    self.clipped_joints.discard(joint)
                action[key] = bounded
            self.target = action
            self.last_stamp = stamp
            self.received_at = time.monotonic()
        except (ValueError, TypeError) as error:
            # Malformed commands stop tracking on the next control tick.
            self.target = None
            self.get_logger().warning(f"Rejected command: {error}")

    def tick(self):
        now = time.monotonic()
        dt = now - self.last_tick
        self.last_tick = now
        current = self.follower.get_observation()
        values = action_to_radians(current)
        message = JointState()
        message.header.stamp = self.get_clock().now().to_msg()
        message.name = list(JOINTS)
        message.position = [values[joint] for joint in JOINTS]
        self.state_publisher.publish(message)
        if self.count_publishers(topic_namespace("real", self.args.arm) + "/joint_commands") > 1:
            self.target = None
        active = self.target is not None and now - self.received_at <= self.args.timeout
        if active:
            self.hold = None
            if self.commanded is None:
                self.commanded = {key: value for key, value in current.items() if key.endswith(".pos")}
            self.commanded = limit_step(
                self.commanded, self.target, dt, self.args.speed_deg_s, self.args.gripper_percent_s
            )
            command = self.commanded
        else:
            self.target = None
            self.commanded = None
            if self.hold is None:
                self.hold = {f"{joint}.pos": current[f"{joint}.pos"] for joint in JOINTS}
                self.get_logger().warning("No valid single command source: holding measured position.")
            command = self.hold
        sent = self.follower.send_action(command)
        if active and not self.first_command_logged:
            self.get_logger().info(
                f"First command check: target={self.target}, current={current}, sent={sent}"
            )
            self.first_command_logged = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    parser.add_argument("--calibration", required=True)
    parser.add_argument("--arm", choices=("left", "right"), default="right")
    parser.add_argument("--fps", type=int, default=40)
    parser.add_argument("--timeout", type=float, default=0.5)
    parser.add_argument("--speed-deg-s", type=float, default=30.0)
    parser.add_argument("--gripper-percent-s", type=float, default=30.0)
    parser.add_argument("--disable-torque-on-exit", action="store_true",
                        help="Release torque on exit; default keeps torque to avoid dropping the arm")
    args = parser.parse_args()
    if not 1 <= args.fps <= 100:
        parser.error("fps must be between 1 and 100")
    if any(not math.isfinite(v) or v <= 0 for v in (args.timeout, args.speed_deg_s, args.gripper_percent_s)):
        parser.error("timeout and speed limits must be positive and finite")
    try:
        calibration = calibration_path(args.calibration)
    except ValueError as error:
        parser.error(str(error))
    follower = SO101Follower(SO101FollowerConfig(
        port=args.port, id=calibration.stem, calibration_dir=calibration.parent,
        use_degrees=True, disable_torque_on_disconnect=args.disable_torque_on_exit,
    ))
    node = None
    rclpy.init(args=[])
    try:
        verify_calibration(follower)
        follower.connect(calibrate=False)
        node = FollowerReceiver(follower, args)
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            if follower.bus.is_connected:
                # Replace any pending target with measured position before disconnecting.
                try:
                    follower.send_action(follower.get_observation())
                finally:
                    follower.disconnect()
        finally:
            if node is not None:
                node.destroy_node()
            if rclpy.ok():
                rclpy.shutdown()


if __name__ == "__main__":
    main()
