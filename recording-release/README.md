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

## 3. 開啟錄製面板

```bash
bash "${XDG_DATA_HOME:-$HOME/.local/share}/lerobot-recording/recording-launch.sh"
```

也可以從應用程式選單開啟 **LeRobot 錄製程式**。瀏覽器會開啟 <http://127.0.0.1:18766>。第一次使用時，在面板選擇桌面相機、腕部相機、主臂、從臂和對應的校正檔。

新資料集的桌面與手腕相機都以 640×480、30 FPS 錄製。接續不同解析度的資料集時，請另開新資料集。

連接手臂後先等面板顯示待命。移動主臂任一關節就會從觸發影格開始錄製，也可以按 S 手動開始。每個小節完成後按 X 手動切段，最後選擇儲存或捨棄。

預設安裝目錄是 `~/.local/share/lerobot-recording/`。資料集存放在該目錄的 `datasets/`，這台電腦新產生的校正檔在 `calibration/`。現有資料集與校正檔若要沿用，可以另外複製。重新執行安裝檔會保留已錄的資料和本機設定。

## 用 Codex 協助排查（選用）

在新電腦另外安裝 Codex CLI。第一次啟動時，依提示登入自己的 ChatGPT 帳號。[Codex CLI 安裝說明](https://developers.openai.com/codex/cli)

錄製程式安裝完成後，可以在終端機開啟 Codex，工作目錄指向錄製程式：

```bash
codex -C "${XDG_DATA_HOME:-$HOME/.local/share}/lerobot-recording"
```

例如可以請 Codex「幫我檢查為什麼錄製面板找不到桌面相機」。校正和錄製可直接使用各自的啟動指令。

## 推送到 GitHub

在原電腦的 LeRobot 專案根目錄執行。本機的 `recording-only` 是只有安裝檔與本說明的獨立分支。

```bash
git push -u origin recording-only
```

在 GitHub 選擇 `recording-only` 分支，即可在分支根目錄找到安裝檔與本說明。
