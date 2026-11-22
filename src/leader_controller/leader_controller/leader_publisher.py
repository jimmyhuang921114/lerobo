"""Publish Leader positions to either Isaac Sim or a physical follower, without cameras."""

import argparse

import rclpy
from rclpy.node import Node
from lerobot.teleoperators.so_leader import SO101Leader, SO101LeaderConfig
from sensor_msgs.msg import JointState

from .joint_protocol import JOINTS, action_to_radians, calibration_path, topic_namespace, verify_calibration


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=("sim", "real"), required=True)
    parser.add_argument("--arm", choices=("left", "right"), default="right")
    parser.add_argument("--port", required=True)
    parser.add_argument("--calibration", required=True)
    parser.add_argument("--fps", type=int, default=40)
    args = parser.parse_args()
    if not 1 <= args.fps <= 100:
        parser.error("fps must be between 1 and 100")
    try:
        calibration = calibration_path(args.calibration)
    except ValueError as error:
        parser.error(str(error))
    leader = SO101Leader(SO101LeaderConfig(
        port=args.port, id=calibration.stem, calibration_dir=calibration.parent, use_degrees=True,
    ))
    node = None
    rclpy.init(args=[])
    try:
        verify_calibration(leader)
        leader.connect(calibrate=False)
        node = Node(f"so101_leader_{args.target}_{args.arm}")
        topic = topic_namespace(args.target, args.arm) + "/joint_commands"
        publisher = node.create_publisher(JointState, topic, 1)

        def publish():
            values = action_to_radians(leader.get_action(), simulation=args.target == "sim")
            message = JointState()
            message.header.stamp = node.get_clock().now().to_msg()
            message.name = list(JOINTS)
            message.position = [values[joint] for joint in JOINTS]
            publisher.publish(message)

        node.create_timer(1 / args.fps, publish)
        node.get_logger().info(f"Publishing to {topic}; no simulator or cameras required. Ctrl+C to stop.")
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            if leader.bus.is_connected:
                leader.disconnect()
        finally:
            if node is not None:
                node.destroy_node()
            if rclpy.ok():
                rclpy.shutdown()


if __name__ == "__main__":
    main()
