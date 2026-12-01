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

## 修改程式

[原始碼與開發說明](recording-source/README.md) 列出面板、錄製流程、校正程式與設定檔的位置，也說明如何重新產生安裝包。
