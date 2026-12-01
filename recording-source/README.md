# LeRobot 雙相機錄製程式

這是可編輯的錄製程式，包含 SO-101 主從臂校正、桌面和手腕相機、網頁錄製面板與資料集儲存。兩路錄製預設為 640×480、30 FPS。 待命時移動主臂會從觸發影格開始錄製，也可按 S 開始。按 X 手動切段，最後手動儲存或捨棄。

## 錄製網站與雙臂校正

從原始碼使用時，在 `recording-source/` 開啟終端機。錄製與校正都透過 Docker 執行。

| 功能 | 指令 | 操作位置 |
| --- | --- | --- |
| 校正兩支手臂 | `./recording-launch.sh --calibrate both` | 終端機依序引導辨識與校正主臂、從臂 |
| 開啟錄製網站 | `./recording-launch.sh` | 在執行程式的電腦，用瀏覽器開 [http://127.0.0.1:18766/](http://127.0.0.1:18766/) |

先校正兩支手臂，再開錄製網站。若面板已開，先儲存錄製並關閉程式。校正完成後，在網頁的 **本次錄製裝置** 選主臂、從臂和兩份校正檔，再按 **套用裝置**。

## 啟動

在 Ubuntu 確認 Docker Engine 已啟動且 `docker info` 可執行。若還沒有原始碼，先下載分支：

```bash
git clone --branch recording-packages --single-branch https://github.com/jimmyhuang921114/lerobo.git lerobo-recording
cd lerobo-recording/recording-source
```

先在終端機跑校正，依畫面提示拔插辨識主臂與從臂：

```bash
./recording-launch.sh --calibrate
```

校正完成後，開啟錄製網頁：

```bash
./recording-launch.sh
```

程式沿用 Docker 的 `lerobot:recording-slim` 映像。找不到映像時會建置，首次建置需網路。面板預設位於 [http://127.0.0.1:18766/](http://127.0.0.1:18766/)。原本的錄製面板若占用該埠，可先正常關閉，或用這個指令開啟編輯版：

```bash
LEROBOT_RECORDING_PORT=18767 ./recording-launch.sh
```

兩個面板可以用不同埠查看，但一次只從一個面板連接相機和手臂。第一次使用此資料夾時，請在面板選擇裝置。若要沿用既有校正，可將原有 `calibration/` 複製到這裡。新錄資料存入這裡的 `datasets/`。重新校正前，請先儲存錄製並關閉面板。

換電腦第一次使用時，先接上兩支手臂。校正程式會依序請你只拔主臂、插回，再只拔從臂、插回，並顯示辨識到的 USB by-id 名稱。錄製面板選擇相同名稱即可。

從關節擺位、記錄行程到在網頁選用校正檔，請看[完整主從臂校正步驟](../README.md#校正主臂和從臂)。

## 在 Docker 裡使用 Codex

從本資料夾執行。Codex 會在獨立的 Docker 容器中執行，並保留本機登入狀態。

```bash
./codex-launch.sh --version
./codex-launch.sh login --device-auth
./codex-launch.sh
```

Codex 看到的 `/workspace` 對應這個資料夾。錄製面板開啟時，可請它讀取 `http://127.0.0.1:18766/api/status` 協助排查。瀏覽器網頁和校正提示各自顯示在 Ubuntu 的瀏覽器與校正終端機。

若容器顯示 `bwrap: No permissions to create a new namespace`，Codex 的 Linux 沙盒無法在該 Docker 環境執行 shell 指令。Thor 已驗證容器的 CLI 安裝和面板連線。要在這台 Thor 執行 Codex 的 shell 工具，可先在 Ubuntu 主機上開啟 Codex，錄製與校正仍在各自的 Docker 容器執行。

## 修改位置

| 想改什麼 | 檔案 |
| --- | --- |
| 相機解析度、FPS、格式、錄製門檻 | `configs/recording.env.example`；本機可複製成 `configs/recording.env` 覆寫 |
| 網頁樣式、按鈕、快捷鍵 | `web/recording.html` |
| 面板 API、裝置選擇、錄製工作階段 | `scripts/recording/recording_dashboard.py` |
| 開始錄製、切段、儲存與預覽 | `scripts/recording/record_session.py`、`scripts/recording/continuous_take.py` |
| 相機讀取與錄製參數 | `scripts/recording/dual_camera.py` |
| 主從臂校正 | `scripts/physical/calibrate_arms.py` |

修改 Python 或設定後，正常結束並重開面板。需要把改好的版本給另一台電腦時，執行：

```bash
./build-installer.sh LeRobot-Recording-Edited.run
```

安裝檔包含程式與設定範例。本機校正、私有設定、已錄資料與模型權重保留在各自的目錄。
