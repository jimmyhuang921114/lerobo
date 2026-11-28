# SO-101：選擇模擬或實體控制

現在有兩條使用方式：

- **單純遙控**：`leader_publisher --target sim|real`，不需要 dashboard 或相機。
- **模擬錄製**：原本 `record_isaaclab dashboard`，操作方式不變；它自己讀 Leader，不能同時啟動 `leader_publisher`。

新增的兩個節點放在同一個 `leader_controller` ROS package，分別執行、可獨立停止。不必為了兩個節點再維護兩個 package。

## 分開啟動模擬或實體控制

```bash
cd /home/jimmy/lerobo
bash scripts/control_real.sh
```

執行 `bash scripts/control_real.sh` 控制實體 Follower，或執行 `bash scripts/control_sim.sh` 啟動 Isaac Sim 並遙控虛擬手臂。切換前按 Ctrl+C 釋放 Leader。

單獨校正可執行 `bash scripts/calibrate_leader.sh` 或 `bash scripts/calibrate_follower.sh`，再依終端提示操作。

也可直接指定模式：

```bash
bash scripts/control.sh scene
bash scripts/control.sh sim
bash scripts/control.sh real
TASK='Pick up the bottle.' bash scripts/control.sh record
```

上方是四種獨立用法，不要在同一終端依序全部執行。`sim` 和 `record` 仍需要另一終端先開場景。

在 `configs/recording.env` 設定 `LEADER_USB_ID` 與 `FOLLOWER_USB_ID`。從專案根目錄執行以下指令。預設右臂、ROS domain 65。

| 操作 | 指令 |
|---|---|
| 依序校正兩支手臂 | `bash scripts/control.sh calibrate` |
| 同時啟動實體收發 | `bash scripts/control.sh real` |
| 只啟動實體接收端 | `bash scripts/control.sh receive` |
| 只啟動實體發送端 | `bash scripts/control.sh send` |

其他設定見 `bash scripts/control.sh --help`。校正檔與資料集要填專案內的**主機路徑**；腳本會換成容器路徑。可先執行 `bash scripts/control.sh real --dry-run` 查看命令，不開 Docker、不連硬體；dry-run 不代表硬體或校正檔已通過檢查。

場景腳本已改成使用目前專案的絕對路徑，不再要求 `workspace/VLA` 目錄。Isaac Lab 安裝預設 `/home/jimmy/IsaacLab`，可設定 `ISAACLAB_ROOT`、`ISAACLAB_VENV`；ROS 預設 `/opt/ros/humble/setup.bash`，可用 `ROS_SETUP` 覆蓋。

## 架構與單位

```text
Leader USB → leader_publisher --target sim
                           → /vla/right/joint_commands → Isaac Sim

Leader USB → leader_publisher --target real
                           → /so101/right/joint_commands
                           → follower_receiver → Follower USB
```

`--arm left` 可改為左臂 namespace；兩端參數要一致。切換目標時停止舊 publisher，再以新的 `--target` 啟動。這不是一鍵熱切換，也不會自動啟動 Isaac Sim。

訊息為 `sensor_msgs/msg/JointState`，六個 name：`shoulder_pan, shoulder_lift, elbow_flex, wrist_flex, wrist_roll, gripper`。接收端依名稱配對，不依賴順序。

五軸線上 position 為校正後的 rad。**夾爪沿用原模擬介面：0～100% 開合線性編碼成 0～100 degree，再換成 rad；實體夾爪欄位不是量測機構的真實角度。** 接收端還原成百分比交給 LeRobot。不要把這個夾爪值直接交給另一個要求真實夾爪幾何角度的 ROS controller。

兩端 Python LeRobot 都設 `use_degrees=True`：五軸 degree、夾爪百分比。Follower 依自己的校正檔換成馬達 tick。

## 先準備

從主機 `/home/jimmy/lerobo` 執行下方 Docker 指令。首次先建置：

```bash
cd /home/jimmy/lerobo
bash docker/build.sh
ls -l /dev/serial/by-id/
```

需要兩支手臂各自正確的校正 JSON：

```text
calibration/teleoperators/so_leader/my_so101_leader.json
calibration/robots/so_follower/my_so101_follower.json
```

實體 Follower 的 JSON 不隨程式提供，要使用對該手臂產生的校正檔，不能複製 Leader 的檔案。節點會檢查與馬達校正是否相符，不會自動重新校正。`id` 由 JSON 檔名推得。

以下底層指令讀取同一份裝置設定。

## 選擇 A：控制 Isaac Sim

1. 使用 `bash scripts/control.sh scene` 啟動 VLA Isaac Sim 場景，預設 `ROS_DOMAIN_ID=65`。Isaac Lab 安裝位置不同時請設定 `ISAACLAB_ROOT` 與 `ISAACLAB_VENV`。
2. 開新終端執行：

```bash
cd /home/jimmy/lerobo
ROS_DOMAIN_ID=65 bash docker/run.sh bash -c '
  source /workspace/configs/recording.env &&
  cd /workspace/src/leader_controller &&
  python3 -m leader_controller.leader_publisher \
    --target sim --arm right \
    --port "$LEADER_PORT" \
    --calibration /workspace/calibration/teleoperators/so_leader/my_so101_leader.json
'
```

移動 Leader 即可發送目標；publisher 不等待狀態或相機，未開模擬時也會發布，但沒有手臂接收。模擬目標會限制在現有 USD 關節範圍；此簡單 publisher 沒有 dashboard 的指令平滑器。

## 選擇 B：控制實體 Follower（不開 Isaac Sim）

先讓手臂有支撐、周圍淨空，並確認兩臂校正姿態與正方向一致。LeRobot 初始化會暫時解除扭矩再設定位置模式。

**終端 1：Follower 接收端**

```bash
cd /home/jimmy/lerobo
ROS_DOMAIN_ID=65 bash docker/run.sh bash -c '
  source /workspace/configs/recording.env &&
  cd /workspace/src/leader_controller &&
  python3 -m leader_controller.follower_receiver \
    --port "$FOLLOWER_PORT" \
    --calibration /workspace/calibration/robots/so_follower/my_so101_follower.json \
    --arm right \
    --speed-deg-s 30 \
    --gripper-percent-s 30
'
```

**終端 2：Leader 發布端**

```bash
cd /home/jimmy/lerobo
ROS_DOMAIN_ID=65 bash docker/run.sh bash -c '
  source /workspace/configs/recording.env &&
  cd /workspace/src/leader_controller &&
  python3 -m leader_controller.leader_publisher \
    --target real --arm right \
    --port "$LEADER_PORT" \
    --calibration /workspace/calibration/teleoperators/so_leader/my_so101_leader.json
'
```

預設 40 Hz。先小幅度逐軸測試。這版假設兩支 SO-101 的校正座標一致，**不會自動判斷反向或補償不同機構零點**；若方向不符請停止並確認校正，不能只提高速度。

實體節點會：

- 拒絕缺軸、重複名稱、非有限值、超過 Follower 校正範圍及過期的指令。
- 將每個目標步長限制在「目前實測位置 + 速度 × dt」內；這是位置目標步長限制，不是馬達實測速度閉迴路保證。
- 預設超過 0.5 秒未收到有效指令就保持當下位置；偵測多個 command publisher 時也停止追蹤。
- 發布 `/so101/right/joint_states`；五軸 rad，夾爪使用上述開合編碼。
- 正常退出前嘗試寫入當下位置，預設保留扭矩。若已支撐手臂且希望退出時解除扭矩，可加 `--disable-torque-on-exit`。

若 USB 通訊失敗、程序被強制終止或斷電，軟體無法保證保持動作；這不是硬體急停。初始化仍使用 LeRobot 原生馬達設定流程，目標步長限制在連線完成後生效。

兩端需使用相同 `ROS_DOMAIN_ID`。跨主機時系統時鐘要同步，訊息 stamp 使用系統 ROS clock，不能使用模擬時間；接收端會拒絕未蓋時間戳或過期訊息。Docker 使用 host network 與 Cyclone DDS。

## 錄製

這兩個新節點只負責遙控，**尚未新增實體 recorder**。

若要錄模擬：停止 `leader_publisher`，使用根目錄 README 的 `record_isaaclab dashboard` 指令。dashboard 會自己讀取 Leader、控制模擬、接收相機並錄製。不要同時開兩個程式讀 Leader，也不要讓兩個程式同時控制同一手臂。

## ROS package 啟動方式

上面的 Python module 啟動方式不用 colcon。若使用已安裝 LeRobot、ROS 與相依套件的相容 Python 環境，也可：

```bash
cd /home/jimmy/lerobo
colcon build --packages-select leader_controller
source install/setup.bash
source configs/recording.env
ros2 run leader_controller leader_publisher --target real --port "$LEADER_PORT" \
  --calibration /home/jimmy/lerobo/calibration/teleoperators/so_leader/my_so101_leader.json
ros2 run leader_controller follower_receiver --port "$FOLLOWER_PORT" \
  --calibration /home/jimmy/lerobo/calibration/robots/so_follower/my_so101_follower.json
```

最後兩行分別在不同終端執行。不要混用不相容的 ROS/Python 環境；目前 Docker 是 Jazzy + Python 3.12，主機 Isaac Sim 的配置是 Humble。

本次驗證是無硬體的單元測試與 Python 語法檢查，尚未完成實體馬達／Isaac Sim 整合測試。


## 後續加入兩台實體相機

可以透過 ROS 2 發布再由 recorder 訂閱；也可以讓 LeRobot recorder 直接讀取兩台 USB 相機。既然目前手臂已分成 ROS 節點，建議先採用下面的 ROS 架構，方便分別檢查相機與控制。**以下是待實作介面規劃，這次沒有加入實體相機 publisher 或實體 recorder。**

```text
USB 相機 A（腕部） → 相機 publisher → /so101/right/wrist/image_raw ─┐
USB 相機 B（桌面） → 相機 publisher → /so101/table/image_raw ──────┤
Follower receiver → 實際狀態 → /so101/right/joint_states ─────────┤
Follower receiver → 實際送出目標 → /so101/right/applied_commands ─┤
                                                              ▼
                                                     實體 recorder
                                                              ▼
                                                     LeRobot dataset
```

- `joint_states` 已存在；兩個影像 topic、`applied_commands` 與實體 recorder **尚未新增**。
- 圖中的腕部／桌面只是相機角色命名；兩台固定外部相機也可以用 `front`、`side`，資料集欄位需固定一致。
- 影像訊息使用 `sensor_msgs/msg/Image`，每台相機有獨立 topic 與 `frame_id`。RGB/BGR encoding、解析度必須與 recorder 約定一致。原本模擬 writer 固定 640×480 RGB，不能直接把任意相機畫面塞進去。
- 每幀應有時間戳。若驅動提供採集時間，使用轉到共同時基的採集時間；若只能在主機讀取時蓋章，需承認 USB／緩衝延遲，這不是硬體同步。
- Publisher 與 recorder 的 QoS 必須相容。可以約定感測資料用 best-effort、小 queue；原本模擬 adapter 的影像訂閱是 reliable，不能直接假設能接收新的 best-effort 相機 publisher。
- Recorder 需要緩存並按時間戳配對兩路新影像、關節狀態、已送出動作；超過允許時間差或相機斷線時，不可持續用舊影格充數。配對不會讓兩台非同步 USB 相機變成同步曝光。
- `action` 應取接收端經速度限制後、成功交給 driver 的目標（並使用 `send_action()` 回傳值），而不是直接拿 Leader 的原始 `joint_commands`；目前接收端還沒發布這份 action。
- 相機可高於資料集 FPS，例如相機 30 FPS、錄製 5 或 10 FPS；控制頻率與錄製頻率分開設定。USB 帶寬不足時需降低相機解析度／FPS 或分散連接埠。
- 優先用 `/dev/v4l/by-id/` 或 `/dev/v4l/by-path/` 辨識兩台相機，而不是假設每次都是 `/dev/video0` 和 `/dev/video2`。同一實體相機可能暴露多個 video 裝置，需要確認哪個是影像擷取端。
- 如果後續需要相機內參、幾何投影或深度融合，再發布對應的 `CameraInfo`；只存 RGB 並不要求先有相機內參。

現有 Docker 已掛載 `/dev`，所以裝置可見，但仍需要相機驅動或自行實作的 publisher。現有模擬 dashboard 固定訂閱 `/vla/...`，還會讀取 Leader，因此**不能直接把新實體相機 topic 接上就當作實體 recorder**。實體 recorder 應是純訂閱者，不再占用 Leader／Follower 串列埠。
