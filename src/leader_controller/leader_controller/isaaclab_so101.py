"""LeRobot Robot adapter for the SO-101 tabletop simulation over ROS 2."""

import math
import time
from collections import deque
from dataclasses import dataclass, field
from threading import Condition, Thread
from typing import Literal

import numpy as np
import rclpy
from lerobot.robots import Robot, RobotConfig
from rclpy.context import Context
from rclpy.executors import SingleThreadedExecutor
from rclpy.qos import QoSProfile, qos_profile_sensor_data
from sensor_msgs.msg import Image, JointState
from std_srvs.srv import Trigger

# USD revolute limits for the scene's default so101_new_calib model, in degrees.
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


@RobotConfig.register_subclass("isaaclab_so101")
@dataclass
class IsaacLabSO101Config(RobotConfig):
    arm: Literal["left", "right"] = "left"
    joint_directions: dict[str, int] = field(default_factory=dict)
    joint_offsets_deg: dict[str, float] = field(default_factory=dict)
    gripper_at_zero_deg: float = 0.0
    gripper_at_hundred_deg: float = 100.0
    connection_timeout_s: float = 12.0
    observation_timeout_s: float = 2.0
    max_observation_age_s: float = 0.75
    max_timestamp_skew_s: float = 0.15
    capture_images: bool = True
    command_smoothing_s: float = 0.0
    command_rate_limit_deg_s: float = 0.0

    def __post_init__(self):
        super().__post_init__()
        if self.arm not in ("left", "right"):
            raise ValueError("arm must be left or right")
        if set(self.joint_directions) - set(ARM_JOINTS) or set(self.joint_offsets_deg) - set(ARM_JOINTS):
            raise ValueError("Joint directions and offsets apply to the five arm joints.")
        if any(direction not in (-1, 1) for direction in self.joint_directions.values()):
            raise ValueError("Joint directions must be +1 or -1.")
        if any(not math.isfinite(offset) for offset in self.joint_offsets_deg.values()):
            raise ValueError("Joint offsets must be finite.")
        lower, upper = JOINT_LIMITS["gripper"]
        if not all(lower <= angle <= upper for angle in (self.gripper_at_zero_deg, self.gripper_at_hundred_deg)):
            raise ValueError("Gripper endpoint angles must be within the simulated joint limits.")
        if self.gripper_at_zero_deg == self.gripper_at_hundred_deg:
            raise ValueError("The gripper endpoints must differ.")
        for value in (self.command_smoothing_s, self.command_rate_limit_deg_s):
            if not math.isfinite(value) or value < 0:
                raise ValueError("Command smoothing and rate limit must be finite and nonnegative.")
        for value in (
            self.connection_timeout_s,
            self.observation_timeout_s,
            self.max_observation_age_s,
            self.max_timestamp_skew_s,
        ):
            if not math.isfinite(value) or value <= 0:
                raise ValueError("Timeout, observation age and timestamp skew must be positive and finite.")


@dataclass(frozen=True)
class _Sample:
    message: JointState | Image
    received_at: float

    @property
    def stamp(self):
        stamp = self.message.header.stamp
        return stamp.sec + stamp.nanosec * 1e-9


class IsaacLabSO101(Robot):
    """Bridge LeRobot degree/percent commands to Isaac Sim's radian JointState interface."""

    config_class = IsaacLabSO101Config
    name = "isaaclab_so101"
    image_shape = (480, 640, 3)

    def __init__(self, config: IsaacLabSO101Config):
        super().__init__(config)
        self.config = config
        arm_namespace = f"/vla/{config.arm}"
        self.cameras = (
            {"wrist": f"{arm_namespace}/wrist/image_raw", "table": "/vla/table/image_raw"}
            if config.capture_images
            else {}
        )
        self._state_topic = f"{arm_namespace}/joint_states"
        self._command_topic = f"{arm_namespace}/joint_commands"
        self._context = None
        self._executor = None
        self._spin_thread = None
        self._node = None
        self._publisher = None
        self._reset_client = None
        self._random_reset_client = None
        self._samples: dict[str, _Sample] = {}
        self._last_image_receipts: dict[str, float] = {}
        self._samples_ready = Condition()
        self._last_command_deg: dict[str, float] = {}
        self._last_command_time = 0.0
        self._commands = deque(maxlen=512)

    @property
    def observation_features(self):
        return {**self.action_features, **dict.fromkeys(self.cameras, self.image_shape)}

    @property
    def action_features(self):
        return {f"{joint}.pos": float for joint in JOINTS}

    @property
    def is_connected(self):
        return self._context is not None and self._context.ok() and self._publisher is not None

    @property
    def is_calibrated(self):
        return True

    def calibrate(self):
        """The virtual arm has no hardware calibration routine."""

    def configure(self):
        """The scene configures its own articulation controller."""

    def connect(self, calibrate=True):
        if self.is_connected:
            raise RuntimeError("Isaac Lab robot is already connected.")
        self._context = Context()
        try:
            rclpy.init(args=[], context=self._context)
            self._node = rclpy.create_node(f"lerobot_isaaclab_{self.config.arm}", context=self._context)
            self._executor = SingleThreadedExecutor(context=self._context)
            self._executor.add_node(self._node)
            self._publisher = self._node.create_publisher(JointState, self._command_topic, 10)
            self._reset_client = self._node.create_client(Trigger, "/vla/reset_scene")
            self._random_reset_client = self._node.create_client(Trigger, "/vla/reset_scene_random")
            self._node.create_subscription(
                JointState,
                self._state_topic,
                lambda message: self._receive("joints", message),
                qos_profile_sensor_data,
            )
            for key, topic in self.cameras.items():
                self._node.create_subscription(
                    Image, topic, lambda message, key=key: self._receive(key, message), QoSProfile(depth=1)
                )
            spin_thread = Thread(target=self._executor.spin, name="isaaclab-ros")
            spin_thread.start()
            self._spin_thread = spin_thread
            self._wait_for_observation(self.config.connection_timeout_s, require_command_subscriber=True)
        except BaseException:
            self.disconnect()
            raise

    def disconnect(self):
        if self._executor is not None:
            self._executor.shutdown()
        if self._spin_thread is not None:
            self._spin_thread.join()
            self._spin_thread = None
        if self._node is not None:
            self._node.destroy_node()
        if self._context is not None:
            self._context.try_shutdown()
        self._publisher = self._node = self._executor = self._context = None
        self._reset_client = None
        self._random_reset_client = None
        self._samples.clear()
        self._last_image_receipts.clear()
        self._last_command_deg.clear()
        self._last_command_time = 0.0
        self._commands.clear()

    def _receive(self, key, message):
        with self._samples_ready:
            self._samples[key] = _Sample(message, time.monotonic())
            self._samples_ready.notify()

    def _wait_for_observation(self, timeout, *, require_command_subscriber=False):
        keys = ("joints", *self.cameras)
        deadline = time.monotonic() + timeout
        with self._samples_ready:
            while self.is_connected:
                now = time.monotonic()
                if all(key in self._samples for key in keys):
                    samples = {key: self._samples[key] for key in keys}
                    stamps = [sample.stamp for sample in samples.values()]
                    fresh = all(
                        now - sample.received_at <= self.config.max_observation_age_s for sample in samples.values()
                    )
                    new_images = all(
                        samples[key].received_at > self._last_image_receipts.get(key, -math.inf)
                        for key in self.cameras
                    )
                    can_send = not require_command_subscriber or self._publisher.get_subscription_count() > 0
                    aligned = max(stamps) - min(stamps) <= self.config.max_timestamp_skew_s
                    if fresh and new_images and aligned and can_send:
                        return samples
                remaining = deadline - now
                if remaining <= 0:
                    break
                self._samples_ready.wait(timeout=min(0.1, remaining))
        topics = ", ".join((self._state_topic, *self.cameras.values()))
        command = f" and a subscriber on {self._command_topic}" if require_command_subscriber else ""
        raise TimeoutError(f"Timed out waiting for fresh, time-aligned data on {topics}{command}.")

    def _image_array(self, image):
        height, width, _ = self.image_shape
        if (image.height, image.width) != (height, width) or image.encoding not in ("rgb8", "bgr8"):
            raise ValueError(
                f"Expected {width}x{height} RGB/BGR image, got {image.width}x{image.height} {image.encoding}"
            )
        rows = np.frombuffer(image.data, dtype=np.uint8).reshape(height, image.step)
        pixels = rows[:, : width * 3].reshape(self.image_shape)
        if image.encoding == "bgr8":
            pixels = pixels[..., ::-1]
        return pixels.copy()

    def latest_preview(self, key):
        with self._samples_ready:
            sample = self._samples.get(key)
        if sample is not None and time.monotonic() - sample.received_at <= self.config.max_observation_age_s:
            return sample.received_at, sample.message
        return None

    def capture_record_sample(self, previous_receipts, started_at):
        """Return the next aligned camera pair, state and preceding sent command."""
        with self._samples_ready:
            samples = [self._samples.get(key) for key in ("joints", *self.cameras)]
            if any(sample is None for sample in samples):
                return None
            state, *images = samples
            receipts = tuple(sample.received_at for sample in images)
            if min(receipts) <= started_at or any(a <= b for a, b in zip(receipts, previous_receipts, strict=True)):
                return None
            earliest_receipt = min(sample.received_at for sample in samples)
            if time.monotonic() - earliest_receipt > self.config.max_observation_age_s:
                return None
            stamps = [sample.stamp for sample in samples]
            if max(stamps) - min(stamps) > self.config.max_timestamp_skew_s:
                return None
            command = next((values for sent, values in reversed(self._commands) if sent <= earliest_receipt), None)
        if command is None:
            return None
        positions = dict(zip(state.message.name, state.message.position, strict=True))
        frame = {
            "action": np.asarray(command, dtype=np.float32),
            "observation.state": np.asarray([positions[joint] for joint in JOINTS], dtype=np.float32),
        }
        if not np.isfinite(frame["observation.state"]).all():
            return None
        for key, image in zip(self.cameras, images, strict=True):
            frame[f"observation.images.{key}"] = self._image_array(image.message)
        return receipts, frame

    def reset_scene(self, timeout_s=5.0, *, randomize=False):
        """Request a scene reset while the caller has paused command publication."""
        client = self._random_reset_client if randomize else self._reset_client
        if not client.wait_for_service(timeout_sec=timeout_s):
            raise TimeoutError(f"Restart Isaac Sim with the {client.srv_name} service.")
        future = client.call_async(Trigger.Request())
        deadline = time.monotonic() + timeout_s
        while not future.done() and time.monotonic() < deadline:
            time.sleep(0.01)
        if not future.done():
            future.cancel()
            raise TimeoutError("No response to the scene reset request.")
        response = future.result()
        if not response.success:
            raise RuntimeError(response.message)
        with self._samples_ready:
            self._samples.clear()
            self._last_image_receipts.clear()
            self._commands.clear()
            self._last_command_deg.clear()
        self._wait_for_observation(timeout_s)
        return response.message

    @staticmethod
    def _state_degrees(state):
        positions = dict(zip(state.name, state.position, strict=True))
        try:
            degrees = {joint: math.degrees(positions[joint]) for joint in JOINTS}
        except KeyError as error:
            raise ValueError(f"Isaac Lab joint state is missing {error.args[0]}") from error
        if any(not math.isfinite(value) for value in degrees.values()):
            raise ValueError("Isaac Lab joint state contains a non-finite position.")
        return degrees

    def get_observation(self):
        if not self.is_connected:
            raise ConnectionError("Isaac Lab robot is disconnected.")
        samples = self._wait_for_observation(self.config.observation_timeout_s)
        observation = self._from_sim_degrees(self._state_degrees(samples["joints"].message))
        observation.update({key: self._image_array(samples[key].message) for key in self.cameras})
        self._last_image_receipts = {key: samples[key].received_at for key in self.cameras}
        return observation

    def _from_sim_degrees(self, degrees):
        # Keep dataset state in the same coordinates and units as the built-in SO101 Leader actions.
        result = {
            f"{joint}.pos": (degrees[joint] - self.config.joint_offsets_deg.get(joint, 0.0))
            * self.config.joint_directions.get(joint, 1)
            for joint in ARM_JOINTS
        }
        zero = self.config.gripper_at_zero_deg
        span = self.config.gripper_at_hundred_deg - zero
        result["gripper.pos"] = min(100.0, max(0.0, (degrees["gripper"] - zero) / span * 100.0))
        return result

    def _smooth_command(self, target_deg):
        smoothing = self.config.command_smoothing_s
        rate_limit = self.config.command_rate_limit_deg_s
        if smoothing == 0.0 and rate_limit == 0.0:
            return target_deg

        now = time.monotonic()
        if not self._last_command_deg:
            with self._samples_ready:
                state = self._samples["joints"].message
            self._last_command_deg = self._state_degrees(state)
            self._last_command_time = now

        dt = min(now - self._last_command_time, 0.05)
        weight = -math.expm1(-dt / smoothing) if smoothing else 1.0
        max_step = rate_limit * dt if rate_limit else math.inf
        command = {}
        for joint, target in target_deg.items():
            previous = self._last_command_deg[joint]
            step = weight * (target - previous)
            command[joint] = previous + min(max_step, max(-max_step, step))
        self._last_command_deg = command
        self._last_command_time = now
        return command

    def send_action(self, action):
        if not self.is_connected:
            raise ConnectionError("Isaac Lab robot is disconnected.")
        values = {joint: float(action[f"{joint}.pos"]) for joint in JOINTS}
        if any(not math.isfinite(value) for value in values.values()):
            raise ValueError("Leader action contains a non-finite position.")
        degrees = {
            joint: values[joint] * self.config.joint_directions.get(joint, 1)
            + self.config.joint_offsets_deg.get(joint, 0.0)
            for joint in ARM_JOINTS
        }
        zero = self.config.gripper_at_zero_deg
        span = self.config.gripper_at_hundred_deg - zero
        degrees["gripper"] = zero + span * min(100.0, max(0.0, values["gripper"])) / 100.0
        bounded = {
            joint: min(upper, max(lower, degrees[joint]))
            for joint, (lower, upper) in JOINT_LIMITS.items()
        }
        bounded = self._smooth_command(bounded)
        message = JointState()
        message.header.stamp = self._node.get_clock().now().to_msg()
        message.name = list(JOINTS)
        message.position = [math.radians(bounded[joint]) for joint in JOINTS]
        self._publisher.publish(message)
        with self._samples_ready:
            self._commands.append((time.monotonic(), tuple(message.position)))
        return self._from_sim_degrees(bounded)
