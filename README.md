# VLA tabletop workspace

Isaac Lab tabletop scene with two LeRobot SO-101 arms, four movable colored cubes, four movable pharmacy objects, a fixed stainless steel tray, wrist and tabletop RGB cameras, a third-person camera, and ROS 2 joint command/state topics.

The pharmacy objects use the supplied USD models, textures, convex collision shapes and masses. The bottles stand upright and the ointment tube rests on its side. The pharmacy materials have static friction 0.6, dynamic friction 0.5 and restitution 0. The tabletop uses the scene defaults of 0.5, 0.5 and 0 respectively.

各腳本的用途與啟動方式見 [scripts 目錄說明](scripts/README.md)。

## 選擇實體或模擬遙控

執行 `bash scripts/control_real.sh` 控制實體 Follower，或執行 `bash scripts/control_sim.sh` 啟動 Isaac Sim 並遙控虛擬手臂。切換前按 Ctrl+C 釋放 Leader。

單獨校正可執行 `bash scripts/calibrate_leader.sh` 或 `bash scripts/calibrate_follower.sh`，再依終端提示操作。

校正與控制共用 `configs/recording.env` 的 `LEADER_USB_ID` 和 `FOLLOWER_USB_ID`。執行 `bash scripts/control.sh calibrate` 校正兩臂，`real` 啟動雙臂，`receive` 單獨開啟實體接收端，`send` 單獨開啟實體發送端。

## 自動採集右臂示範

從 IsaacLab repository 根目錄執行。自動採集會另外啟動一個 headless Isaac Sim，使用模擬右臂抓取藥膏並放入托盤。達到指定成功筆數後，會寫出 LeRobot v3 資料集並轉成 GR00T 格式。

```bash
bash workspace/VLA/scripts/collection/run_auto_collection.sh ointment_auto \
  --episodes 3 --max-attempts 50 --seed 42
```

- LeRobot 輸出在 `workspace/VLA/datasets/ointment_auto/`，GR00T 輸出在 `workspace/VLA/datasets/vla_exports/GR00T/ointment_auto/`。
- 使用腕部和桌面相機，預設以 5 FPS 紀錄。可以在指令前加 `VLA_RECORD_FPS=10`。
- `--max-attempts` 設定重試上限。若未達成功筆數，腳本會顯示暫存目錄並以失敗結束。
- 可以加 `--so101-usd /absolute/path/to/so101_new_calib.usd` 使用本機模型。

四類物件先導採集使用 `--layouts`。每一組將四個物件擺在同一個配置，分別以四種提示詞採集。10 組完成後會得到 40 段示範，配置記錄保存在 LeRobot 的 `meta/layouts.jsonl`。再次執行時使用新的輸出名稱。

```bash
bash workspace/VLA/scripts/collection/run_auto_collection.sh pharmacy_four_pilot \
  --layouts 10 --max-attempts 160 --seed 42
```

## 手動操作與錄製

以下主機指令都從 **IsaacLab repository 根目錄**執行。兩個終端機使用同一個 `ROS_DOMAIN_ID`。先停止其他正在讀取 Leader 串列埠的程式，確認校正檔位於 `workspace/VLA/calibration/teleoperators/so_leader/my_so101_leader.json`。

第一次使用或 Dockerfile 有更新時，先建置映像。

```bash
bash workspace/VLA/docker/build.sh
```

### 終端機 1 開啟模擬場景

```bash
ROS_DOMAIN_ID=65 bash workspace/VLA/scripts/simulation/start_vla.sh
```

預設使用 Isaac Sim 5.0 資產庫中的 `Robots/RobotStudio/so101_new_calib/so101_new_calib.usd`。如果要用相容的本機模型，可加上 `--so101-usd /absolute/path/to/so101_new_calib.usd`。肩肘和腕部的阻尼倍率可分別用 `--right-arm-damping-scale` 與 `--right-wrist-gripper-damping-scale` 調整。

### 終端機 2 啟動右臂控制與錄製

Isaac Sim 場景載入後，在第二個終端機啟動錄製工具。

```bash
ROS_DOMAIN_ID=65 bash workspace/VLA/docker/run.sh bash -c '
  source /workspace/configs/recording.env &&
  cd /workspace/src/leader_controller &&
  python3 -m leader_controller.record_isaaclab dashboard \
    --port "$LEADER_PORT" \
    --calibration /workspace/calibration/teleoperators/so_leader/my_so101_leader.json \
    --root "/workspace/datasets/right_$(date +%Y%m%d_%H%M%S)" \
    --task "Pick up the ointment tube and place it in the stainless steel tray." \
    --control-fps 30 \
    --record-fps 30 \
    --ui-port 8766
'
```

看到終端機印出網址後，在本機瀏覽器開啟 [右臂錄製介面](http://127.0.0.1:8766/)。啟動後自動錄第一段。需要查看右腕和桌面影像時，可加上 --preview。快捷鍵在瀏覽器頁面取得焦點時生效。

| 按鈕／快捷鍵 | 用途 |
| --- | --- |
| `Space` | 開始錄製，再按一次停止並等待確認。 |
| `Y` | 保留本段。 |
| `N` | 丟棄本段。 |
| `R` | 待命時恢復原始擺位。 |
| `T` | 待命時重新隨機擺放右臂前方的四件藥局物品。 |
| `Q` | 結束錄製工具並關閉資料集。若本段待確認，先保留或丟棄。 |

| 參數 | 用途 |
| --- | --- |
| `--port` | 實體 Leader 的 USB 串列埠。可用 `ls -l /dev/serial/by-id/` 辨認裝置。 |
| `--calibration` | 對應這支 Leader 的校正 JSON，使用容器內的路徑。 |
| `--root` | 新的本機資料集目錄。容器內的 `/workspace/datasets/` 對應主機的 `workspace/VLA/datasets/`。 |
| `--task` | 存進資料集的自然語言指令。同一次執行的所有 episode 共用這句話。若示範只抓起藥膏，就填 `Pick up the ointment tube.`。若還會放入托盤，指令也要寫明。 |
| `--control-fps`、`--record-fps` | 遙控與錄製分別設定，預設為 30 Hz 和目標 30 FPS。兩路相機沒有新影格或時間戳偏差過大時，錄製會跳過該次取樣。 |
| `--max-episode-s` | 單段最長錄製秒數，預設 60 秒。到時自動儲存，預設重設 60 秒後錄下一段，共 50 段。 |
| `--ui-port` | 本機介面連接埠，程式預設 8765。上方指令明確使用 8766，瀏覽器網址須對應。 |

保留的 episode 會寫入本機 **LeRobot v3** 資料集。每幀包含右腕與桌面 RGB、右臂六軸實際角度 `observation.state`，以及已送出的目標角度 `action`。兩組角度均使用弧度。

## ROS 2 topics

The launcher runs Isaac Lab on the CPU simulation backend for reliable articulation state/control tensors on this setup. The Bridge exposes these topics:

| Arm | Joint state | Joint position command |
| --- | --- | --- |
| Left | `/vla/left/joint_states` | `/vla/left/joint_commands` |
| Right | `/vla/right/joint_states` | `/vla/right/joint_commands` |

The command and state messages use `sensor_msgs/msg/JointState`. Joint names are `shoulder_pan`, `shoulder_lift`, `elbow_flex`, `wrist_flex`, `wrist_roll`, and `gripper`; positions are radians. Start a monitor for both arms in another terminal:

```bash
source /opt/ros/humble/setup.bash
export ROS_DOMAIN_ID=65 RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
/usr/bin/python3 workspace/VLA/scripts/tools/vla_ros2_node.py
```

Send a single six-joint position command and keep monitoring the selected arm:

```bash
source /opt/ros/humble/setup.bash
export ROS_DOMAIN_ID=65 RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
/usr/bin/python3 workspace/VLA/scripts/tools/vla_ros2_node.py --arm left --positions 0.0 0.0 0.0 0.0 0.0 0.0
```

You can also inspect a state topic directly:

```bash
source /opt/ros/humble/setup.bash
export ROS_DOMAIN_ID=65 RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
ros2 topic echo /vla/left/joint_states
```

## Virtual cameras

The two wrist camera assemblies use TheRobotStudio's SO-101 32 × 32 mm UVC Hex-Nut Recess adapter. The bundled USD converts the original STL from millimeters and aligns its two screw holes with the follower gripper recesses. The simulated module and its optical camera follow the link driven by `wrist_roll`. [Upstream installation guide and STL](https://github.com/TheRobotStudio/SO-ARM100/tree/main/Optional/SO101_Wrist_Cam_Hex-Nut_Mount_32x32_UVC_Module) · [Upstream license](assets/so101_camera/LICENSE)

The tabletop camera sits on a fixed stand at the back edge of the table. Select `LeftWristOptical`, `RightWristOptical`, or `TableOptical` from the Isaac Sim viewport camera menu to see its view.

| Camera | RGB image (`sensor_msgs/msg/Image`) | Intrinsics (`sensor_msgs/msg/CameraInfo`) |
| --- | --- | --- |
| Left wrist | `/vla/left/wrist/image_raw` | `/vla/left/wrist/camera_info` |
| Right wrist | `/vla/right/wrist/image_raw` | `/vla/right/wrist/camera_info` |
| Tabletop | `/vla/table/image_raw` | `/vla/table/camera_info` |
| Third-person | `/vla/camera` | `/vla/camera_info` |

The wrist and tabletop cameras render at 640 × 480. Close Isaac Sim or press `Ctrl+C` in its terminal to stop it.
