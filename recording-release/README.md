# LeRobot 錄製與校正安裝包

將這個資料夾複製到另一台 Ubuntu 電腦。安裝檔包含同一套 SO-101 主從臂校正程式、雙相機錄製面板及精簡 Docker 環境的建置設定。第一次開啟校正或錄製時需要網路，程式會下載並建置環境。

## 1. 安裝

在新電腦打開終端機，進入這個資料夾。若放在下載資料夾，可用下列指令。先確認 Docker Engine 已啟動，且目前帳號執行 `docker info` 能成功。

```bash
cd "$(xdg-user-dir DOWNLOAD)/recording-release"
docker info
bash ./LeRobot-Recording-Linux.run --no-launch
```

## 2. 校正主臂和從臂

接上兩隻手臂。先結束正在執行的錄製或推論，再執行下列指令。程式會提示你分別辨識 USB、擺到關節中間位置、逐軸記錄活動範圍並儲存校正檔。

```bash
bash "${XDG_DATA_HOME:-$HOME/.local/share}/lerobot-recording/recording-launch.sh" --calibrate
```

也可以從應用程式選單開啟 **LeRobot 手臂校正**。

換電腦第一次使用時，先接上兩支手臂。校正程式會依序請你只拔主臂、插回，再只拔從臂、插回，並顯示辨識到的 USB by-id 名稱。錄製面板選擇相同名稱即可。

從關節擺位、記錄行程到在網頁選用校正檔，請看[完整主從臂校正步驟](../README.md#校正主臂和從臂)。

## 3. 開啟錄製面板

```bash
bash "${XDG_DATA_HOME:-$HOME/.local/share}/lerobot-recording/recording-launch.sh"
```

也可以從應用程式選單開啟 **LeRobot 錄製程式**。瀏覽器會開啟 <http://127.0.0.1:18766>。第一次使用時，在面板選擇桌面相機、腕部相機、主臂、從臂和對應的校正檔。

新資料集的桌面與手腕相機都以 640×480、30 FPS 錄製。接續不同解析度的資料集時，請另開新資料集。

連接手臂後先等面板顯示待命。移動主臂任一關節就會從觸發影格開始錄製，也可以按 S 手動開始。每個小節完成後按 X 手動切段，最後選擇儲存或捨棄。

預設安裝目錄是 `~/.local/share/lerobot-recording/`。資料集存放在該目錄的 `datasets/`，這台電腦新產生的校正檔在 `calibration/`。現有資料集與校正檔若要沿用，可以另外複製。重新執行安裝檔會保留已錄的資料和本機設定。

## 用 Codex 協助排查（選用）

安裝程式已附上 Docker 版 Codex 的啟動腳本。首次使用時會建置 Codex 映像，然後可用裝置碼登入。

```bash
cd "${XDG_DATA_HOME:-$HOME/.local/share}/lerobot-recording"
./codex-launch.sh login --device-auth
./codex-launch.sh
```

如果要排查面板，另開終端機執行錄製程式，再請 Codex 讀取本機 `http://127.0.0.1:18766/api/status`。拔插辨識和校正依原本的校正終端機提示操作。

若容器顯示 `bwrap: No permissions to create a new namespace`，Codex 的 Linux 沙盒無法在該 Docker 環境執行 shell 指令。Thor 已驗證容器的 CLI 安裝和面板連線。要在這台 Thor 執行 Codex 的 shell 工具，可先在 Ubuntu 主機上開啟 Codex，錄製與校正仍在各自的 Docker 容器執行。

要直接啟動或修改可編輯版本，請看 [原始碼說明](../recording-source/README.md)。
