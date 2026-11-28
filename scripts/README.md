# scripts 目錄說明

執行 `bash scripts/control_real.sh` 控制實體 Follower，或執行 `bash scripts/control_sim.sh` 啟動 Isaac Sim 並遙控虛擬手臂。切換前按 Ctrl+C 釋放 Leader。單獨校正可執行 `bash scripts/calibrate_leader.sh` 或 `bash scripts/calibrate_follower.sh`，再依終端提示操作。校正、模擬遙控和實體遙控共用 `configs/recording.env` 的 `LEADER_USB_ID` 與 `FOLLOWER_USB_ID`。

| 目錄 | 負責的工作 | 主要程式 |
|---|---|---|
| `physical/` | 校正實體手臂、管理實體收發程序 | `calibrate_arms.py` 依 USB ID 選取手臂並啟動互動校正。`run_real_pair.py` 同時啟停 leader 發送端和 follower 接收端。ROS 節點實作在 `src/leader_controller/`。 |
| `simulation/` | 建立 Isaac Lab 模擬場景 | `start_vla.sh` 載入環境並執行 `vla_scene.py`，後者建立手臂、物件、相機與 ROS 2 介面。 |
| `recording/` | 實體相機預覽與示範錄製 | `open_recording_ui.sh` 開啟操作介面，`recording_dashboard.py` 處理網頁請求，`dual_camera.py` 管理相機檢查、預覽和錄製，`record_session.py` 管理每段示範。`camera_entry.sh` 負責載入 Docker 與裝置設定，實體校正也經過這個入口。 |
| `collection/` | 自動收集模擬示範並轉換資料格式 | `run_auto_collection.sh` 串起整個流程，`collect_isaaclab_auto.py` 執行模擬任務並寫出 LeRobot 資料集，`convert_gr00t.sh` 呼叫專案的 GR00T 轉換工具。模擬器位置可用 `ISAACLAB_ROOT` 指定。 |
| `tools/` | ROS 2 手動診斷 | `vla_ros2_node.py` 可監看關節狀態，或送出單次關節指令。 |
| `tests/` | 無硬體的啟動器測試 | `test_control_launcher.py` 檢查模式選擇、啟動參數與子程序啟停。 |

## 常用指令

| 目的 | 指令 |
|---|---|
| 依序校正兩臂 | `bash scripts/control.sh calibrate` |
| 控制虛擬手臂 | 第一個終端執行 `bash scripts/control.sh scene`，第二個執行 `bash scripts/control.sh sim` |
| 實體雙臂遙控 | `bash scripts/control.sh real` |
| 分開啟動實體收發 | 在不同終端分別執行 `bash scripts/control.sh receive` 和 `bash scripts/control.sh send` |
| 錄製實體雙相機示範 | `bash scripts/recording/open_recording_ui.sh` |
| 錄製手動操作的模擬示範 | 開啟場景後，執行 `TASK='將藥膏放入托盤' bash scripts/control.sh record` |
| 執行啟動器測試 | `python3 -m unittest discover -s scripts/tests` |

## 轉換實體或模擬資料

在專案根目錄用一般帳號執行。實體面板或手動模擬錄製要先結束工作階段，等影片與索引寫完。模擬自動採集 `run_auto_collection.sh` 成功後會自動匯出 GR00T。

```bash
bash scripts/collection/convert_vla.sh datasets/pick_place_dual_usb
```

原資料留在 `datasets/<名稱>/`，供 SmolVLA、π0 或 π0.5 共用。轉換工具只建立 `datasets/vla_exports/GR00T/<名稱>/`，包含逐回合 MP4、Parquet 與 modality.json。需要模型訓練腳本時，可使用 `scripts/collection/prepare_vla.py` 指定 smolvla、pi0 或 pi05。

繼續錄製後要重新匯出，請選新的 `--output-root datasets/vla_exports_v2`。舊版實體錄製需依當時安裝位置指定 `--table-camera`、`--wrist-camera`。Docker 入口掛載本專案；主機若有 pyarrow、ffmpeg、ffprobe，可用 `python3 tools/convert_vla.py` 搭配相同參數處理專案外的資料。

## 查看本機相機與手臂

執行 `bash scripts/list_devices.sh` 可在主機上列出相機、USB 串列控制板、固定裝置路徑，以及目前與 `configs/recording.env` 的配對。腳本只讀取裝置資訊。若兩個裝置外觀或名稱相同，可一次接上一台，再執行腳本辨認新增項目。同型號相機若共用 by-id 名稱，請選各自的 by-path 路徑並固定 USB 插孔。依實際桌面／手腕或 leader／follower 角色複製其中一行設定。

校正 shell 會列出 USB 串列裝置。拔掉指定手臂的 USB 線並按 Enter，核對消失的裝置後，插回同一條線並再按 Enter。裝置身分與設定吻合才會進入該手臂的校正流程。
