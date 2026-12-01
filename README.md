# LeRobot 錄製與校正工具

在 Ubuntu 上使用 SO-101 主從臂和雙相機收集資料。桌面和手腕相機預設都是 **640×480、30 FPS**。首次啟動需要 Docker，建置錄製環境時需要網路。

## 安裝並開始錄製

1. 下載 [LeRobot-Recording-Linux.run](recording-release/LeRobot-Recording-Linux.run)。在 GitHub 檔案頁點 **Download raw file**。
2. 在下載目錄執行下列指令。

   ```bash
   bash LeRobot-Recording-Linux.run --no-launch
   ```

3. 從 Ubuntu 應用程式選單開啟 **LeRobot 手臂校正**。先接上兩支手臂，再依提示逐支拔插 USB 來辨識主臂與從臂。
4. 開啟 **LeRobot 錄製程式**。選好桌面相機、手腕相機、主從臂與校正檔，按 **套用裝置**。
5. 進入待命後，移動主臂即可起錄，也可按 **S**。按 **X** 手動切段，完成後選擇儲存或捨棄。

完整步驟請看 [安裝與操作說明](recording-release/README.md)。

## 從原始碼啟動

在 Ubuntu 安裝並啟動 Docker Engine，確認目前帳號能執行 `docker info`。錄製和校正都會透過 Docker 啟動，首次需要下載及建置錄製映像。

```bash
git clone --branch recording-packages --single-branch https://github.com/jimmyhuang921114/lerobo.git lerobo-recording
cd lerobo-recording/recording-source
```

接上兩支手臂後，先在桌面的終端機執行 `./recording-launch.sh --calibrate`。校正步驟會顯示在終端機。校正前請先正常結束錄製並關閉面板。

校正完成後執行 `./recording-launch.sh`。瀏覽器會開啟 [錄製網頁面板](http://127.0.0.1:18766/)，也可自行輸入這個網址。網頁可選相機和校正檔，並查看雙相機預覽、六軸曲線與錄製狀態。

## 在 Docker 裡用 Codex

在 `recording-source/` 開另一個終端機。首次啟動會建置 Codex 專用映像。

```bash
./codex-launch.sh login --device-auth
./codex-launch.sh
```

登入後，Codex 會在容器的 `/workspace` 讀寫這份原始碼，也可以讀取本機網頁面板的狀態。校正終端機和錄製網頁仍由你開啟與操作。

若容器顯示 `bwrap: No permissions to create a new namespace`，Codex 的 Linux 沙盒無法在該 Docker 環境執行 shell 指令。Thor 已驗證容器的 CLI 安裝和面板連線。要在這台 Thor 執行 Codex 的 shell 工具，可先在 Ubuntu 主機上開啟 Codex，錄製與校正仍在各自的 Docker 容器執行。

[原始碼與開發說明](recording-source/README.md) 列出面板、錄製流程、校正程式與設定檔的位置，也說明如何重新產生安裝包。
