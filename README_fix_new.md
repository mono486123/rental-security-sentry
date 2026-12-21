# 租屋處出門哨兵（fix_new 期末重構版）

本資料夾為**不修改原檔**前提下建立的期末架構版本，直接沿用上層目錄既有的 `venv` 與 `../yolov8n.onnx`，免複製大型模型檔。可透過 `ESP32_IP` 接通實體租屋處哨兵盒（輪詢 `/adc` 並觸發 `/alert`）；未設定 `ESP32_IP` 時亦可用鍵盤模擬跑通完整流程。

## 1. 檔案清單與用途

- `sentinel.py`：主程式（整合 YOLOv8 ONNX 人體偵測、MVP/完整雙模式、ESP32 `/adc` 背景輪詢或鍵盤模擬受光、`/alert` 非同步聲光警報）。
- `esp32_main.py`：ESP32 MicroPython 韌體（讀取 `secrets.py`，提供 `GET /adc` 與 `GET /alert[?level=high]`；防拆判斷統一交由電腦端融合）。
- `secrets.py.example` / `secrets.py`：ESP32 Wi-Fi 帳密設定範本與本機設定檔（**勿提交或繳交 `secrets.py`**）。
- `fusion_rules.py`：雙訊號融合規則 `evaluate_state(person_detected, light_tamper)`（純 `if-else`，輸出 4 種狀態：正常／有人／異常受光防拆／高風險雙觸發）。
- `line_notifier.py`：LINE Messaging API（Push Message）推播模組，含冷卻時間；未填金鑰時自動降級為 `dry_run` 純 Shell 印出。
- `csv_logger.py`：CSV 測試紀錄器，採 `utf-8-sig` 編碼（Excel 開啟中文不亂碼），欄位對應 w15 期末規定。
- `.env.example`：環境變數設定範本（複製成 `.env` 後填寫，**勿打包繳交 `.env`**）。

## 2. 環境需求

沿用上層 `C:\Users\11501\Downloads\esptool\Surveillance_Box\venv`（已含 `onnxruntime`、`opencv-python`、`numpy`、`requests`），不需要額外安裝 `python-dotenv`。

## 3. 執行步驟

先切換到 `fix_new` 資料夾（建議先複製一份設定檔）：

```powershell
cd C:\Users\11501\Downloads\esptool\Surveillance_Box\fix_new
copy .env.example .env
```

### A. 12/23 最小可動版本（MVP：單一訊號 → Shell 印出）

```powershell
..\venv\Scripts\python.exe sentinel.py --mode mvp --source 0
```

### B. 期末完整版（雙訊號融合 + 鍵盤模擬受光 + LINE dry_run + CSV）

```powershell
..\venv\Scripts\python.exe sentinel.py --mode full --source 0 --conf 0.35 --cooldown 2.0
```

若改用手機串流或測試影片，只需替換 `--source`：

```powershell
# 手機串流
..\venv\Scripts\python.exe sentinel.py --mode full --source http://<PHONE_IP>:8080/video

# 測試影片檔
..\venv\Scripts\python.exe sentinel.py --mode full --source path\to\test.mp4
```

## 4. 連接實體 ESP32 哨兵盒

1. 在 `fix_new/secrets.py` 填入 Wi-Fi 帳密（`WIFI_SSID`、`WIFI_PASS`）。
2. 將 `secrets.py` 與 `esp32_main.py`（上傳為裝置端 `main.py`）燒錄至 ESP32。
3. ESP32 連上 Wi-Fi 後會在 Shell 印出 IP，並提供：
   - `GET /adc`：回傳 Pin 34 太陽能板 ADC 原始數值（JSON: `{"adc": <int>}`）。
   - `GET /alert`：觸發 Pin 12 蜂鳴器與 Pin 14 燈泡聲光警報（`?level=high` 雙響），回傳 `ALARM_OK`。
4. 在 `.env` 設定 `ESP32_IP=<ESP32_IP>`（可選調 `ADC_THRESHOLD`，預設 `400`），或啟動時加上 `--esp32-ip <ESP32_IP>`；未設定時保留鍵盤 `l` 鍵模擬模式。

## 5. 操作按鍵說明（點選預覽視窗後按鍵）

- `l`：未設定 `ESP32_IP` 時，切換模擬 ESP32 太陽能板異常受光狀態（`light_tamper` `True` / `False`）。
- `r`：在 Shell 互動輸入測試條件、受測者代號（**不可填真名**）、標準答案與備註，立即追加一筆至 `test_results.csv`。
- `q`：結束程式。

## 6. 雙訊號判斷規則與參數說明

| `person_detected` | `light_tamper` | 輸出狀態 | 是否觸發通知 |
| --- | --- | --- | --- |
| `False` | `False` | 正常 (`NORMAL`) | 否 |
| `True` | `False` | 有人 (`PERSON_ONLY`) | 是 |
| `False` | `True` | 異常受光防拆 (`TAMPER_ONLY`) | 是 |
| `True` | `True` | 高風險雙觸發 (`HIGH_RISK`) | 是 |

- 預設信心度門檻 `--conf 0.35`（沿用期中 `test_phone_yolo.py` 設定，可在 `.env` 用 `PERSON_CONF_THRESHOLD` 調整）。
- 預設推播冷卻 `--cooldown 2.0` 秒（沿用期中冷卻設定，可在 `.env` 用 `ALERT_COOLDOWN_SEC` 調整）。
- 預設太陽能板防拆門檻 `--adc-threshold 400`（可在 `.env` 用 `ADC_THRESHOLD` 調整）。

## 7. LINE Messaging API 設定（選配）

1. 到 LINE Developers Console 建立 Messaging API Channel，取得 **Channel access token** 與自己的 **User ID**。
2. 填入本機 `.env` 的 `LINE_CHANNEL_ACCESS_TOKEN` 與 `LINE_USER_ID`。
3. 任一欄位留空時，程式會自動以 `[LINE dry_run]` 在 Shell 印出推播內容，不影響測試。

## 8. 隱私、安全與已知限制

- **隱私**：CSV 紀錄只存匿名受測者代號（如 `A`、`B`），不儲存人臉影像或真實姓名。
- **金鑰安全**：Token、Wi-Fi 帳密與 IP 皆由 `.env`、`secrets.py` 或 CLI 參數注入；繳交壓縮檔前請確認排除 `.env`、`secrets.py` 與任何硬編碼密碼（原根目錄 `main.py` 含舊 Wi-Fi 密碼，繳交時請移除或遮蔽）。
- **限制**：本系統為教學原型，未連接實體 ESP32 時 `light_tamper` 由鍵盤模擬；強背光、人物遠距離或部分遮擋時可能造成 YOLO 漏報，環境反光或閃燈可能造成太陽能板誤報。
- **AI 協作註記**：本資料夾程式骨架與文件初稿由 Gemini 協助重構產生，發表前請確認能解釋每一行邏輯與參數設定。
