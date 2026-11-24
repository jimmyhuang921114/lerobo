# SO-101 雙相機錄製

沿用原本 `lerobot:feetech` Docker 容器。外接 USB 相機與 RealSense D435i 以 RGB 640×480、30 FPS 錄製；目前不錄深度。影像時間戳隨 LeRobot 控制迴圈取樣，兩台相機沒有硬體同步。

## 入口

```bash
cd ~/lerobo
./scripts/open_recording_ui.sh
```

在 <http://localhost:8766> 使用預覽與錄製面板。預覽不會連接手臂；按「開始錄製並啟動手臂」才會啟動 SO-101 遙操作。錄製期間按「停止並儲存當前回合」，等待影片完成寫入。資料集儲存在 `~/lerobo/datasets/<名稱>/`，不會上傳 Hugging Face。

## 單一命令列入口

```bash
./scripts/camera_entry.sh check
./scripts/camera_entry.sh preview --camera both
./scripts/camera_entry.sh preview --camera usb
./scripts/camera_entry.sh preview --camera realsense
./scripts/camera_entry.sh record --name pick_place_001 --task "將物件移到目標位置" --episodes 5 --episode-seconds 30
```

`camera_entry.sh setup` 會在專案的 `.runtime/dual-camera` 安裝 `configs/camera-requirements.txt` 內套件；不需改建 Docker 映像。

## 設定

`configs/recording.env` 是本機設定，範本在 `configs/recording.env.example`。相機以 `/dev/v4l/by-id` 路徑和 RealSense 序號識別；手臂使用 `/dev/serial/by-id` 路徑與 `calibration/` 內校正檔。兩隻手臂及兩台相機需先接妥。

面板只在本機 `127.0.0.1:8766` 提供服務。錄製預覽用 `9090` 與 `9876`，只監聽本機。先關閉其他占用相機的程式。
