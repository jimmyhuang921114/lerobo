# LeRobot 錄製與校正工具

在 Ubuntu 上使用 SO-101 主從臂和雙相機收集資料。桌面和手腕相機預設都是 **640×480、30 FPS**。首次啟動需要 Docker，建置錄製環境時需要網路。

## 錄製網站與雙臂校正

從原始碼使用時，在 `recording-source/` 開啟終端機。錄製與校正都透過 Docker 執行。

| 功能 | 指令 | 操作位置 |
| --- | --- | --- |
| 校正兩支手臂 | `./recording-launch.sh --calibrate both` | 終端機依序引導辨識與校正主臂、從臂 |
| 開啟錄製網站 | `./recording-launch.sh` | 在執行程式的電腦，用瀏覽器開 [http://127.0.0.1:18766/](http://127.0.0.1:18766/) |

先校正兩支手臂，再開錄製網站。若面板已開，先儲存錄製並關閉程式。校正完成後，在網頁的 **本次錄製裝置** 選主臂、從臂和兩份校正檔，再按 **套用裝置**。

## 安裝並開始錄製

1. 下載 [LeRobot-Recording-Linux.run](recording-release/LeRobot-Recording-Linux.run)。在 GitHub 檔案頁點 **Download raw file**。
2. 在下載目錄執行下列指令。

   ```bash
   bash LeRobot-Recording-Linux.run --no-launch
   ```

3. 依照下方的[主從臂校正步驟](#校正主臂和從臂)完成校正。
4. 開啟 **LeRobot 錄製程式**。選好桌面相機、手腕相機、主從臂與校正檔，按 **套用裝置**。
5. 進入待命後，移動主臂即可起錄，也可按 **S**。按 **X** 手動切段，完成後選擇儲存或捨棄。

完整步驟請看 [安裝與操作說明](recording-release/README.md)。

## 從原始碼啟動

在 Ubuntu 安裝並啟動 Docker Engine，確認目前帳號能執行 `docker info`。錄製和校正都會透過 Docker 啟動，首次需要下載及建置錄製映像。

```bash
git clone --branch recording-packages --single-branch https://github.com/jimmyhuang921114/lerobo.git lerobo-recording
cd lerobo-recording/recording-source
```

進入 `recording-source/` 後，先完成下方的[主從臂校正](#校正主臂和從臂)。

校正完成後執行 `./recording-launch.sh`。瀏覽器會開啟 [錄製網頁面板](http://127.0.0.1:18766/)，也可自行輸入這個網址。網頁可選相機和校正檔，並查看雙相機預覽、六軸曲線與錄製狀態。

## 校正主臂和從臂

校正前，先儲存正在錄製的回合並關閉錄製面板。接上兩支手臂的 USB 和電源。校正提示會顯示在終端機。

- **原始碼版**：在 `recording-source/` 執行。

  ```bash
  ./recording-launch.sh --calibrate both
  ```

- **安裝版**：從 Ubuntu 應用程式選單開啟 **LeRobot 手臂校正**，或在終端機執行。

  ```bash
  bash "${XDG_DATA_HOME:-$HOME/.local/share}/lerobot-recording/recording-launch.sh" --calibrate both
  ```

1. 提示辨識主臂時，只拔主臂的 USB，按 Enter。畫面會印出裝置的 `by-id` 名稱。把同一條 USB 插回，再按 Enter。從臂也照相同步驟。使用第一次接上的裝置時，無需先填 USB 序號。
2. 校正每支手臂時，把關節擺到終端示意圖的中間位置，按 Enter 記錄零位。接著依提示逐軸緩慢走到可安全到達的兩端，最後按 Enter 儲存。只移動提示列出來的關節，遇到阻力就停。
3. 如果提示已有同名校正檔，按 Enter 會沿用舊檔；要重新量測則輸入 `c` 再按 Enter。
4. 看到 `Calibration saved to` 後檢查兩支手臂都有完成。檔案分別存在啟動目錄下的 `calibration/teleoperators/so_leader/` 和 `calibration/robots/so_follower/`。
5. 開啟錄製面板，在 **本次錄製裝置** 按 **重新掃描**。按照第一步顯示的 USB 名稱選主臂、從臂，再選對應的校正檔和兩台相機，最後按 **套用裝置**。

只需要校正一支手臂時，可把指令中的 `both` 換成 `leader` 或 `follower`。

## 在 Docker 裡用 Codex

在 `recording-source/` 開另一個終端機。首次啟動會建置 Codex 專用映像。

```bash
./codex-launch.sh login --device-auth
./codex-launch.sh
```

登入後，Codex 會在容器的 `/workspace` 讀寫這份原始碼，也可以讀取本機網頁面板的狀態。校正終端機和錄製網頁仍由你開啟與操作。

若容器顯示 `bwrap: No permissions to create a new namespace`，Codex 的 Linux 沙盒無法在該 Docker 環境執行 shell 指令。Thor 已驗證容器的 CLI 安裝和面板連線。要在這台 Thor 執行 Codex 的 shell 工具，可先在 Ubuntu 主機上開啟 Codex，錄製與校正仍在各自的 Docker 容器執行。

[原始碼與開發說明](recording-source/README.md) 列出面板、錄製流程、校正程式與設定檔的位置，也說明如何重新產生安裝包。
