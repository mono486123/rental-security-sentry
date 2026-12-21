# 租屋處出門哨兵（Surveillance Box Sentinel）

以 **筆電 YOLOv8 ONNX + 舊手機 IP Webcam + ESP32 雙訊號融合 + LINE 通知** 打造的輕量離家監控與防拆提醒系統。不依賴龐大 PyTorch，支援本機模擬與實體硬體雙模式，並將所有金鑰與 Wi-Fi 帳密從程式碼抽離。

---

## 一、系統架構簡介

```text
[ 舊手機 IP Webcam / 筆電鏡頭 ] ──(HTTP 串流 / 本機影像)──> [ 筆電：sentinel.py ]
                                                                │  ├─ YOLOv8 ONNX 人體偵測 (person)
                                                                │  └─ 雙訊號融合判斷 (fusion_rules.py)
                                                                │
          ┌─── GET /adc（背景輪詢，比對 ADC_THRESHOLD）──────────┤
          ▼                                                     ├──> [ LINE Messaging API 通知（含冷卻 / dry_run）]
[ ESP32 哨兵盒（MicroPython）]                                  └──> [ CSV 測試紀錄 (test_results.csv) ]
  ├─ Pin 34：太陽能板 ADC（受光防拆感測）
  └─ Pin 12 蜂鳴器 / Pin 14 LED 或燈泡 <── GET /alert[?level=high]
```

### 雙訊號融合狀態表（`fusion_rules.py`）

| `person_detected` | `light_tamper` | 狀態代碼 | 中文狀態 | 觸發行為 |
| :---: | :---: | --- | --- | --- |
| `False` | `False` | `NORMAL` | 正常 | 維持待命，不通知 |
| `True` | `False` | `PERSON_ONLY` | 有人 | LINE 通知 + ESP32 單響警報 |
| `False` | `True` | `TAMPER_ONLY` | 異常受光防拆 | LINE 通知 + ESP32 單響警報 |
| `True` | `True` | `HIGH_RISK` | 高風險雙觸發 | LINE 通知 + ESP32 雙響警報（`?level=high`） |

> 說明：所有防拆判斷已統一集中至電腦端融合，ESP32 端僅負責回報 ADC 原始數值與執行聲光脈衝，避免雙邊邏輯打架。

---

## 二、硬體接線表（ESP32）

| 元件 | ESP32 腳位 | 模式 / 設定 | 用途說明 |
| --- | :---: | --- | --- |
| 太陽能板（正極訊號端） | `GPIO 34` | `ADC`（`ATTN_11DB`） | 偵測哨兵盒異常受光（暗處 ≈ 0，照光數值上升） |
| 蜂鳴器 | `GPIO 12` | `Pin.OUT` | 警報聲音輸出（0.15 秒脈衝） |
| LED / 燈泡（鎢絲燈） | `GPIO 14` | `Pin.OUT` | 警報燈光輸出（與蜂鳴器同步閃爍） |
| 電源與共地 | `5V/USB` / `GND` | 行動電源或 USB | 支援行動電源供電，太陽能板負極與各元件需共地 |

### ESP32 HTTP API（Port 80）

- `GET /adc`：回傳 JSON `{"adc": <int>}`（Pin 34 原始 ADC 讀值，範圍 `0~4095`）。
- `GET /alert`：觸發單次聲光脈衝（0.15 秒），回傳 `ALARM_OK`。
- `GET /alert?level=high`：觸發雙響聲光脈衝（用於 `HIGH_RISK`），回傳 `ALARM_OK`。

---

## 三、環境安裝

建議使用 Python 3.10+ 並建立獨立虛擬環境（若放在專案上層共用 `venv`，也可直接沿用）：

```powershell
# 1. 複製專案後進入程式目錄
cd <你的專案路徑>

# 2. 建立並啟用虛擬環境
python -m venv venv
.\venv\Scripts\Activate.ps1

# 3. 安裝核心依賴（僅含 ONNX Runtime、OpenCV、NumPy、Requests 與 mpremote，免裝 PyTorch）
python -m pip install -r requirements.txt
```

### `yolov8n.onnx` 模型位置說明

- 預設會讀取**上一層目錄**的 `../yolov8n.onnx`（避免重複複製約 12MB 模型檔）。
- 若模型放在其他路徑，可在 `.env` 修改 `MODEL_PATH`，或啟動時加上 `--model <模型路徑>`。
- 若尚未取得 `yolov8n.onnx`，可自行使用 Ultralytics 將 `yolov8n.pt` 匯出為 ONNX（`imgsz=640`）。

---

## 四、ESP32 燒錄步驟（MicroPython）

前提：ESP32 已預先燒錄 MicroPython 韌體，並透過 USB 接上電腦。

1. **建立 Wi-Fi 設定檔**（複製範本後填入 **2.4GHz** Wi-Fi 名稱與密碼）：
   ```powershell
   copy secrets.py.example secrets.py
   ```
   編輯 `secrets.py`：
   ```python
   WIFI_SSID = "你的2.4GHz熱點名稱"
   WIFI_PASS = "你的Wi-Fi密碼"
   ```
   > 切勿將 `secrets.py` 提交至 GitHub（已列入 `.gitignore`）。

2. **查詢 ESP32 COM 埠**：
   ```powershell
   python -m mpremote devs
   ```
   記下輸出中的連接埠（例如 `COM3`）。

3. **上傳程式並重啟**：
   ```powershell
   python -m mpremote connect COM3 cp secrets.py :secrets.py + cp esp32_main.py :main.py + reset
   ```

4. **確認連網與取得 IP**：
   使用 `mpremote` 或序列埠監控工具查看開機訊息，連上 Wi-Fi 後會印出：
   ```text
   Wi-Fi Connected! ESP32 IP: <ESP32_IP>
   Endpoints: GET /adc | GET /alert[?level=high]
   HTTP Server started on http://<ESP32_IP>:80
   ```
   可直接以瀏覽器或 `curl` 測試：
   ```powershell
   curl http://<ESP32_IP>/adc
   curl http://<ESP32_IP>/alert
   ```

---

## 五、筆電端設定與啟動

### 1. 建立 `.env` 設定檔

```powershell
copy .env.example .env
```

重要欄位說明：

| 欄位 | 預設 / 範例 | 說明 |
| --- | --- | --- |
| `RUN_MODE` | `full` | `full` 為雙訊號完整版；`mvp` 為單訊號最小可動版 |
| `MODEL_PATH` | `../yolov8n.onnx` | YOLOv8 ONNX 模型路徑 |
| `VIDEO_SOURCE` | `0` | `0` 為筆電鏡頭；可填舊手機 IP Webcam `http://<手機IP>:8080/video` 或影片檔 |
| `PERSON_CONF_THRESHOLD` | `0.35` | 人體偵測信心度門檻 |
| `ALERT_COOLDOWN_SEC` | `2.0` | LINE 推播與 ESP32 聲光冷卻時間（秒） |
| `ESP32_IP` | 留空或 `<IP>` | **留空**：啟用鍵盤 `l` 鍵模擬。**填入佔位或任意同網段 IP**：啟動時自動透過 ARP 與區網掃描尋找 ESP32 |
| `ADC_THRESHOLD` | `900` | 受光防拆門檻（實測：暗處 `0` / 微光 `522` / 全亮 `1328`） |
| `CSV_LOG_PATH` | `test_results.csv` | 測試紀錄輸出檔（`utf-8-sig` 編碼，Excel 開啟不亂碼） |
| `LINE_CHANNEL_ACCESS_TOKEN` | 留空 | LINE Messaging API Channel access token |
| `LINE_USER_ID` | 留空 | 接收通知的 LINE User ID（**任一欄留空即自動進入 `dry_run` 模式**） |

### 2. 啟動程式

```powershell
# 完整版（雙訊號融合 + LINE / dry_run + ESP32 自動偵測 + CSV 紀錄）
python sentinel.py

# 常用 CLI 覆蓋參數範例（使用筆電鏡頭測試）
python sentinel.py --mode full --source 0 --adc-threshold 900

# 單訊號最小可動版（MVP：僅做人體偵測並於 Shell 印出）
python sentinel.py --mode mvp --source 0
```

> 若使用與本專案相同的上層共用 `venv`，可將上述 `python` 改為 `..\venv\Scripts\python.exe`。

### 3. ESP32 IP 自動偵測機制

當 `.env` 或 `--esp32-ip` 有填入 IP 時，啟動流程如下：
1. 先測試設定的 `ESP32_IP`（`GET /adc`，timeout `1.0s`）。
2. 若熱點重開導致 IP 變動連不上，先執行 `arp -a` 解析同 `/24` 網段的動態 IPv4（並發 `4`、timeout `0.8s`），找到即印出 `[自動偵測] 從 ARP 找到 ESP32: <新IP>`。
3. 若 ARP 表尚未有紀錄，fallback 改用低並發（`max_workers=8`、timeout `1.0s`）掃描同網段 `.1~254`。

### 4. 操作按鍵（點選 OpenCV 視窗後按下）

- `l`：切換模擬 `light_tamper`（僅於未設定 `ESP32_IP` 時生效；已接實體硬體時會由 `/adc` 自動判定）。
- `r`：於終端機互動輸入條件、受測者匿名代號（勿填真名）、標準答案與備註，追加一筆至 `test_results.csv`。
- `q`：安全停止背景輪詢並退出程式。

### 5. LINE `dry_run` 模式

當 `LINE_CHANNEL_ACCESS_TOKEN` 或 `LINE_USER_ID` 任一欄位留空時，系統不會送出真實 HTTP 推播，改為在終端機印出：
```text
[LINE dry_run] 【租屋處出門哨兵警報】...
```
方便開發與離線 Demo 驗證邏輯。

---

## 六、目錄檔案說明

| 檔案 | 用途 | 是否上傳 Git |
| --- | --- | :---: |
| `sentinel.py` | 筆電端主程式（YOLOv8 ONNX、ARP 自動偵測、ADC 輪詢、警報融合） | ✅ |
| `esp32_main.py` | ESP32 MicroPython 韌體（上傳為裝置端 `:main.py`） | ✅ |
| `fusion_rules.py` | 雙訊號 `if-else` 融合規則（4 種狀態） | ✅ |
| `line_notifier.py` | LINE Messaging API Push 模組（含冷卻與 `dry_run`） | ✅ |
| `csv_logger.py` | CSV 測試紀錄器（`utf-8-sig`） | ✅ |
| `requirements.txt` | 核心 Python 依賴清單 | ✅ |
| `.env.example` / `secrets.py.example` | 環境變數與 Wi-Fi 帳密範本 | ✅ |
| `.env` / `secrets.py` / `*.csv` / `venv/` | 個人金鑰、Wi-Fi 密碼、測試紀錄、虛擬環境 | ❌ 已於 `.gitignore` 排除 |

---

## 七、疑難排解

### 1. ESP32 連不上熱點或與筆電不通
- **2.4GHz 限制**：ESP32 僅支援 **2.4GHz Wi-Fi**，不支援 5GHz。使用手機開熱點時，請確認「最大化相容性（2.4GHz）」已開啟。
- **同網段確認**：筆電、舊手機（IP Webcam）與 ESP32 必須連到同一個熱點或路由器。
- **多網卡／VPN 干擾**：若電腦有啟用 Tailscale、WSL 或其他 VPN，可能影響自動偵測取得預設網卡；可先暫停 VPN 或直接將正確 IP 填入 `.env` 的 `ESP32_IP`。

### 2. 太陽能板誤報或沒反應（ADC 門檻校正）
1. 在瀏覽器或終端機連續讀取 `http://<ESP32_IP>/adc`，分別記錄三種狀態的數值（以本專案實測為例）：
   - **暗處（蓋住或關燈）**：約 `0`
   - **環境微光（室內常態光）**：約 `522`
   - **全亮（開燈／手電筒／拆盒直射）**：約 `1328`
2. 將 `ADC_THRESHOLD` 設在「環境微光」與「全亮」之間（例如 `900`），即可有效過濾微光誤報並穩定偵測受光防拆。

### 3. LINE 推播回傳 HTTP `400`
- 檢查 `to` 欄位（對應 `.env` 的 `LINE_USER_ID`）：必須是 Messaging API 專用的 **User ID**（通常為 `U` 開頭的 33 碼字串），**不可**填成個人搜尋用的 LINE ID 或手機號碼。
- 確認 `LINE_CHANNEL_ACCESS_TOKEN` 沒有多餘的引號、空白或換行。
- 確認接收通知的帳號已先加該 LINE Official Account（Bot）為好友且未封鎖。

### 4. 找不到 `yolov8n.onnx` 或影像來源無法開啟
- 確認 `MODEL_PATH` 指向有效的 `.onnx` 檔案（預設為上層目錄 `../yolov8n.onnx`）。
- 舊手機串流請確認 IP Webcam App 已按下 **Start server**，網址格式為 `http://<手機IP>:8080/video`。
