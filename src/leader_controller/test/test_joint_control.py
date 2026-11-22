"""Hardware-free tests for the joint protocol and receiver control decisions."""

import importlib
import math
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from leader_controller.joint_protocol import (
    JOINTS, action_to_radians, limit_step, named_positions,
    radians_to_action, topic_namespace, verify_calibration,
)


def action(value=0.0):
    return {f"{joint}.pos": value for joint in JOINTS}


class ProtocolTests(unittest.TestCase):
    def test_roundtrip_including_gripper(self):
        original = action(45.0)
        original["gripper.pos"] = 80.0
        result = radians_to_action(action_to_radians(original))
        for key in original:
            self.assertAlmostEqual(result[key], original[key])

    def test_sim_limits_do_not_clip_real_arm(self):
        self.assertAlmostEqual(action_to_radians(action(170), simulation=True)["shoulder_pan"], math.radians(110))
        self.assertAlmostEqual(action_to_radians(action(170))["shoulder_pan"], math.radians(170))

    def test_named_positions_reordered(self):
        names = list(reversed(JOINTS))
        result = named_positions(names, list(range(6)))
        self.assertEqual(result["gripper"], 0)
        self.assertEqual(result["shoulder_pan"], 5)

    def test_invalid_messages(self):
        cases = [
            (list(JOINTS)[:-1], [0] * 5),
            ([JOINTS[0]] * 6, [0] * 6),
            (list(JOINTS), [0] * 5),
            (list(JOINTS), [float("nan")] * 6),
            (list(JOINTS), [float("inf")] * 6),
        ]
        for names, positions in cases:
            with self.subTest(names=names, positions=positions), self.assertRaises(ValueError):
                named_positions(names, positions)

    def test_invalid_gripper(self):
        values = dict.fromkeys(JOINTS, 0.0)
        values["gripper"] = math.radians(120)
        with self.assertRaises(ValueError):
            radians_to_action(values)

    def test_step_limits_and_stall(self):
        command = limit_step(action(), action(90), 10, 30, 20)
        self.assertAlmostEqual(command["shoulder_pan.pos"], 1.5)
        self.assertAlmostEqual(command["gripper.pos"], 1.0)
        command = limit_step(action(20), action(0), 0.025, 30, 20)
        self.assertAlmostEqual(command["shoulder_pan.pos"], 19.25)

    def test_namespaces(self):
        self.assertEqual(topic_namespace("real", "right"), "/so101/right")
        self.assertEqual(topic_namespace("sim", "left"), "/vla/left")

    def test_bad_calibration_disconnects(self):
        device = Mock()
        device.bus.is_calibrated = False
        with self.assertRaises(RuntimeError):
            verify_calibration(device)
        device.bus.disconnect.assert_called_once_with(disable_torque=False)
        device.connect.assert_not_called()


class FakeJointState:
    def __init__(self):
        self.header = SimpleNamespace(stamp=SimpleNamespace(sec=100, nanosec=0))
        self.name = list(JOINTS)
        self.position = [0.0] * 6


class FakeNode:
    def __init__(self, name):
        self.publishers = 1
        self.logger = Mock()
        self.publisher = Mock()

    def create_publisher(self, *args):
        return self.publisher

    def create_subscription(self, *args):
        return None

    def create_timer(self, *args):
        return None

    def get_logger(self):
        return self.logger

    def count_publishers(self, *args):
        return self.publishers

    def get_clock(self):
        return SimpleNamespace(now=lambda: SimpleNamespace(
            nanoseconds=100_100_000_000,
            to_msg=lambda: SimpleNamespace(sec=100, nanosec=100_000_000),
        ))


def load_receiver():
    modules = {name: ModuleType(name) for name in (
        "rclpy", "rclpy.node", "lerobot", "lerobot.robots", "lerobot.robots.so_follower",
        "sensor_msgs", "sensor_msgs.msg",
    )}
    modules["rclpy.node"].Node = FakeNode
    modules["lerobot.robots.so_follower"].SO101Follower = Mock()
    modules["lerobot.robots.so_follower"].SO101FollowerConfig = Mock()
    modules["sensor_msgs.msg"].JointState = FakeJointState
    with patch.dict(sys.modules, modules):
        return importlib.import_module("leader_controller.follower_receiver")


class ReceiverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_receiver()

    @classmethod
    def tearDownClass(cls):
        sys.modules.pop("leader_controller.follower_receiver", None)

    def setUp(self):
        self.robot = Mock()
        self.robot.bus.resolution.return_value = 4096
        self.robot.calibration = {j: SimpleNamespace(range_min=0, range_max=4095) for j in JOINTS}
        self.robot.get_observation.return_value = action(10)
        args = SimpleNamespace(arm="right", fps=40, timeout=0.5, speed_deg_s=30, gripper_percent_s=20)
        self.node = self.module.FollowerReceiver(self.robot, args)

    def test_first_command_uses_measured_pose(self):
        message = FakeJointState()
        message.position = [math.radians(90)] * 6
        self.node.receive(message)
        with patch.object(self.module.time, "monotonic", return_value=self.node.last_tick + 0.025):
            self.node.tick()
        sent = self.robot.send_action.call_args.args[0]
        self.assertAlmostEqual(sent["shoulder_pan.pos"], 10.75)
        self.assertAlmostEqual(sent["gripper.pos"], 10.5)

    def test_timeout_holds_and_new_command_resumes(self):
        message = FakeJointState()
        message.position = [math.radians(90)] * 6
        self.node.receive(message)
        with patch.object(self.module.time, "monotonic", return_value=self.node.received_at + 1):
            self.node.tick()
        self.assertEqual(self.robot.send_action.call_args.args[0], action(10))
        self.robot.get_observation.return_value = action(11)
        self.node.tick()
        # Same hold target despite new measured position, until a new command arrives.
        self.assertEqual(self.robot.send_action.call_args.args[0], action(10))
        message.header.stamp.nanosec = 50_000_000
        self.node.receive(message)
        self.node.tick()
        self.assertIsNone(self.node.hold)

    def test_stale_future_and_duplicate_commands_rejected(self):
        for seconds in (0, 99, 101):
            message = FakeJointState()
            message.header.stamp.sec = seconds
            self.node.receive(message)
            self.assertIsNone(self.node.target)
        message = FakeJointState()
        self.node.receive(message)
        self.assertIsNotNone(self.node.target)
        self.node.receive(message)
        self.assertIsNone(self.node.target)

    def test_out_of_range_and_multiple_sources_hold(self):
        message = FakeJointState()
        message.position[0] = math.radians(181)
        self.node.receive(message)
        self.assertIsNone(self.node.target)
        self.node.receive(FakeJointState())
        self.node.publishers = 2
        self.node.tick()
        self.assertEqual(self.robot.send_action.call_args.args[0], action(10))

    def test_feedback_is_measured_not_target(self):
        self.node.receive(FakeJointState())
        self.node.tick()
        message = self.robot.send_action.call_args.args[0]
        self.assertNotEqual(message, action(0))
        published = self.node.publisher.publish.call_args.args[0]
        self.assertEqual(published.name, list(JOINTS))
        self.assertAlmostEqual(published.position[0], math.radians(10))


if __name__ == "__main__":
    unittest.main()
