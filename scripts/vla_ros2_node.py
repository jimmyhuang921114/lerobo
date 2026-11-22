"""Monitor SO-101 joint states or send a single joint-position command over ROS 2."""

import argparse
import time

import rclpy
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from sensor_msgs.msg import JointState


JOINT_NAMES = [
    "shoulder_pan",
    "shoulder_lift",
    "elbow_flex",
    "wrist_flex",
    "wrist_roll",
    "gripper",
]


class VLAJointNode(Node):
    def __init__(self, arm: str, positions: list[float] | None):
        super().__init__("vla_so101_" + arm)
        arms = ("left", "right") if arm == "both" else (arm,)
        self._command_publishers = {}
        self._last_log = {}
        for name in arms:
            self.create_subscription(
                JointState,
                f"/vla/{name}/joint_states",
                lambda msg, selected=name: self._show_state(selected, msg),
                10,
            )
        if positions is not None:
            if len(positions) != len(JOINT_NAMES):
                raise ValueError("Pass exactly 6 positions in radians, in SO-101 joint order.")
            publisher = self.create_publisher(JointState, f"/vla/{arm}/joint_commands", 10)
            self._command_publishers[arm] = publisher
            self._command = JointState()
            self._command.name = JOINT_NAMES
            self._command.position = positions
            self._sent = False
            self.create_timer(1.0, self._send_once)
        else:
            self._sent = True

    def _send_once(self):
        if not self._sent:
            self._command_publishers[next(iter(self._command_publishers))].publish(self._command)
            self.get_logger().info("Published joint-position command")
            self._sent = True

    def _show_state(self, arm: str, msg: JointState):
        now = time.monotonic()
        if now - self._last_log.get(arm, 0.0) < 1.0:
            return
        self._last_log[arm] = now
        if len(msg.name) != 6 or len(msg.position) != 6:
            self.get_logger().warning(f"{arm}: invalid JointState (names={len(msg.name)}, positions={len(msg.position)})")
            return
        if not all(map(lambda value: abs(value) < 1e6, msg.position)):
            self.get_logger().warning(f"{arm}: ignored non-finite or uninitialized joint positions")
            return
        values = ", ".join(f"{name}={value:.3f}" for name, value in zip(msg.name, msg.position))
        self.get_logger().info(f"{arm}: {values}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", choices=("left", "right", "both"), default="both")
    parser.add_argument(
        "--positions",
        nargs=6,
        type=float,
        metavar=("PAN", "SHOULDER", "ELBOW", "WRIST_FLEX", "WRIST_ROLL", "GRIPPER"),
        help="Send one six-joint position command in radians.",
    )
    args = parser.parse_args()

    rclpy.init()
    node = VLAJointNode(args.arm, args.positions)
    node.get_logger().info("Listening for VLA joint states; press Ctrl+C to stop")
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
