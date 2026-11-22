# VLA 專案管理與變更紀錄

基準日期 2026-11-20。範圍為 `workspace/VLA/`，下文路徑均相對於此目錄。

## 專案總覽

| 專案 | 入口與檔案 | 目前狀態 |
| --- | --- | --- |
| Isaac Lab 雙臂模擬 | [啟動腳本](scripts/start_vla.sh)、[場景](scripts/vla_scene.py) | 場景包含雙 SO-101、左右腕部相機、桌面俯視相機與第三人稱相機，透過 Isaac Sim ROS 2 Bridge 發布關節和影像。 |
| ROS 2 關節監看 | [vla_ros2_node.py](scripts/vla_ros2_node.py) | 程式已存在。可訂閱左右臂狀態，也可送出關節指令。待執行驗證。 |
| 實體主臂 ROS 2 套件 | [leader_joint.py](src/leader_controller/leader_controller/leader_joint.py)、[setup.py](src/leader_controller/setup.py)、[package.xml](src/leader_controller/package.xml) | 套件骨架已存在。`leader_joint.py` 目前是空檔，`console_scripts` 尚未註冊節點。 |
| LeRobot 實體硬體與資料錄製 | [src/lerobot](src/lerobot)、[主臂讀值](src/lerobot/src/lerobot/teleoperators/so_leader/so_leader.py)、[從臂與相機](src/lerobot/src/lerobot/robots/so_follower/so_follower.py)、[錄製入口](src/lerobot/src/lerobot/scripts/lerobot_record.py) | 已有主臂讀值、從臂控制、相機後端與 `lerobot-record`。實機與錄製待驗證，VLA 的 ROS 2 topics 串接 LeRobot dataset 待實作。 |
| LeRobot 容器 | [Dockerfile](docker/Dockerfile)、[建置](docker/build.sh)、[執行](docker/run.sh) | 腳本已存在。`run.sh` 會把指定的串列裝置傳入容器。容器建置和實體裝置連線待驗證。 |
| 工作區文件 | [README.md](README.md)、[LeRobot 指南 PDF](LeRobot_guide_zh-TW.pdf) | README 已更新場景啟動方式、相機視角和 ROS 2 topics。 |

## Git 基準

- 上層 IsaacLab Git 目前將整個 `workspace/VLA/` 顯示為未追蹤。因此現有檔案先視為基準時已存在，歷史變更只記錄本次對話能確認的部分。
- `src/lerobot/` 是獨立 Git repo。盤點時工作樹乾淨，HEAD 是 `83883ae60a8e1682552b6853e4170c74d83a4525`。

## 變更紀錄

| 日期 | 類型 | 檔案 | 原因 | 驗證 |
| --- | --- | --- | --- | --- |
| 2026-11-20 | 新增 | [LeRobot_guide_zh-TW.pdf](LeRobot_guide_zh-TW.pdf) | 整理 LeRobot 目錄、SO-101 讀值、ROS 2 與錄製的實作順序。 | 確認為 14 頁 A4，可抽取文字，已用 Evince 開啟。 |
| 2026-11-20 | 新增 | [PROJECT_LOG.md](PROJECT_LOG.md) | 建立工作區專案清單、Git 基準和後續變更紀錄。 | 依本機檔案與 Git 狀態核對。 |
| 2026-11-20 | 修改 | [vla_scene.py](scripts/vla_scene.py)、[start_vla.sh](scripts/start_vla.sh)、[README.md](README.md) | 加入左右腕部和桌面虛擬相機，包含可見外殼和支架。修正雙臂底座朝向及啟動路徑。 | Isaac Sim 已啟動，三路 ROS 2 影像和相機內參已接收。 |
| 2026-11-20 | 修改 | [vla_scene.py](scripts/vla_scene.py)、[藥局模型](assets/pharmacy)、[SO-101 腕部支架](assets/so101_camera) | 匯入四件附貼圖的藥局物件，並使用 TheRobotStudio 提供的 32×32 UVC 六角螺帽支架。 | 在 Isaac Sim 桌面相機確認四件物件，收到三路 640×480 ROS 2 RGB 與內參，並驗證左右腕轉動時各自影像會更新。 |

## 接下來的工作

- [ ] **讀取實體 SO-101 主臂。** 確認串列裝置和校正，透過 `SOLeader.get_action()` 讀到六個欄位。逐一轉動各關節，確認欄位對應、方向和回零。
- [ ] **發布主臂 ROS 2 狀態。** 在 `leader_controller` 新增節點，先將五個臂部關節由度轉為弧度，發布到 `/leader/joint_states`。用 `ros2 topic echo` 和 `ros2 topic hz` 確認名稱、數值及頻率。夾爪另按模型行程映射。
- [ ] **確認相機和關節回饋來源。** 實體相機走 LeRobot 的 `robot.cameras` 設定。模擬先核對啟動路徑，再驗證 `/vla/camera`、`/vla/camera_info` 和左右臂 `joint_states`。
- [ ] **錄製並重讀一段短資料。** ROS 2 topics 可先用 rosbag 驗證。實體從臂與相機可用 `lerobot-record`，模擬資料輸出為 LeRobot dataset 則需串接資料來源。確認關節、動作、影像、時間和 episode 邊界。

## 更新方式

每次完成一項工作，在變更紀錄追加日期、類型（新增、修改或刪除）、檔案路徑、原因和驗證結果。同步更新專案狀態與待辦。若變更有 Git commit，可附上 repo 名稱和 commit SHA。
