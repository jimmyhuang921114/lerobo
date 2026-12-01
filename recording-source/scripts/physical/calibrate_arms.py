"""Interactively calibrate SO-101 arms selected by persistent USB identity."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


def serial_devices():
    return {p for p in Path("/dev/serial/by-id").glob("*") if p.is_char_device()}


def matches_identifier(device, identifier):
    return bool(identifier) and (
        device.name == identifier
        or device.name.partition("-if")[0].endswith("_" + identifier)
    )


def configured_pair_present(devices, identifiers):
    matches = [{device for device in devices if matches_identifier(device, identifier)}
               for identifier in identifiers]
    return len(matches) == 2 and all(len(group) == 1 for group in matches) and matches[0] != matches[1]


def identify_arm(role, identifier, configured_identifiers):
    label = "Leader（手動操作的主臂）" if role == "leader" else "Follower（跟隨動作的手臂）"
    before = serial_devices()
    if not before:
        raise ValueError("找不到 USB 串列裝置。請先接上手臂，再重新執行。")
    print("目前連接的 USB 串列裝置：")
    for index, device in enumerate(sorted(before), 1):
        print(f"  {index}. {device.name} → {device.resolve()}")
    verify_previous = configured_pair_present(before, configured_identifiers)
    if not verify_previous:
        print("目前未同時偵測到設定中的兩個 USB 序號，將以這次拔除的裝置辨識手臂。")
    input(f"請只拔除 {label} 的 USB 線，拔完後按 Enter：")
    after = serial_devices()
    removed = before - after
    if len(removed) != 1 or after - before:
        raise ValueError("無法唯一辨識。請接回原來的裝置，重新執行，並只拔一條 USB 線。")
    device = removed.pop()
    print(f"拔除的裝置是 {device.name}")
    if verify_previous and not matches_identifier(device, identifier):
        raise ValueError(f"此裝置與 {label} 的設定 {identifier} 不符。請接回 USB，確認拔的是指定手臂；若設定有誤，請更新對應的 USB ID。")
    while True:
        input(f"已辨識 {label}。請插回同一條 USB 線，插好後按 Enter：")
        if device in serial_devices():
            return device
        print(f"尚未偵測到 {device.name}。可按 Ctrl+C 離開。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", nargs="?", choices=("leader", "follower", "both"), default="both")
    for role in ("leader", "follower"):
        parser.add_argument(f"--{role}-usb-id", help="USB serial number or full by-id basename")
    args = parser.parse_args()
    roles = ("leader", "follower") if args.role == "both" else (args.role,)
    directory = Path("/dev/serial/by-id")
    devices = {}
    identifiers = {}
    for role in ("leader", "follower"):
        identifier = getattr(args, f"{role}_usb_id")
        if identifier is None:
            configured = Path(os.environ.get(f"{role.upper()}_PORT", ""))
            identifier = configured.name if configured.parent == directory else None
        identifiers[role] = identifier
    for role in roles:
        try:
            devices[role] = identify_arm(role, identifiers[role], tuple(identifiers.values()))
        except ValueError as error:
            parser.error(str(error))
        except (EOFError, KeyboardInterrupt):
            raise SystemExit("已取消 USB 辨識。") from None
    if len({p.resolve() for p in devices.values()}) != len(devices):
        parser.error("Leader and follower resolve to the same device")
    for role, device in devices.items():
        group = "teleop" if role == "leader" else "robot"
        print(f"現在開始校正 {role.title()}，USB 裝置為 {device.name}。請依終端提示操作。", flush=True)
        subprocess.run([
            sys.executable, "-m", "lerobot.scripts.lerobot_calibrate",
            f"--{group}.type=so101_{role}", f"--{group}.port={device}",
            f"--{group}.id={os.environ[role.upper() + '_ID']}",
            f"--{group}.calibration_dir={os.environ[role.upper() + '_CALIBRATION_DIR']}",
        ], check=True)
        path = Path(os.environ[role.upper() + "_CALIBRATION_DIR"]) / (os.environ[role.upper() + "_ID"] + ".json")
        data = json.loads(path.read_text())
        print(f"{role} 校正結果（編碼器 ticks）：{path}")
        for joint, values in data.items():
            lo, hi = values["range_min"], values["range_max"]
            status = "範圍順序正常" if 0 <= lo < hi <= 4095 else "請檢查端點"
            print(f"{joint:15} {lo:4} → {hi:4}  跨距 {hi-lo:4}  offset {values['homing_offset']:5}  {status}")


if __name__ == "__main__":
    main()
