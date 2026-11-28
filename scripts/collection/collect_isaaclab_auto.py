"""Collect simulated SO-101 pick-and-place demonstrations without a physical Leader."""

import argparse
from collections import Counter
import json
from pathlib import Path

import numpy as np


JOINTS = ("shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper")
TASK = "Pick up the ointment tube and place it in the stainless steel tray."
TUBE_PATH = "/World/ointment_tube"
OBJECTS = {
    "ointment_tube": ("ointment tube", 0.016, 0.0),
    "medicine_bottle": ("light-colored medicine bottle", 0.020, 0.026),
    "medicine_bottle_brown": ("brown medicine bottle", 0.015, 0.023),
    "eye_drop_bottle": ("eye drop bottle", 0.015, 0.021),
}


def object_task(name):
    return f"Pick up the {OBJECTS[name][0]} and place it in the stainless steel tray."


TRAY_CENTER = np.array([0.30, -0.155])
CAMERAS = {"wrist": "right_wrist", "table": "table"}
PHYSICS_FPS = 60


class AttemptFailed(Exception):
    """The grasp, trajectory or final placement failed."""


class ArmKinematics:
    """Solve the five arm joints using the revolute frames authored in the robot USD."""

    def __init__(self, stage):
        from pxr import Usd, UsdGeom, UsdPhysics
        from scipy.spatial.transform import Rotation

        robot = stage.GetPrimAtPath("/World/SO101_Right")
        joints = {
            prim.GetName(): UsdPhysics.RevoluteJoint(prim)
            for prim in Usd.PrimRange(robot)
            if prim.IsA(UsdPhysics.RevoluteJoint)
        }

        def frame(position, quaternion):
            matrix = np.eye(4)
            matrix[:3, :3] = Rotation.from_quat(
                [*quaternion.GetImaginary(), quaternion.GetReal()]
            ).as_matrix()
            matrix[:3, 3] = position
            return matrix

        self.links = []
        limits = []
        for name in JOINTS:
            joint = joints[name]
            parent = frame(joint.GetLocalPos0Attr().Get(), joint.GetLocalRot0Attr().Get())
            child = frame(joint.GetLocalPos1Attr().Get(), joint.GetLocalRot1Attr().Get())
            axis = np.eye(3)["XYZ".index(joint.GetAxisAttr().Get())]
            self.links.append((parent, axis, np.linalg.inv(child)))
            limits.append([joint.GetLowerLimitAttr().Get(), joint.GetUpperLimitAttr().Get()])
        self.limits = np.deg2rad(limits)
        base_path = joints[JOINTS[0]].GetBody0Rel().GetTargets()[0]
        base = UsdGeom.Xformable(stage.GetPrimAtPath(base_path))
        self.base = np.asarray(base.ComputeLocalToWorldTransform(Usd.TimeCode.Default())).T
        wrist_path = joints["wrist_roll"].GetBody1Rel().GetTargets()[0]
        tool = UsdGeom.Xformable(stage.GetPrimAtPath(wrist_path.AppendChild("gripperframe")))
        self.tool = np.asarray(tool.GetLocalTransformation()).T

    def forward(self, joints):
        from scipy.spatial.transform import Rotation

        transform = self.base
        for angle, (parent, axis, child) in zip(joints, self.links, strict=False):
            rotation = np.eye(4)
            rotation[:3, :3] = Rotation.from_rotvec(axis * angle).as_matrix()
            transform = transform @ parent @ rotation @ child
        return transform @ self.tool

    def solve(self, position, closing_axis, start, tool_up=(0.0, 0.0, 1.0)):
        from scipy.optimize import least_squares

        limits = self.limits[:5].T

        def residual(joints):
            tool = self.forward(joints)
            return np.concatenate([
                45 * (tool[:3, 3] - position),
                0.55 * (tool[:3, 2] - closing_axis),
                0.55 * (tool[:3, 1] - tool_up),
            ])

        seeds = [start[:5], [0, 0.6, 0.8, -1.2, 0], [0, -0.6, -0.8, 1.2, 0]]
        results = [least_squares(residual, np.clip(seed, *limits), bounds=limits, max_nfev=65)
                   for seed in seeds]
        best = min(results, key=lambda result: np.linalg.norm(result.fun) + 0.005 * np.linalg.norm(result.x - start[:5]))
        if np.linalg.norm(self.forward(best.x)[:3, 3] - position) > 0.018:
            raise AttemptFailed(f"IK could not reach {position.round(3).tolist()}")
        return best.x


def tube_axis(pose):
    from scipy.spatial.transform import Rotation

    return Rotation.from_quat(pose[3:]).apply([0.0, 0.0, 1.0])


def in_tray(pose, velocity):
    axis = tube_axis(pose)
    ends = pose[:3] + np.array([[0.0], [0.138]]) * axis
    center = ends.mean(axis=0)
    cross_section = 0.0155 * np.sqrt(np.clip(1 - axis[:2] ** 2, 0, 1))
    return (
        np.all(np.abs(ends[:, :2] - TRAY_CENTER) + cross_section <= [0.078, 0.053])
        and 0.750 <= center[2] <= 0.775
        and abs(axis[2]) <= 0.2
        and np.linalg.norm(velocity[:3]) < 0.025
        and np.linalg.norm(velocity[3:]) < 0.3
    )


class Collector:
    def __init__(self, args, app, sim, stage, arm_path, cameras, props):
        import torch
        from isaacsim.core.simulation_manager import SimulationManager

        physics = SimulationManager.get_physics_sim_view()
        self.arm = physics.create_articulation_view(arm_path)
        self.tube = physics.create_rigid_body_view(TUBE_PATH)
        if self.arm.count != 1 or self.tube.count != 1:
            raise RuntimeError("Could not resolve the right articulation and ointment tube")
        self.order = [self.arm.shared_metatype.dof_names.index(joint) for joint in JOINTS]
        self.home = self.arm.get_dof_positions().clone()
        self.targets = self.home.clone()
        self.index = torch.zeros(1, dtype=torch.int32, device=self.home.device)
        self.tube_home = self.tube.get_transforms().clone()
        self.zero_dof = torch.zeros_like(self.home)
        self.zero_tube = torch.zeros_like(self.tube.get_velocities())
        self.other_props = {}
        for path in props:
            if path != TUBE_PATH:
                prop = physics.create_rigid_body_view(path)
                if prop.count != 1:
                    raise RuntimeError(f"Could not resolve tabletop object {path}")
                self.other_props[path.rsplit("/", 1)[-1]] = (
                    prop, prop.get_transforms().clone(), torch.zeros_like(prop.get_velocities()),
                )
        self.kinematics = ArmKinematics(stage)
        self.app, self.sim = app, sim
        self.cameras = {key: cameras[value] for key, value in CAMERAS.items()} if cameras else {}
        self.interval = PHYSICS_FPS // args.record_fps
        self.rng = np.random.default_rng(args.seed)
        self.open_angle = np.deg2rad(55)
        self.close_angle = np.deg2rad(-8)

    def state(self):
        return self.arm.get_dof_positions()[0, self.order].cpu().numpy().copy()

    def tube_pose(self):
        return self.tube.get_transforms()[0].cpu().numpy().copy()

    def target_pose(self):
        return self.target.get_transforms()[0].cpu().numpy().copy()

    def layout(self):
        # All four tasks in a group start at the same poses. Slot assignments rotate
        # across groups so no object consistently occupies the same part of the table.
        slots = np.array([[0.229, -0.010], [0.287, -0.017], [0.345, -0.012], [0.403, -0.017]])
        slots += self.rng.uniform(-0.003, 0.003, size=slots.shape)
        return {
            name: (slots[slot], self.rng.uniform(-0.13, 0.13))
            for name, slot in zip(OBJECTS, self.rng.permutation(4), strict=True)
        }

    def reset(self, name, layout):
        from scipy.spatial.transform import Rotation

        pose = self.tube_home.clone()
        original = pose[0, 3:].cpu().numpy()
        if layout is None:
            yaw = self.rng.uniform(-0.20, 0.20)
            center = np.array([self.rng.uniform(0.295, 0.345), self.rng.uniform(-0.025, 0.005)])
        else:
            center, yaw = layout["ointment_tube"]
        rotation = Rotation.from_euler("z", yaw) * Rotation.from_quat(original)
        pose[0, :2] = pose.new_tensor(center - rotation.apply([0, 0, 0.069])[:2])
        pose[0, 3:] = pose.new_tensor(rotation.as_quat())
        self.arm.set_dof_positions(self.home, self.index)
        self.arm.set_dof_velocities(self.zero_dof, self.index)
        self.arm.set_dof_velocity_targets(self.zero_dof, self.index)
        self.targets.copy_(self.home)
        self.arm.set_dof_position_targets(self.targets, self.index)
        self.tube.set_transforms(pose, self.index)
        self.tube.set_velocities(self.zero_tube, self.index)
        for prop_name, (prop, initial_pose, zero_velocity) in self.other_props.items():
            if layout is not None and prop_name in layout:
                initial_pose = initial_pose.clone()
                initial_pose[0, :2] = initial_pose.new_tensor(layout[prop_name][0])
                initial_pose[0, 3:] = initial_pose.new_tensor(
                    Rotation.from_euler("z", layout[prop_name][1]).as_quat()
                )
            prop.set_transforms(initial_pose, self.index)
            prop.set_velocities(zero_velocity, self.index)
        for _ in range(24):
            self.sim.step(render=False)
        self.name = name
        self.target = self.tube if name == "ointment_tube" else self.other_props[name][0]
        self.tick = 0
        self.frames = []

    def hold(self, goal, steps, *, settling=False):
        start = self.targets[0, self.order].cpu().numpy().copy()
        stable_steps = 0
        for step in range(1, steps + 1):
            if not self.app.is_running():
                raise KeyboardInterrupt
            fraction = step / steps
            blend = fraction**2 * (3 - 2 * fraction)
            target = start + (goal - start) * blend
            self.targets[0, self.order] = self.targets.new_tensor(target)
            self.arm.set_dof_position_targets(self.targets, self.index)
            self.tick += 1
            record = bool(self.cameras) and self.tick % self.interval == 0
            self.sim.step(render=record)
            if record:
                frame = {"action": target.astype(np.float32), "observation.state": self.state()}
                for name, camera in self.cameras.items():
                    camera.update(self.interval / PHYSICS_FPS, force_recompute=True)
                    frame[f"observation.images.{name}"] = camera.data.output["rgb"][0, ..., :3].cpu().numpy().copy()
                self.frames.append(frame)
            if settling:
                velocity = self.target.get_velocities()[0].cpu().numpy()
                pose = self.target_pose()
                if self.name == "ointment_tube":
                    inside = in_tray(pose, velocity)
                else:
                    radius = OBJECTS[self.name][1]
                    inside = (
                        np.all(np.abs(pose[:2] - TRAY_CENTER) + radius <= [0.078, 0.053])
                        and 0.749 <= pose[2] <= 0.768 and tube_axis(pose)[2] > 0.9
                        and np.linalg.norm(velocity[:3]) < 0.025
                        and np.linalg.norm(velocity[3:]) < 0.3
                    )
                stable_steps = stable_steps + 1 if inside else 0
        return stable_steps >= PHYSICS_FPS // 3

    def attempt(self, name, layout=None, retry=0):
        self.reset(name, layout)
        if name != "ointment_tube":
            return self.attempt_bottle(name, retry)
        pose = self.target_pose()
        center = pose[:3] + tube_axis(pose) * 0.069
        closing = np.cross(tube_axis(pose), [0, 0, 1])
        closing /= np.linalg.norm(closing)
        if closing[0] < 0:
            closing *= -1
        # The USD tool frame lies close to the fixed finger. Leave room for the tube
        # on the moving-jaw side as the open gripper descends.
        opened = self.open_angle
        if layout is not None:
            if retry % 2:
                closing *= -1
            opened = np.deg2rad((32, 32, 26, 26, 42, 42)[retry % 6])
        center -= 0.016 * closing

        current = self.state()
        above = self.kinematics.solve(center + [0, 0, 0.063], closing, current)
        grasp = self.kinematics.solve(center + [0, 0, -0.003], closing, above)
        tray = self.kinematics.solve([*TRAY_CENTER, 0.825], np.array([0, 1, 0]), above)
        self.hold(np.r_[above, opened], 85)
        self.hold(np.r_[grasp, opened], 55)
        self.hold(np.r_[grasp, self.close_angle], 60)
        closed_angle = np.rad2deg(self.state()[-1])
        self.hold(np.r_[above, self.close_angle], 65)
        if self.tube_pose()[2] < pose[2] + 0.028:
            raise AttemptFailed(f"tube did not lift with the gripper (jaw {closed_angle:.1f}°)")
        self.hold(np.r_[tray, self.close_angle], 90)
        self.hold(np.r_[tray, self.open_angle], 25)
        if not self.hold(np.r_[tray, self.open_angle], 72, settling=True):
            raise AttemptFailed(f"tube did not settle inside the tray (pose {self.tube_pose()[:3].round(3)})")
        return self.frames


    def attempt_bottle(self, name, retry, tilt=0):
        _, radius, height = OBJECTS[name]
        pose = self.target_pose()
        angle = np.deg2rad(tilt)
        # Tilt in the arm's reach plane, about world X. The finger closing
        # axis rotates with the tool and remains orthogonal to its up axis.
        tool_up = np.array([0.0, np.sin(angle), np.cos(angle)])
        closing = np.array([0.0, np.cos(angle), -np.sin(angle)])

        def grip_point():
            center = self.target_pose()[:3]
            center[2] += height + (0.0, 0.004, -0.004)[retry % 3]
            return center - radius * closing

        opened = np.deg2rad(42 if name == "medicine_bottle" else 34)
        above = self.kinematics.solve(grip_point() + 0.070 * tool_up, closing, self.state(), tool_up)
        self.hold(np.r_[above, opened], 85)
        grasp = self.kinematics.solve(grip_point(), closing, above, tool_up)
        self.hold(np.r_[grasp, opened], 55)
        actual_up = self.kinematics.forward(self.state()[:5])[:3, 1]
        self.actual_tilt = float(np.rad2deg(np.arctan2(actual_up[1], actual_up[2])))
        if tilt and abs(self.actual_tilt - tilt) > 9:
            raise AttemptFailed(f"requested tilt not reached (actual {self.actual_tilt:.1f}°)")
        self.hold(np.r_[grasp, self.close_angle], 60)
        raised = self.kinematics.solve(grip_point() + [0, 0, 0.033], closing, grasp, tool_up)
        self.hold(np.r_[raised, self.close_angle], 50)
        if self.target_pose()[2] < pose[2] + 0.022:
            raise AttemptFailed(f"grasp failed (jaw {np.rad2deg(self.state()[-1]):.1f}°)")
        self.hold(np.r_[above, self.close_angle], 42)
        release_xy = TRAY_CENTER - radius * closing[:2]
        carry = self.kinematics.solve([*release_xy, 0.88], closing, above, tool_up)
        self.hold(np.r_[carry, self.close_angle], 85)
        if self.target_pose()[2] < 0.79:
            raise AttemptFailed("dropped during transport")
        release = self.kinematics.solve([*release_xy, 0.754 + height + 0.008], closing, carry, tool_up)
        self.hold(np.r_[release, self.close_angle], 55)
        self.hold(np.r_[release, opened], 28)
        if not self.hold(np.r_[carry, opened], 72, settling=True):
            raise AttemptFailed(f"placement failed (pose {self.target_pose()[:3].round(3)})")
        return self.frames


def add_options(parser):
    parser.add_argument("--spool", required=True, type=Path)
    parser.add_argument("--episodes", type=int, default=1)
    parser.add_argument("--layouts", type=int, default=0, help="Matched groups with one episode per object")
    parser.add_argument("--benchmark-grasps", type=int, default=0, metavar="LAYOUTS",
                        help="Compare vertical and tilted bottle grasps across matched layouts")
    parser.add_argument("--max-attempts", type=int, default=30)
    parser.add_argument("--record-fps", type=int, default=5)
    parser.add_argument("--seed", type=int, default=42)


def configure_grasp_physics(stage):
    from pxr import PhysxSchema, Usd, UsdPhysics

    robot = stage.GetPrimAtPath("/World/SO101_Right")
    for prim in Usd.PrimRange(robot):
        if prim.IsA(UsdPhysics.RevoluteJoint) and prim.GetName() in JOINTS:
            drive = UsdPhysics.DriveAPI.Get(prim, "angular")
            stiffness = drive.GetStiffnessAttr()
            stiffness.Set(stiffness.Get() * (3 if prim.GetName() == "gripper" else 4))
            drive.GetMaxForceAttr().Set(0.8 if prim.GetName() == "gripper" else 5.0)

    hand_paths = ("/World/SO101_Right/gripper", "/World/SO101_Right/moving_jaw_so101_v1")
    for path in (*hand_paths, "/World/Table", *(f"/World/{name}" for name in OBJECTS)):
        parent = stage.GetPrimAtPath(path)
        if not parent:
            continue
        for prim in Usd.PrimRange(parent):
            if prim.IsInstance() and "/collisions/" in str(prim.GetPath()):
                prim.SetInstanceable(False)
        for prim in Usd.PrimRange(parent):
            if prim.HasAPI(UsdPhysics.CollisionAPI):
                collision = PhysxSchema.PhysxCollisionAPI.Apply(prim)
                collision.CreateContactOffsetAttr(0.002)


def benchmark_grasps(collector, args):
    tilts = (0, -10, -20, -30)
    names = tuple(name for name in OBJECTS if name != "ointment_tube")
    layouts = [collector.layout() for _ in range(args.benchmark_grasps)]
    successes = Counter()
    with (args.spool / "grasp_trials.jsonl").open("w", encoding="utf-8") as stream:
        for index, layout in enumerate(layouts):
            for name in names:
                for tilt in collector.rng.permutation(tilts).tolist():
                    collector.reset(name, layout)
                    collector.actual_tilt = None
                    failure = None
                    try:
                        collector.attempt_bottle(name, retry=0, tilt=tilt)
                    except AttemptFailed as error:
                        failure = str(error)
                    if failure is None:
                        successes[name, tilt] += 1
                    stream.write(json.dumps({
                        "layout": index, "object": name, "requested_tilt_deg": tilt,
                        "actual_tilt_deg": collector.actual_tilt, "success": failure is None, "failure": failure,
                    }) + "\n")
                    stream.flush()
            print(f"Benchmarked {index + 1}/{len(layouts)} matched layouts", flush=True)
    for name in names:
        print(name, {tilt: successes[name, tilt] for tilt in tilts}, flush=True)


def collect(args, app, sim, stage, arm_path, cameras, props):
    if args.benchmark_grasps:
        if args.benchmark_grasps < 0:
            raise ValueError("Benchmark layout count must be positive")
        args.spool.mkdir(parents=True, exist_ok=False)
        collector = Collector(args, app, sim, stage, arm_path, cameras, props)
        benchmark_grasps(collector, args)
        return
    total = 4 * args.layouts if args.layouts else args.episodes
    if args.layouts < 0 or total < 1 or args.max_attempts < total:
        raise ValueError("Require a positive episode count no greater than max-attempts")
    if not 1 <= args.record_fps <= 30 or PHYSICS_FPS % args.record_fps:
        raise ValueError("record-fps must divide 60 and be between 1 and 30")
    args.spool.mkdir(parents=True, exist_ok=False)
    collector = Collector(args, app, sim, stage, arm_path, cameras, props)
    saved = attempted = group = 0
    names = tuple(OBJECTS) if args.layouts else ("ointment_tube",)
    while saved < total and attempted < args.max_attempts:
        layout = collector.layout() if args.layouts else None
        staged = []
        for name in names:
            limit = min(6 if layout is not None else args.max_attempts, args.max_attempts - attempted)
            for retry in range(limit):
                attempted += 1
                try:
                    frames = collector.attempt(name, layout, retry)
                except AttemptFailed as error:
                    print(f"Attempt {attempted}, layout {group}, {name}: discarded ({error})", flush=True)
                    continue
                arrays = {key: np.stack([frame[key] for frame in frames]) for key in frames[0]}
                path = args.spool / f"episode_{saved + len(staged):06d}.npz"
                np.savez(path, task=object_task(name), **arrays)
                staged.append(path)
                print(f"Attempt {attempted}, layout {group}, {name}: passed ({len(frames)} frames)", flush=True)
                break
            else:
                break
        if len(staged) == len(names):
            if layout is not None:
                with (args.spool / "layouts.jsonl").open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps({
                        "layout": group,
                        "first_episode": saved,
                        "objects": {name: {"xy": point.tolist(), "yaw": yaw} for name, (point, yaw) in layout.items()},
                    }) + "\n")
            saved += len(staged)
            print(f"Kept {saved}/{total} episodes across complete layouts", flush=True)
        else:
            for path in staged:
                path.unlink()
            print(f"Layout {group}: discarded incomplete group", flush=True)
        group += 1
    if saved != total:
        raise RuntimeError(f"Collected {saved}/{total} successes in {attempted} attempts")
    (args.spool / "complete").touch()


def write_dataset(argv):
    from leader_controller.episode_writer import EpisodeWriter

    parser = argparse.ArgumentParser(description="Write successful attempts to LeRobot.")
    parser.add_argument("--spool", required=True, type=Path)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--record-fps", required=True, type=int)
    args = parser.parse_args(argv)
    paths = sorted(args.spool.glob("episode_*.npz"))
    if not paths:
        parser.error("No successful episodes found")
    if args.root.exists():
        parser.error("LeRobot output must be a new directory")
    writer = EpisodeWriter(args.root, "local/isaaclab_so101_right_auto", args.record_fps, TASK)
    try:
        for path in paths:
            with np.load(path, allow_pickle=False) as arrays:
                writer.task = str(arrays["task"].item()) if "task" in arrays else TASK
                columns = {key: arrays[key] for key in arrays.files if key != "task"}
            for index in range(len(columns["action"])):
                writer.add({key: value[index] for key, value in columns.items()})
            writer.save()
    finally:
        writer.close()
    manifest = args.spool / "layouts.jsonl"
    if manifest.is_file():
        (args.root / "meta/layouts.jsonl").write_bytes(manifest.read_bytes())


if __name__ == "__main__":
    import sys

    if sys.argv[1:2] == ["write-dataset"]:
        write_dataset(sys.argv[2:])
    else:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from simulation.vla_scene import main

        main(add_options, collect, configure_grasp_physics)
