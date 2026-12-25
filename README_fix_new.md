# 租屋處出門哨兵（Rental Security Sentry）

結合 **YOLOv8n ONNX 人體偵測**、**ESP32 太陽能板受光防拆**、**雙訊號融合判斷** 與 **LINE Messaging API 推播** 的簡易安防原型系統。程式支援透過 **ARP 與區網自動偵測** 尋找 ESP32 IP，降低更換熱點或重開機後的設定成本；未填入 LINE 金鑰或未設定 `ESP32_IP` 時，亦可自動降級為 `dry_run` 或鍵盤模擬模式。

---

## 1. 資料夾結構與檔案用途

```text
fix_new/
├── pc_app/                   # 電腦端主程式與設定
│   ├── sentinel.py           # 主程式（YOLO 推論、IP 自動偵測、/adc 輪詢、/alert 觸發、CSV 紀錄）
│   ├── fusion_rules.py       # 雙訊號融合規則 evaluate_state(person_detected, light_tamper)
│   ├── line_notifier.py      # LINE Messaging API 推播模組（含冷卻控制與 dry_run 降級）
│   ├── csv_logger.py         # CSV 測試紀錄器（utf-8-sig 編碼，預設輸出至 ../test_results.csv）
│   ├── .env.example          # 電腦端環境變數範本
│   └── .env                  # 本機設定檔（切勿上傳、分享或打包進繳交 zip）
├── esp32/                    # ESP32 韌體與 Wi-Fi 設定
│   ├── esp32_main.py         # MicroPython 韌體（提供 GET /adc 與 GET /alert[?level=high]）
│   ├── secrets.py.example    # ESP32 Wi-Fi 帳密範本
│   └── secrets.py            # 本機 Wi-Fi 設定檔（切勿上傳、分享或打包進繳交 zip）
├── test_results.csv          # 原始測試紀錄表（匿名代號 A／B，不含真名）
├── requirements.txt          # 電腦端核心依賴套件清單
├── .gitignore                # 排除 .env、secrets.py、*.csv、__pycache__/ 等
└── README_fix_new.md         # 本說明文件
```

---

## 2. 環境與模型準備

* **Python 套件**：直接沿用上層目錄既有的 `..\venv`，或自行建立虛擬環境後安裝 `requirements.txt`：
  ```powershell
  pip install -r requirements.txt
  ```
* **模型檔案（`yolov8n.onnx`）**：
  * `pc_app/sentinel.py` 預設讀取上兩層目錄的 `../../yolov8n.onnx`（即 `Surveillance_Box\yolov8n.onnx`），避免重複複製大型模型檔。
  * **如何取得／放置**：可直接使用作者提供的 `yolov8n.onnx` 放到 `Surveillance_Box\` 根目錄，或自行從 YOLOv8n 權重匯出 ONNX 檔後放入該位置；若改放其他路徑，啟動時加上 `--model <模型路徑>`，或在 `pc_app/.env` 填入 `MODEL_PATH=<模型路徑>`。
* **硬體與網路**：ESP32（含太陽能板、蜂鳴器、LED／燈泡）、舊手機（安裝 IP Webcam App）、電腦端；三者需連線至同一組 **2.4 GHz Wi-Fi 或手機熱點**（ESP32 不支援 5 GHz）。

### 硬體與配備清單

| 類別 | 必備／選配 | 說明與用途 |
| --- | --- | --- |
| 電腦／筆電 | 必備 | 執行 `pc_app/sentinel.py` 與 YOLOv8n ONNX 推論（支援 Windows PowerShell 與 Python）。 |
| 舊手機（無線鏡頭） | 必備（可暫代） | 安裝 **IP Webcam** App 開啟串流（`http://<PHONE_IP>:8080/video`）；無手機可加 `--source 0` 改用筆電鏡頭。 |
| 網路／熱點 | 必備 | 需為 **2.4 GHz Wi-Fi**，電腦、舊手機與 ESP32 位於同一區網。 |
| ESP32 開發板 | 必備 | 燒錄 MicroPython 韌體（`esp32/esp32_main.py`），提供 `/adc` 與 `/alert` 端點。 |
| 太陽能板 | 必備 | 接於 **Pin 34（ADC）**，作為受光防拆感測器。 |
| 蜂鳴器、LED／燈泡 | 必備 | 分別接於 **Pin 12** 與 **Pin 14**，觸發警報時發出聲光提示。 |
| 哨兵盒（遮光外殼） | 必備 | 包覆 ESP32 與太陽能板維持暗處基準；掀蓋或照光時觸發 `light_tamper`。 |
| 供電與線材 | 必備 | USB 電源線／行動電源（ESP32 供電）、杜邦線、舊手機充電線。 |
| 手電筒／補光燈 | 選配 | 測試 `TAMPER_ONLY` 與 `HIGH_RISK` 情境時用來模擬異常受光。 |

---

## 3. ESP32 接線與燒錄

### 硬體腳位

| 腳位 | 連接元件 | 用途 |
| --- | --- | --- |
| Pin 34 | 太陽能板（ADC，11dB） | 讀取環境光／異常受光數值 |
| Pin 12 | 蜂鳴器 | 觸發警報音（雙觸發為雙響） |
| Pin 14 | 燈泡／LED | 觸發警報燈號 |

### 燒錄步驟

1. 在 `fix_new/` 根目錄複製設定範本並填入 2.4 GHz Wi-Fi／熱點的 `WIFI_SSID` 與 `WIFI_PASS`：
   ```powershell
   copy esp32\secrets.py.example esp32\secrets.py
   ```
2. 使用 `mpremote` 將 `esp32/secrets.py`（存為 `:secrets.py`）與 `esp32/esp32_main.py`（存為 `:main.py`）上傳至 ESP32：
   ```powershell
   mpremote cp esp32\secrets.py :secrets.py
   mpremote cp esp32\esp32_main.py :main.py
   ```
3. ESP32 通電連網後會開啟 Port 80 HTTP 伺服器，提供兩個端點：
   * `GET /adc`：回傳 `{"adc": <int>}`（Pin 34 原始數值）。
   * `GET /alert`：觸發聲光警報（加上 `?level=high` 為雙響），回傳 `ALARM_OK`。

---

## 4. 設定與啟動步驟

### 初次設定（在 `fix_new/` 根目錄執行）

```powershell
cd <專案資料夾路徑>\fix_new
copy pc_app\.env.example pc_app\.env
```

編輯 `pc_app/.env` 填入參數（若 `MODEL_PATH=`、`CSV_LOG_PATH=` 等欄位留空，新版 `sentinel.py` 會自動回退預設值）：

* `VIDEO_SOURCE`：舊手機 IP Webcam 串流網址（如 `http://<PHONE_IP>:8080/video`），或填 `0` 使用筆電鏡頭。
* `ESP32_IP`：填入 ESP32 IP（或同網段任意佔位 IP 以啟動自動偵測）。**若完全留空，程式會進入鍵盤 `l` 鍵模擬受光模式。**
* `ADC_THRESHOLD`：受光防拆門檻，預設 **`900`**（實測盒內暗處約 `0~581`、強光直射約 `1151~1941`）。
* `LINE_CHANNEL_ACCESS_TOKEN` / `LINE_USER_ID`：選填；任一欄位留空時自動降級為 `dry_run` 純終端機輸出模式。

### LINE Messaging API 取得步驟（選配，3 步）

1. 登入 **LINE Developers Console**，建立 Provider 與一個 **Messaging API** Channel，將該官方帳號加為手機 LINE 好友。
2. 在 **Messaging API** 分頁下方點選 **Issue**，取得 **Channel access token (long-lived)** 填入 `LINE_CHANNEL_ACCESS_TOKEN`。
3. 在 **Basic settings** 分頁最下方複製 **Your user ID**（`U` 開頭字串）填入 `LINE_USER_ID`。

### 啟動指令（皆在 `fix_new/` 根目錄執行）

**日常啟動（讀取 `pc_app/.env` 內的手機串流與 ESP32 設定）：**
```powershell
..\venv\Scripts\python.exe pc_app\sentinel.py
```

**臨時改用筆電鏡頭測試：**
```powershell
..\venv\Scripts\python.exe pc_app\sentinel.py --source 0
```

**最小可動版本（MVP，單一訊號 → 終端機印出）：**
```powershell
..\venv\Scripts\python.exe pc_app\sentinel.py --mode mvp --source 0
```

---

## 5. ESP32 IP 自動偵測機制

為避免手機熱點重開或路由器重新分配 IP 導致連線中斷，`pc_app/sentinel.py` 啟動時會依序執行：

1. 先測試 `pc_app/.env` 設定的 `ESP32_IP`（`GET /adc`，`timeout=1.0`），成功即直接使用。
2. 若失敗，讀取本機 `arp -a` 動態裝置清單（排除本機 IP 與 `.255` 廣播位址，相容英文 `dynamic` 與繁中 `動態`），以低並發（`max_workers=4`、`timeout=0.8`）探測 `/adc`。
3. 若 ARP 表尚未記錄該裝置，再以低並發（`max_workers=8`、`timeout=1.0`）掃描同 `/24` 網段 `.1~254` 作為備援。

> 找到的 IP 僅套用於本次執行，不會自動覆寫 `pc_app/.env`。

---

## 6. 操作按鍵說明

請先**點選 OpenCV 預覽視窗**確保視窗取得焦點後再按鍵：

* `l`：僅在未設定 `ESP32_IP` 時有效，切換模擬 ESP32 受光防拆狀態（`True` / `False`）。
* `r`：在**終端機（PowerShell）**互動輸入測試條件、匿名受測者代號（`A`、`B`）、標準答案與備註，寫入一筆紀錄至根目錄 `test_results.csv`。（輸入期間畫面會暫停，按 Enter 送出後恢復。）
* `q`：結束程式。

---

## 7. 雙訊號判斷規則與預設參數

| `person_detected` | `light_tamper` | 輸出狀態 | 是否觸發通知 |
| --- | --- | --- | --- |
| `False` | `False` | 正常 (`NORMAL`) | 否 |
| `True` | `False` | 有人 (`PERSON_ONLY`) | 是（單響） |
| `False` | `True` | 異常受光防拆 (`TAMPER_ONLY`) | 是（單響） |
| `True` | `True` | 高風險雙觸發 (`HIGH_RISK`) | 是（雙響 `?level=high`） |

* `PERSON_CONF_THRESHOLD`（`--conf`）：預設 **`0.35`**
* `ALERT_COOLDOWN_SEC`（`--cooldown`）：預設 **`2.0`** 秒
* `ADC_THRESHOLD`（`--adc-threshold`）：預設 **`900`**

---

## 8. 隱私、安全、已知限制與 AI 協作

* **金鑰與隱私**：`pc_app/.env`、`esp32/secrets.py` 與 `*.csv` 皆已列入 `.gitignore`；繳交壓縮檔與公開儲存庫**切勿包含**個人 LINE 金鑰、Wi-Fi 密碼或真人姓名。CSV 僅填匿名代號（`A`、`B`），資料僅存於本機與課程平台，評分結束後刪除。
* **已知限制與初測現況**：ESP32 僅支援 **2.4 GHz Wi-Fi**。2026-12-22 受測者 `A` 初測 21 筆（`test_results.csv`）：正常 5/5 零誤報、整體準確率 52.38%（漏報 10、誤報 0）。遠距離、坐姿／歪斜或光線不足可能造成 YOLO 漏報；局部遮擋或弱光低於門檻 `900` 可能造成防拆端漏報。
* **教學原型聲明**：本作品為課程教學研究原型，非醫療器材亦非商業認證安防設備，不可作為人身安全唯一保障。
* **生成式 AI 協作說明**：本專題於程式除錯（`sentinel.py`／ARP 自動偵測／`.env` 預設值防護）、目錄重構、文件排版與簡報草稿中使用生成式 AI 協作；實測數據皆來自真實硬體紀錄，作者能解釋每一行程式。






## 更新紀錄：2026-12-24

### 1. 新增 Meshtastic LoRa 雙重通知模組
- **新增檔案**：`pc_app/lora_notifier.py`
  - 自動讀取 `pc_app/.env` 參數：`LORA_ENABLED`（預設 `true`）、`LORA_PORT`（預設 `COM6`）、`LORA_CHANNEL_INDEX`（預設 `0`）、`LORA_COOLDOWN_SEC`（預設 `30`）。
  - 採非同步執行緒（`daemon=True`）與非阻塞 `_send_lock` 防止併發搶佔 `COM6`；斷線或未接節點時僅印出 `[LoRa 警告]`，不阻塞 YOLO 主迴圈與 LINE 通知。
  - 訊息採精簡格式（含時間戳、狀態、信心度／ADC），長度控制在 **103 bytes UTF-8** 以內。
- **更新檔案**：`pc_app/sentinel.py`、`pc_app/.env.example`、`requirements.txt`（新增 `meshtastic==2.7.11`）。

### 2. 新增鏡頭離線降級、獨立提醒冷卻與背景自動重連
- **修改檔案**：`pc_app/sentinel.py`（ESP32 端 `main.py` 無需更動）
- **純防拆降級**：啟動時無法開啟影像或執行期間連續讀取失敗超過 **5 秒**，不結束程式，自動切換為 `person_detected = False` 的純防拆模式，持續輪詢 ESP32 `/adc` 並正常觸發 `TAMPER_ONLY`、LINE、LoRa 與 `/alert`。
- **獨立系統通知冷卻**：
  - `CAMERA_ALERT_COOLDOWN_SEC` 預設 **1800 秒（30 分鐘）**，亦支援 CLI 參數 `--camera-alert-cooldown` 覆蓋。
  - 離線發送 `[系統] 鏡頭未連線，已降級為純防拆模式`，恢復後發送 `[系統] 鏡頭已恢復連線`，且與人員／防拆警報冷卻互不干擾。
- **背景自動重連**：透過 `CameraReconnector` 每 **10 秒**於背景嘗試重連並驗證有效畫面，成功後自動切回完整 YOLO 模式。

### 3. 實體硬體聯調與排錯紀錄
- **硬體配置**：
  - ESP32 哨兵盒：`10.55.102.170`（`COM3`，MicroPython HTTP Server）
  - 電腦端 LoRa：`T19`（`COM6`）
  - 手機端 LoRa：`T24_806e`（藍牙連線 Meshtastic App）
- **已排除問題**：
  - 修正 `pc_app/.env` 中 `ESP32_IP` 格式錯誤（`213.555.102.170` → `10.55.102.170`）。
  - 驗證 `http://10.55.102.170/alert?level=high` 聲光動作與 `sentinel.py` 觸發邏輯皆正常。
- **日常啟動指令**（於 `fix_new` 目錄下執行）：
  ```powershell
  ..\venv\Scripts\python.exe pc_app\sentinel.py