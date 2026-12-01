# SO-101 雙相機錄製

沿用原本 `lerobot:feetech` Docker 容器。桌面（table）與手腕（wrist）兩台普通 USB 相機 以 RGB 640×480、30 FPS 錄製；目前不錄深度。影像時間戳隨 LeRobot 控制迴圈取樣，兩台相機沒有硬體同步。

## 入口

```bash
cd ~/lerobo
./scripts/recording/open_recording_ui.sh
```

開啟 <http://localhost:8766>。更新程式後請先正常結束現有工作階段，再重新啟動面板並重新整理網頁。

## 精簡錄製映像

精簡映像支援 SO-101 主從控制、雙相機、Rerun 預覽與現有的錄製面板。它使用 CPU 版 PyTorch，適合只蒐集資料的電腦。

```bash
cd ~/lerobo
./docker/build-recording.sh
LEROBOT_RECORDING_SLIM=1 ./scripts/recording/open_recording_ui.sh
```

兩個映像共用工作區裡的本機設定、校正檔和資料集。切換前先正常結束錄製工作階段，釋放相機和手臂。要回到原本的映像時，重新執行 `./scripts/recording/open_recording_ui.sh`。若有多個既有容器，請先用 `LEROBOT_CONTAINER` 指定要使用的容器。

## 搬到另一台 Ubuntu 或 Linux 電腦

在原電腦從專案根目錄打包：

```bash
./scripts/recording/package-recording.sh
```

將 `LeRobot-Recording-Linux.run` 複製到新電腦。先確認 Docker Engine 已啟動，且目前帳號可以執行 `docker info`。在安裝包所在目錄執行一次：

```bash
bash LeRobot-Recording-Linux.run
```

安裝後會打開錄製面板。首次建置映像需要網路。之後從應用程式選單點「LeRobot 錄製程式」即可開啟面板，瀏覽器會連到 `127.0.0.1:18766`。程式預設存放在 `~/.local/share/lerobot-recording`，資料集寫入其中的 `datasets/`。若設定了 `XDG_DATA_HOME`，會存到該目錄下。

安裝包含主從臂校正程式。從應用程式選單開啟「LeRobot 手臂校正」，依終端提示辨識並校正兩隻手臂，再到錄製面板綁定相機、主從臂及校正檔。沿用同一對手臂時，也可以另外帶入本機硬體備份的校正檔。既有資料集可另外複製到新電腦的 `datasets/`。更新前先在面板結束錄製再關閉程式，重新執行安裝包會保留既有設定與資料。

## 斷線後接著錄到同一份

1. 若只有瀏覽器斷線，重新整理頁面。若狀態仍是「重設中」或「回合錄製中」，直接操作原工作階段。
2. 若錄製程序已停止，重新接好手臂與相機。在「接續既有資料集」選擇**完整名稱與已儲存回合數**，核對下方顯示的目標目錄，再按「接續寫入所選資料集」。面板會沿用原任務描述並檢查回合索引和影格數。
3. 面板顯示待命後，移動主臂任一關節即可開始下一回合。預設起錄門檻為 0.6，可用 `RECORDING_START_MOTION_THRESHOLD` 調整。每個小節完成時按 X 標記段尾。
4. 要離開時按「結束資料集並釋放手臂」，等到工作階段結束再拔線。中斷時尚未儲存的回合可能需要重錄。若出現索引或 Parquet 讀取錯誤，請保留資料夾與錯誤訊息供檢查。

先前的 57 回合使用 usb_cam 與 realsense_rgb 欄位。首次改用 table 與 wrist 請建立新的雙 USB 資料集；之後可直接接續這份新資料集。

## 何時建立新資料集

同一任務、同一組相機與關節配置，跨天或重連都可接續原資料集。若要另收不同任務、改用不同 FPS 或相機欄位，展開「建立全新資料集」，填新名稱與任務描述。既有名稱會被拒絕。資料存在 `datasets/<名稱>/`，接續錄製不會合併其他既有資料夾。

## 單一命令列入口

```bash
./scripts/recording/camera_entry.sh check
./scripts/recording/camera_entry.sh preview --camera both
./scripts/recording/camera_entry.sh preview --camera table
./scripts/recording/camera_entry.sh preview --camera wrist
./scripts/recording/camera_entry.sh record --name pick_place_001 --task "將物件移到目標位置" --episodes 5 --episode-seconds 30
```

`camera_entry.sh setup` 會在專案的 `.runtime/dual-camera` 安裝 `configs/camera-requirements.txt` 內套件；不需改建 Docker 映像。

## 設定

`configs/recording.env` 是本機設定，範本在 `configs/recording.env.example`。在 `TABLE_CAMERA_DEVICE` 與 `WRIST_CAMERA_DEVICE` 填兩台相機各自的 `/dev/v4l/by-id/*-video-index0`。同型號若沒有不同序號，使用 `/dev/v4l/by-path/*-video-index0` 並固定 USB 插孔；手臂使用 `/dev/serial/by-id` 路徑與 `calibration/` 內校正檔。兩隻手臂及兩台相機需先接妥。

面板只在本機 `127.0.0.1:8766` 提供服務。錄製預覽用 `9090` 與 `9876`，只監聽本機。先關閉其他占用相機的程式。

手臂校正 JSON、面板裝置綁定與正式的 `configs/recording.env` 保存在各電腦。新 clone 請依照實際設備重新綁定並校正。若沿用同一對手臂，可從本機硬體備份帶入對應校正檔。校正與裝置設定可用 `scripts/physical/snapshot_recording_hardware.sh` 一起備份。
