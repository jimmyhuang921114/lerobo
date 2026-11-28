"""Launch the VLA tabletop with two SO-101 arms, ROS 2 topics, props, and virtual RGB cameras."""

import argparse
import math
import os
import random
import sys
import sysconfig
from pathlib import Path

from isaaclab.app import AppLauncher


def parse_args(configure_parser=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--so101-usd",
        default=os.environ.get(
            "SO101_USD", "Robots/RobotStudio/so101_new_calib/so101_new_calib.usd"
        ),
        help="SO-101 USD path or asset-server URI.",
    )
    parser.add_argument(
        "--right-arm-damping-scale",
        type=float,
        default=20.0,
        help="Damping multiplier for the right shoulder_lift and elbow_flex drives (1 keeps the USD values).",
    )
    parser.add_argument(
        "--right-wrist-gripper-damping-scale",
        type=float,
        default=100.0,
        help="Damping multiplier for the right wrist_flex, wrist_roll and gripper drives (1 keeps the USD values).",
    )
    AppLauncher.add_app_launcher_args(parser)
    if configure_parser is not None:
        configure_parser(parser)
    args = parser.parse_args()
    for scale in (args.right_arm_damping_scale, args.right_wrist_gripper_damping_scale):
        if not math.isfinite(scale) or scale <= 0:
            parser.error("Right-arm damping multipliers must be positive and finite")
    return args


def tune_right_arm_damping(stage, arm_scale, wrist_gripper_scale):
    """Adjust right-arm position drives with measured overshoot or jitter."""
    from pxr import Usd, UsdPhysics

    right_arm = stage.GetPrimAtPath("/World/SO101_Right")
    scales = {
        "shoulder_lift": arm_scale,
        "elbow_flex": arm_scale,
        "wrist_flex": wrist_gripper_scale,
        "wrist_roll": wrist_gripper_scale,
        "gripper": wrist_gripper_scale,
    }
    for prim in Usd.PrimRange(right_arm):
        if prim.GetName() not in scales or not prim.IsA(UsdPhysics.RevoluteJoint):
            continue
        drive = UsdPhysics.DriveAPI.Get(prim, "angular")
        if not drive:
            continue
        damping = drive.GetDampingAttr()
        original = damping.Get()
        scale = scales[prim.GetName()]
        damping.Set(original * scale)
        print(f"Right {prim.GetName()} damping: {original:.6g} -> {original * scale:.6g}", flush=True)


def add_arm_ros_graph(og, usdrt, graph_path, prim_path, arm_name):
    """Publish an arm's joint state and route JointState commands to its articulation."""
    names = {
        "left": ("/vla/left/joint_states", "/vla/left/joint_commands"),
        "right": ("/vla/right/joint_states", "/vla/right/joint_commands"),
    }
    state_topic, command_topic = names[arm_name]
    og.Controller.edit(
        {"graph_path": graph_path, "evaluator_name": "execution"},
        {
            og.Controller.Keys.CREATE_NODES: [
                ("OnPlaybackTick", "omni.graph.action.OnPlaybackTick"),
                ("ReadSimTime", "isaacsim.core.nodes.IsaacReadSimulationTime"),
                ("PublishJointState", "isaacsim.ros2.bridge.ROS2PublishJointState"),
                ("SubscribeJointState", "isaacsim.ros2.bridge.ROS2SubscribeJointState"),
                ("ArticulationController", "isaacsim.core.nodes.IsaacArticulationController"),
            ],
            og.Controller.Keys.SET_VALUES: [
                ("PublishJointState.inputs:targetPrim", [usdrt.Sdf.Path(prim_path)]),
                ("PublishJointState.inputs:topicName", state_topic),
                ("SubscribeJointState.inputs:topicName", command_topic),
                ("ArticulationController.inputs:robotPath", prim_path),
            ],
            og.Controller.Keys.CONNECT: [
                ("OnPlaybackTick.outputs:tick", "PublishJointState.inputs:execIn"),
                ("OnPlaybackTick.outputs:tick", "SubscribeJointState.inputs:execIn"),
                ("SubscribeJointState.outputs:execOut", "ArticulationController.inputs:execIn"),
                ("ReadSimTime.outputs:simulationTime", "PublishJointState.inputs:timeStamp"),
                ("SubscribeJointState.outputs:jointNames", "ArticulationController.inputs:jointNames"),
                (
                    "SubscribeJointState.outputs:positionCommand",
                    "ArticulationController.inputs:positionCommand",
                ),
                (
                    "SubscribeJointState.outputs:velocityCommand",
                    "ArticulationController.inputs:velocityCommand",
                ),
                (
                    "SubscribeJointState.outputs:effortCommand",
                    "ArticulationController.inputs:effortCommand",
                ),
            ],
        },
    )


def add_camera_ros_graph(og, graph_path, render_product_path, image_topic, info_topic, frame_id):
    """Publish RGB images and intrinsics for an existing render product."""
    og.Controller.edit(
        {"graph_path": graph_path, "evaluator_name": "execution"},
        {
            og.Controller.Keys.CREATE_NODES: [
                ("OnPlaybackTick", "omni.graph.action.OnPlaybackTick"),
                ("CameraPublisher", "isaacsim.ros2.bridge.ROS2CameraHelper"),
                ("CameraInfoPublisher", "isaacsim.ros2.bridge.ROS2CameraInfoHelper"),
            ],
            og.Controller.Keys.SET_VALUES: [
                ("CameraPublisher.inputs:renderProductPath", render_product_path),
                ("CameraPublisher.inputs:topicName", image_topic),
                ("CameraPublisher.inputs:frameId", frame_id),
                ("CameraPublisher.inputs:type", "rgb"),
                ("CameraPublisher.inputs:frameSkipCount", 1),
                ("CameraInfoPublisher.inputs:renderProductPath", render_product_path),
                ("CameraInfoPublisher.inputs:topicName", info_topic),
                ("CameraInfoPublisher.inputs:frameId", frame_id),
                ("CameraInfoPublisher.inputs:frameSkipCount", 1),
            ],
            og.Controller.Keys.CONNECT: [
                ("OnPlaybackTick.outputs:tick", "CameraPublisher.inputs:execIn"),
                ("OnPlaybackTick.outputs:tick", "CameraInfoPublisher.inputs:execIn"),
            ],
        },
    )


PHARMACY_RADII = {
    "ointment_tube": 0.072,
    "medicine_bottle": 0.018,
    "medicine_bottle_brown": 0.014,
    "eye_drop_bottle": 0.013,
}


def sample_pharmacy_layout(blockers, rng):
    """Sample nonoverlapping object centers in front of the right arm."""
    for _ in range(30):
        occupied = list(blockers)
        layout = {}
        for name, radius in PHARMACY_RADII.items():
            for _ in range(64):
                x = rng.uniform(0.24, 0.46)
                y = rng.uniform(-0.015, 0.07)
                if all(math.hypot(x - ox, y - oy) >= radius + other + 0.008 for ox, oy, other in occupied):
                    layout[name] = (x, y)
                    occupied.append((x, y, radius))
                    break
            else:
                break
        else:
            return layout
    raise RuntimeError("Could not sample a clear layout for the pharmacy props.")


def create_scene_reset_service(sim, articulation_path, object_paths):
    """Capture initial PhysX state and expose reset on the simulation thread."""
    import torch
    from isaacsim.core.simulation_manager import SimulationManager

    import rclpy
    from std_srvs.srv import Trigger

    def physics_views():
        view = SimulationManager.get_physics_sim_view()
        arm = view.create_articulation_view(articulation_path)
        objects = [view.create_rigid_body_view(path) for path in object_paths]
        if arm.count != 1 or any(obj.count != 1 for obj in objects):
            raise RuntimeError("Could not resolve the right arm and tabletop props for reset.")
        return arm, objects

    arm, objects = physics_views()

    positions = arm.get_dof_positions().clone()
    joint_zeros = torch.zeros_like(positions)
    index = torch.zeros(1, dtype=torch.int32, device=positions.device)
    object_poses = [obj.get_transforms().clone() for obj in objects]
    object_zeros = [torch.zeros_like(obj.get_velocities()) for obj in objects]
    names = [path.rsplit("/", 1)[-1] for path in object_paths]
    rng = random.Random()
    # Cubes retain their initial positions. The sampling zone also clears the tray's y=-0.10 back edge.
    blockers = [
        (*pose[0, :2].tolist(), math.hypot(0.0225, 0.0225))
        for name, pose in zip(names, object_poses, strict=True)
        if name.startswith("Cube_")
    ]

    def reset(response, *, randomize=False):
        try:
            poses = object_poses
            if randomize:
                layout = sample_pharmacy_layout(blockers, rng)
                poses = [pose.clone() for pose in object_poses]
                for name, pose in zip(names, poses, strict=True):
                    if name not in layout:
                        continue
                    x, y = layout[name]
                    if name == "ointment_tube":
                        yaw = rng.uniform(-math.pi / 5, math.pi / 5)
                        # The tube's origin is at the crimp, 69 mm from its center.
                        x -= 0.069 * math.sin(yaw)
                        y += 0.069 * math.cos(yaw)
                        half = yaw / 2
                        qx, qy, qz, qw = pose[0, 3:].tolist()
                        c, s = math.cos(half), math.sin(half)
                        pose[0, 3:] = pose.new_tensor([
                            c * qx - s * qy, c * qy + s * qx, c * qz + s * qw, c * qw - s * qz
                        ])
                    pose[0, :2] = pose.new_tensor([x, y])
            if sim.is_stopped():
                sim.reset()
            current_arm, current_objects = physics_views()
            current_arm.set_dof_positions(positions, index)
            current_arm.set_dof_velocities(joint_zeros, index)
            current_arm.set_dof_position_targets(positions, index)
            current_arm.set_dof_velocity_targets(joint_zeros, index)
            for obj, pose, velocity in zip(current_objects, poses, object_zeros, strict=True):
                obj.set_transforms(pose, index)
                obj.set_velocities(velocity, index)
            if not sim.is_playing():
                sim.play()
        except RuntimeError as error:
            response.message = str(error)
            return response
        response.success = True
        response.message = "Pharmacy props randomized in the right workspace." if randomize else (
            "Right arm and tabletop props reset."
        )
        return response

    context = rclpy.Context()
    rclpy.init(args=[], context=context)
    node = rclpy.create_node("vla_scene_reset", context=context)
    node.create_service(Trigger, "/vla/reset_scene", lambda _request, response: reset(response))
    node.create_service(
        Trigger, "/vla/reset_scene_random", lambda _request, response: reset(response, randomize=True)
    )
    executor = rclpy.executors.SingleThreadedExecutor(context=context)
    executor.add_node(node)
    return context, node, executor


def main(configure_parser=None, run_collection=None, prepare_collection=None):
    args = parse_args(configure_parser)
    # Isaac Sim's bundled ROS bindings match its Python version.
    bridge = Path(sysconfig.get_path("purelib")) / "isaacsim" / "exts" / "isaacsim.ros2.bridge"
    ros_python = bridge / os.environ.get("ROS_DISTRO", "humble") / "rclpy"
    if ros_python.is_dir():
        sys.path.insert(0, str(ros_python))
    app_launcher = AppLauncher(args)
    simulation_app = app_launcher.app

    # Import Isaac Sim modules only after AppLauncher has created the Kit app.
    import omni.kit.app
    import omni.usd
    import omni.timeline
    from isaacsim.core.utils.prims import create_prim
    import torch
    if run_collection is None:
        import omni.graph.core as og
        import usdrt
    import isaaclab.sim as sim_utils
    from isaaclab.sensors import Camera, CameraCfg
    from isaaclab.sim import SimulationCfg, SimulationContext
    from isaaclab.utils.assets import ISAAC_NUCLEUS_DIR
    from isaaclab.utils.math import create_rotation_matrix_from_view, quat_from_matrix
    from pxr import Usd, UsdPhysics

    print("Isaac Lab API imports complete.", flush=True)
    sim = SimulationContext(SimulationCfg(dt=1.0 / 60.0, device=args.device))
    print("Simulation context created.", flush=True)
    extension_manager = omni.kit.app.get_app().get_extension_manager()
    if run_collection is None and not extension_manager.is_extension_enabled("isaacsim.ros2.bridge"):
        extension_manager.set_extension_enabled_immediate("isaacsim.ros2.bridge", True)
    print("Isaac Sim started." if run_collection else "Isaac Sim and ROS 2 Bridge started.", flush=True)
    overview_eye = (0.98, -1.38, 1.62)
    overview_target = (0.09, -0.035, 0.80)
    sim.set_camera_view(eye=overview_eye, target=overview_target)

    ground_cfg = sim_utils.GroundPlaneCfg()
    ground_cfg.func("/World/Ground", ground_cfg)

    # Fixed tabletop: its top surface is at z=0.75 m.
    table_cfg = sim_utils.CuboidCfg(
        size=(1.4, 0.96, 0.06),
        rigid_props=sim_utils.RigidBodyPropertiesCfg(kinematic_enabled=True),
        collision_props=sim_utils.CollisionPropertiesCfg(),
        visual_material=sim_utils.PreviewSurfaceCfg(diffuse_color=(0.48, 0.31, 0.18)),
    )
    table_cfg.func("/World/Table", table_cfg, translation=(0.0, 0.0, 0.72))
    print("Ground and tabletop spawned.", flush=True)

    light_cfg = sim_utils.DomeLightCfg(intensity=2200.0, color=(0.8, 0.8, 0.8))
    light_cfg.func("/World/Light", light_cfg)

    # Four light dynamic cubes arranged in the shared arm workspace.
    cube_colors = [
        (0.95, 0.20, 0.16),
        (0.15, 0.45, 0.95),
        (0.98, 0.72, 0.12),
        (0.18, 0.72, 0.35),
    ]
    cube_positions = [(-0.18, 0.03), (0.0, 0.03), (0.18, 0.03), (0.0, 0.22)]
    for index, (color, (x, y)) in enumerate(zip(cube_colors, cube_positions), start=1):
        cube_cfg = sim_utils.CuboidCfg(
            size=(0.045, 0.045, 0.045),
            rigid_props=sim_utils.RigidBodyPropertiesCfg(),
            collision_props=sim_utils.CollisionPropertiesCfg(),
            visual_material=sim_utils.PreviewSurfaceCfg(diffuse_color=color),
        )
        cube_cfg.func(f"/World/Cube_{index}", cube_cfg, translation=(x, y, 0.7725))
    print("Four tabletop cubes spawned.", flush=True)

    asset_dir = Path(__file__).resolve().parents[2] / "assets"
    pharmacy_dir = asset_dir / "pharmacy"
    pharmacy_positions = (
        ("medicine_bottle", 0.24, 0.060),
        ("medicine_bottle_brown", 0.42, 0.035),
        ("eye_drop_bottle", 0.47, -0.025),
    )
    for name, x, y in pharmacy_positions:
        asset = sim_utils.UsdFileCfg(usd_path=str(pharmacy_dir / name / f"{name}.usda"))
        asset.func(f"/World/{name}", asset, translation=(x, y, 0.751))

    tube = sim_utils.UsdFileCfg(usd_path=str(pharmacy_dir / "ointment_tube" / "ointment_tube.usda"))
    # The origin is at the crimp. Center the tube in front of the right arm.
    quarter_turn_component = math.sqrt(0.5)
    tube.func(
        "/World/ointment_tube",
        tube,
        translation=(0.34, -0.06 + 0.138 / 2, 0.751 + 0.0215 / 2),
        orientation=(quarter_turn_component, quarter_turn_component, 0.0, 0.0),
    )
    print("Four textured pharmacy objects spawned.", flush=True)

    # Fixed shallow tray in front of the right arm, with its underside on the tabletop.
    tray_cfg = sim_utils.UsdFileCfg(
        usd_path=str(pharmacy_dir / "stainless_steel_tray" / "stainless_steel_tray.usda"),
    )
    tray_cfg.func("/World/StainlessSteelTray", tray_cfg, translation=(0.30, -0.155, 0.75))
    print("Stainless steel tray spawned.", flush=True)

    usd_path = args.so101_usd
    if not os.path.isabs(usd_path) and "://" not in usd_path:
        usd_path = f"{ISAAC_NUCLEUS_DIR}/{usd_path.lstrip('/')}"
    arm_cfg = sim_utils.UsdFileCfg(usd_path=usd_path, activate_contact_sensors=True)

    # Both bases are on the near side of the table, shoulder-to-shoulder, facing inward.
    facing_table = (0.0, 0.0, 0.0, 1.0)
    arm_cfg.func("/World/SO101_Left", arm_cfg, translation=(-0.30, -0.31, 0.75), orientation=facing_table)
    print("Left SO-101 spawned.", flush=True)
    arm_cfg.func("/World/SO101_Right", arm_cfg, translation=(0.30, -0.31, 0.75), orientation=facing_table)
    print("Right SO-101 spawned.", flush=True)

    # Third-person RGB camera, aimed at the shared tabletop workspace.
    eye = torch.tensor([overview_eye], dtype=torch.float32)
    target = torch.tensor([overview_target], dtype=torch.float32)
    view_rotation = create_rotation_matrix_from_view(eye, target, up_axis="Z")
    camera_rotation = quat_from_matrix(view_rotation.transpose(1, 2))[0].tolist()
    camera_cfg = CameraCfg(
        prim_path="/World/ThirdPersonCamera",
        update_period=1.0 / 30.0,
        height=720,
        width=1280,
        data_types=["rgb"],
        spawn=sim_utils.PinholeCameraCfg(
            focal_length=24.0,
            clipping_range=(0.1, 10.0),
        ),
        offset=CameraCfg.OffsetCfg(
            pos=tuple(eye[0].tolist()),
            rot=tuple(camera_rotation),
            convention="opengl",
        ),
    )
    print("Third-person camera configuration ready.", flush=True)
    if run_collection is None:
        camera = Camera(camera_cfg)
        print("Third-person camera prim spawned.", flush=True)

    stage = omni.usd.get_context().get_stage()
    tune_right_arm_damping(stage, args.right_arm_damping_scale, args.right_wrist_gripper_damping_scale)
    housing_material = sim_utils.PreviewSurfaceCfg(diffuse_color=(0.045, 0.052, 0.059), roughness=0.55)
    mount_material = sim_utils.PreviewSurfaceCfg(diffuse_color=(0.10, 0.11, 0.12), roughness=0.44, metallic=0.25)
    lens_material = sim_utils.PreviewSurfaceCfg(diffuse_color=(0.027, 0.064, 0.080), roughness=0.24)

    def add_mount_part(path, size, position):
        part = sim_utils.CuboidCfg(size=size, visual_material=mount_material)
        part.func(path, part, translation=position)

    def add_mount_tube(path, radius, length, axis, position):
        part = sim_utils.CylinderCfg(radius=radius, height=length, axis=axis, visual_material=mount_material)
        part.func(path, part, translation=position)

    def add_mounted_camera(path, camera_name, eye, target, up, housing_size, housing_depth, focal_length=13.0):
        # USD cameras look along local -Z and keep local +Y at the top of the image.
        backward = torch.nn.functional.normalize(torch.tensor(eye) - torch.tensor(target), dim=0)
        right = torch.nn.functional.normalize(torch.linalg.cross(torch.tensor(up), backward), dim=0)
        camera_up = torch.linalg.cross(backward, right)
        rotation = tuple(quat_from_matrix(torch.stack((right, camera_up, backward), dim=1)).tolist())
        create_prim(path, "Xform", translation=eye, orientation=rotation)

        # Layer a faceplate and small lens bezel behind the optical center.
        housing = sim_utils.CuboidCfg(size=housing_size, visual_material=housing_material)
        housing.func(f"{path}/Housing", housing, translation=(0.0, 0.0, housing_depth))
        face_depth = housing_depth - housing_size[2] / 2
        add_mount_part(f"{path}/Faceplate", (housing_size[0] - 0.003, housing_size[1] - 0.003, 0.002),
                       (0.0, 0.0, face_depth - 0.001))
        add_mount_tube(f"{path}/LensBezel", 0.009, face_depth - 0.003, "Z", (0.0, 0.0, face_depth / 2))
        lens = sim_utils.CylinderCfg(radius=0.0065, height=0.0015, visual_material=lens_material)
        lens.func(f"{path}/Lens", lens, translation=(0.0, 0.0, 0.002))

        return Camera(CameraCfg(
            prim_path=f"{path}/{camera_name}",
            update_period=1.0 / 30.0,
            height=480,
            width=640,
            data_types=["rgb"],
            spawn=sim_utils.PinholeCameraCfg(
                focal_length=focal_length,
                horizontal_aperture=20.955,
                clipping_range=(0.015, 10.0),
            ),
            offset=CameraCfg.OffsetCfg(convention="opengl"),
        ))

    wrist_mount = sim_utils.UsdFileCfg(
        usd_path=str(asset_dir / "so101_camera" / "hex_nut_wrist_mount.usdc"),
        visual_material=mount_material,
    )
    mounted_cameras = {}
    benchmark_grasps = bool(getattr(args, "benchmark_grasps", 0))
    for side in ("left", "right"):
        robot_path = f"/World/SO101_{side.title()}"
        robot = stage.GetPrimAtPath(robot_path)
        wrist_link = next(
            (
                UsdPhysics.Joint(prim).GetBody1Rel().GetTargets()[0]
                for prim in Usd.PrimRange(robot)
                if prim.GetName() == "wrist_roll"
                and prim.IsA(UsdPhysics.RevoluteJoint)
                and UsdPhysics.Joint(prim).GetBody1Rel().GetTargets()
            ),
            None,
        )
        if wrist_link is None or not stage.GetPrimAtPath(wrist_link).HasAPI(UsdPhysics.RigidBodyAPI):
            raise RuntimeError(f"Could not find the wrist_roll child link in {robot_path}")
        wrist_mount.func(f"{wrist_link}/CameraBracket", wrist_mount)
        if benchmark_grasps or (run_collection is not None and side == "left"):
            continue
        # Place the 32 mm module on the CAD mounting face and aim along its outward normal.
        mounted_cameras[f"{side}_wrist"] = add_mounted_camera(
            f"{wrist_link}/WristCamera",
            f"{side.title()}WristOptical",
            eye=(-0.0044, 0.07823, -0.06869),
            target=(-0.0044, 0.12050, -0.15932),
            up=(1.0, 0.0, 0.0),
            housing_size=(0.032, 0.032, 0.005),
            housing_depth=0.0135,
        )

    # Place the stand at the right rear corner. Equal horizontal distance and
    # elevation above the target give a 45-degree downward viewing angle.
    stand_path = "/World/TableCameraStand"
    create_prim(stand_path, "Xform")
    target = (0.32, -0.08, 0.79)
    eye = (0.64, 0.24, target[2] + math.hypot(0.32, 0.32))
    clamp_y = 0.485
    arm_z = eye[2] + 0.026
    add_mount_part(f"{stand_path}/ClampTop", (0.070, 0.073, 0.012), (eye[0], 0.461, 0.756))
    add_mount_part(f"{stand_path}/ClampBack", (0.070, 0.012, 0.078), (eye[0], 0.491, 0.720))
    add_mount_part(f"{stand_path}/ClampBottom", (0.063, 0.056, 0.010), (eye[0], 0.466, 0.685))
    add_mount_tube(f"{stand_path}/Post", 0.011, arm_z - 0.762, "Z", (eye[0], clamp_y, (arm_z + 0.762) / 2))
    add_mount_tube(f"{stand_path}/Boom", 0.009, clamp_y - eye[1], "Y", (eye[0], (clamp_y + eye[1]) / 2, arm_z))
    add_mount_tube(f"{stand_path}/Elbow", 0.015, 0.030, "Z", (eye[0], clamp_y, arm_z))
    add_mount_tube(f"{stand_path}/CameraJoint", 0.012, 0.023, "Z", (eye[0], eye[1], arm_z - 0.005))
    if not benchmark_grasps:
        mounted_cameras["table"] = add_mounted_camera(
            f"{stand_path}/TableCamera",
            "TableOptical",
            eye=eye,
            target=target,
            up=(0.0, 0.0, 1.0),
            housing_size=(0.046, 0.030, 0.021),
            housing_depth=0.0185,
            focal_length=19.0,
        )

    print("VLA geometry and SO-101 models loaded; initializing physics and camera.", flush=True)
    if prepare_collection is not None:
        prepare_collection(stage)
    sim.reset()
    print("Physics and camera initialized.", flush=True)

    def articulation_root(instance_path):
        candidates = (instance_path, f"{instance_path}/base")
        for candidate in candidates:
            prim = stage.GetPrimAtPath(candidate)
            if prim and prim.HasAPI(UsdPhysics.ArticulationRootAPI):
                return str(prim.GetPath())
        instance_prefix = instance_path + "/"
        for prim in stage.Traverse():
            prim_path = str(prim.GetPath())
            if prim_path.startswith(instance_prefix) and prim.HasAPI(UsdPhysics.ArticulationRootAPI):
                return prim_path
        raise RuntimeError(f"No articulation root found inside {instance_path}")

    left_root = articulation_root("/World/SO101_Left")
    right_root = articulation_root("/World/SO101_Right")
    props = [f"/World/Cube_{index}" for index in range(1, 5)]
    props.extend(f"/World/{name}" for name in ("medicine_bottle", "medicine_bottle_brown", "eye_drop_bottle", "ointment_tube"))
    if run_collection is not None:
        import threading
        import traceback

        completed = False
        try:
            run_collection(args, simulation_app, sim, stage, right_root, mounted_cameras, props)
            completed = True
        except BaseException:
            traceback.print_exc()
            raise
        finally:
            def stop_worker():
                # The collector has already closed its episode files. Kit can stall on
                # headless render teardown, so bound how long this dedicated worker waits.
                print("Isaac Sim teardown timed out. Closing the automatic worker.", file=sys.stderr, flush=True)
                os._exit(0 if completed else 1)

            watchdog = threading.Timer(10, stop_worker)
            watchdog.daemon = True
            watchdog.start()
            try:
                mounted_cameras.clear()
                sim.stop()
                sim.clear_all_callbacks()
                sim.clear_instance()
                simulation_app.close(wait_for_replicator=False)
            finally:
                watchdog.cancel()
        return
    print(f"SO-101 articulation roots: left={left_root}, right={right_root}", flush=True)
    add_arm_ros_graph(og, usdrt, "/VLA_LeftGraph", left_root, "left")
    add_arm_ros_graph(og, usdrt, "/VLA_RightGraph", right_root, "right")

    add_camera_ros_graph(
        og, "/VLA_CameraGraph", camera.render_product_paths[0],
        "/vla/camera", "/vla/camera_info", "vla_third_person_camera",
    )
    for name, sensor in mounted_cameras.items():
        topic = f"/vla/{name.replace('_', '/')}"
        add_camera_ros_graph(
            og, f"/VLA_{name}_CameraGraph", sensor.render_product_paths[0],
            f"{topic}/image_raw", f"{topic}/camera_info", f"vla_{name}_optical_frame",
        )

    reset_context, reset_node, reset_executor = create_scene_reset_service(sim, right_root, props)
    # ROS 2 graph nodes execute on playback ticks; start the simulation automatically.
    omni.timeline.get_timeline_interface().play()
    print("VLA ready: two SO-101 arms, eight movable tabletop objects, a fixed tray, four RGB cameras, and ROS 2 graphs.", flush=True)
    print("ROS topics: /vla/{left,right}/joint_states and /vla/{left,right}/joint_commands", flush=True)
    print("Camera topics: /vla/camera and /vla/{left/wrist,right/wrist,table}/image_raw", flush=True)
    try:
        while simulation_app.is_running():
            reset_executor.spin_once(timeout_sec=0)
            if sim.is_playing():
                sim.step()
            else:
                # step() blocks while paused, so keep both the UI and reset service responsive.
                sim.render()
    finally:
        reset_executor.shutdown()
        reset_node.destroy_node()
        reset_context.try_shutdown()
        simulation_app.close()


if __name__ == "__main__":
    main()
