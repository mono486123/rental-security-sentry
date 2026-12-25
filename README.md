\# 租屋處出門哨兵（Rental Security Sentry）



結合 \*\*YOLOv8n ONNX 人體偵測\*\*、\*\*ESP32 太陽能板受光防拆\*\*、\*\*雙訊號融合判斷\*\* 與 \*\*LINE Messaging API 推播\*\* 的簡易安防原型系統。程式支援透過 \*\*ARP 與區網自動偵測\*\* 尋找 ESP32 IP，降低更換熱點或重開機後的設定成本；未填入 LINE 金鑰或未設定 `ESP32\_IP` 時，亦可自動降級為 `dry\_run` 或鍵盤模擬模式。



\---



\## 1. 資料夾結構與檔案用途



```text

rental-security-sentry/

├── pc\_app/                   # 電腦端主程式與設定

│   ├── sentinel.py           # 主程式（YOLO 推論、IP 自動偵測、/adc 輪詢、/alert 觸發、離線降級、CSV 紀錄）

│   ├── fusion\_rules.py       # 雙訊號融合規則 evaluate\_state(person\_detected, light\_tamper)

│   ├── line\_notifier.py      # LINE Messaging API 推播模組（含冷卻控制與 dry\_run 降級）

│   ├── lora\_notifier.py      # Meshtastic LoRa 備援通知模組（選配，預設 LORA\_ENABLED=false）

│   ├── csv\_logger.py         # CSV 測試紀錄器（utf-8-sig 編碼，預設輸出至 ../test\_results.csv）

│   ├── .env.example          # 電腦端環境變數範本

│   └── .env                  # 本機設定檔（已列入 .gitignore，切勿上傳或打包進繳交 zip）

├── esp32/                    # ESP32 韌體與 Wi-Fi 設定

│   ├── esp32\_main.py         # MicroPython 韌體（提供 GET /adc 與 GET /alert\[?level=high]）

│   ├── secrets.py.example    # ESP32 Wi-Fi 帳密範本

│   └── secrets.py            # 本機 Wi-Fi 設定檔（已列入 .gitignore，切勿上傳或打包進繳交 zip）

├── requirements.txt          # 電腦端核心依賴套件清單

├── .gitignore                # 排除 .env、secrets.py、\*.csv、\_\_pycache\_\_/ 等

└── README.md                 # 本說明文件



```



\---



\## 2. 環境與模型準備



\* \*\*Python 套件\*\*：建議建立虛擬環境（或沿用上層目錄既有的 `..\\venv`）後安裝 `requirements.txt`：

```powershell

python -m venv .venv

.\\.venv\\Scripts\\Activate.ps1

pip install -r requirements.txt



```





\* \*\*模型檔案（`yolov8n.onnx`）\*\*：

\* `pc\_app/sentinel.py` 預設讀取上兩層目錄的 `../../yolov8n.onnx`（即 `Surveillance\_Box\\yolov8n.onnx`），避免重複複製大型模型檔。

\* \*\*如何取得／放置\*\*：可自行從 YOLOv8n 權重匯出 ONNX 檔後放入該位置；若改放其他路徑，啟動時加上 `--model <模型路徑>`，或在 `pc\_app/.env` 填入 `MODEL\_PATH=<模型路徑>`。





\* \*\*硬體與網路\*\*：ESP32（含太陽能板、蜂鳴器、LED／燈泡）、舊手機（安裝 IP Webcam App）、電腦端；三者需連線至同一組 \*\*2.4 GHz Wi-Fi 或手機熱點\*\*（ESP32 不支援 5 GHz）。



\### 硬體與配備清單



| 類別 | 必備／選配 | 說明與用途 |

| --- | --- | --- |

| 電腦／筆電 | 必備 | 執行 `pc\_app/sentinel.py` 與 YOLOv8n ONNX 推論（支援 Windows PowerShell 與 Python）。 |

| 舊手機（無線鏡頭） | 必備（可暫代） | 安裝 \*\*IP Webcam\*\* App 開啟串流（`http://<PHONE\_IP>:8080/video`）；無手機可加 `--source 0` 改用筆電鏡頭。 |

| 網路／熱點 | 必備 | 需為 \*\*2.4 GHz Wi-Fi\*\*，電腦、舊手機與 ESP32 位於同一區網。 |

| ESP32 開發板 | 必備 | 燒錄 MicroPython 韌體（`esp32/esp32\_main.py`），提供 `/adc` 與 `/alert` 端點。 |

| 太陽能板 | 必備 | 接於 \*\*Pin 34（ADC）\*\*，作為受光防拆感測器。 |

| 蜂鳴器、LED／燈泡 | 必備 | 分別接於 \*\*Pin 12\*\* 與 \*\*Pin 14\*\*，觸發警報時發出聲光提示。 |

| 哨兵盒（遮光外殼） | 必備 | 包覆 ESP32 與太陽能板維持暗處基準；掀蓋或照光時觸發 `light\_tamper`。 |

| 供電與線材 | 必備 | USB 電源線／行動電源（ESP32 供電）、杜邦線、舊手機充電線。 |

| 手電筒／補光燈 | 選配 | 測試 `TAMPER\_ONLY` 與 `HIGH\_RISK` 情境時用來模擬異常受光。 |

| Meshtastic LoRa 雙節點 | 選配 | `T19`（PC 端）／`T24\_806e`（手機端），無網路備援測試用，主系統預設關閉。 |



\---



\## 3. ESP32 接線與燒錄



\### 硬體腳位



| 腳位 | 連接元件 | 用途 |

| --- | --- | --- |

| Pin 34 | 太陽能板（ADC，11dB） | 讀取環境光／異常受光數值 |

| Pin 12 | 蜂鳴器 | 觸發警報音（雙觸發為雙響） |

| Pin 14 | 燈泡／LED | 觸發警報燈號 |



\### 燒錄步驟



1\. 在專案根目錄複製設定範本並填入 2.4 GHz Wi-Fi／熱點的 `WIFI\_SSID` 與 `WIFI\_PASS`：

```powershell

copy esp32\\secrets.py.example esp32\\secrets.py



```





2\. 使用 `mpremote` 將 `esp32/secrets.py`（存為 `:secrets.py`）與 `esp32/esp32\_main.py`（存為 `:main.py`）上傳至 ESP32：

```powershell

mpremote cp esp32\\secrets.py :secrets.py

mpremote cp esp32\\esp32\_main.py :main.py



```





3\. ESP32 通電連網後會開啟 Port 80 HTTP 伺服器，提供兩個端點：

\* `GET /adc`：回傳 `{"adc": <int>}`（Pin 34 原始數值）。

\* `GET /alert`：觸發聲光警報（加上 `?level=high` 為雙響），回傳 `ALARM\_OK`。







\---



\## 4. 設定與啟動步驟



\### 初次設定（在專案根目錄執行）



```powershell

copy pc\_app\\.env.example pc\_app\\.env



```



編輯 `pc\_app/.env` 填入參數（若 `MODEL\_PATH=`、`CSV\_LOG\_PATH=` 等欄位留空，`sentinel.py` 會自動回退預設值）：



\* `VIDEO\_SOURCE`：舊手機 IP Webcam 串流網址（如 `http://<PHONE\_IP>:8080/video`），或填 `0` 使用筆電鏡頭。

\* `ESP32\_IP`：填入 ESP32 IP（或同網段任意佔位 IP 以啟動自動偵測）。\*\*若完全留空，程式會進入鍵盤 `l` 鍵模擬受光模式。\*\*

\* `ADC\_THRESHOLD`：受光防拆門檻，預設 \*\*`900`\*\*（實測盒內暗處約 `0\~581`、強光直射約 `1151\~1941`）。

\* `ALERT\_COOLDOWN\_SEC`：警報推播冷卻時間，預設 \*\*`8.0`\*\* 秒（防止短時間耗盡 LINE 免費額度）。

\* `CAMERA\_ALERT\_COOLDOWN\_SEC`：鏡頭離線提醒獨立冷卻時間，預設 \*\*`1800`\*\* 秒（30 分鐘）。

\* `LORA\_ENABLED`：是否啟用 LoRa 備援通知，預設 \*\*`false`\*\*。

\* `LINE\_CHANNEL\_ACCESS\_TOKEN` / `LINE\_USER\_ID`：選填；任一欄位留空時自動降級為 `dry\_run` 純終端機輸出模式。



\### LINE Messaging API 取得步驟（選配，3 步）



1\. 登入 \*\*LINE Developers Console\*\*，建立 Provider 與一個 \*\*Messaging API\*\* Channel，將該官方帳號加為手機 LINE 好友。

2\. 在 \*\*Messaging API\*\* 分頁下方點選 \*\*Issue\*\*，取得 \*\*Channel access token (long-lived)\*\* 填入 `LINE\_CHANNEL\_ACCESS\_TOKEN`。

3\. 在 \*\*Basic settings\*\* 分頁最下方複製 \*\*Your user ID\*\*（`U` 開頭字串）填入 `LINE\_USER\_ID`。



\### 啟動指令（皆在專案根目錄執行）



\*\*日常啟動（讀取 `pc\_app/.env` 內的手機串流與 ESP32 設定）：\*\*



```powershell

python pc\_app\\sentinel.py



```



\*\*臨時改用筆電鏡頭測試：\*\*



```powershell

python pc\_app\\sentinel.py --source 0



```



\*\*最小可動版本（MVP，單一訊號 → 終端機印出）：\*\*



```powershell

python pc\_app\\sentinel.py --mode mvp --source 0



```



\---



\## 5. ESP32 IP 自動偵測機制



為避免手機熱點重開或路由器重新分配 IP 導致連線中斷，`pc\_app/sentinel.py` 啟動時會依序執行：



1\. 先測試 `pc\_app/.env` 設定的 `ESP32\_IP`（`GET /adc`，`timeout=1.0`），成功即直接使用。

2\. 若失敗，讀取本機 `arp -a` 動態裝置清單（排除本機 IP 與 `.255` 廣播位址，相容英文 `dynamic` 與繁中 `動態`），以低並發（`max\_workers=4`、`timeout=0.8`）探測 `/adc`。

3\. 若 ARP 表尚未記錄該裝置，再以低並發（`max\_workers=8`、`timeout=1.0`）掃描同 `/24` 網段 `.1\~254` 作為備援。



> 找到的 IP 僅套用於本次執行，不會自動覆寫 `pc\_app/.env`。



\---



\## 6. 操作按鍵說明



請先\*\*點選 OpenCV 預覽視窗\*\*確保視窗取得焦點後再按鍵：



\* `l`：僅在未設定 `ESP32\_IP` 時有效，切換模擬 ESP32 受光防拆狀態（`True` / `False`）。

\* `r`：在終端機（PowerShell）互動輸入測試條件、匿名受測者代號（`A`、`B`）、標準答案與備註，寫入一筆紀錄至根目錄 `test\_results.csv`。（輸入期間畫面會暫停，按 Enter 送出後恢復。）

\* `q`：結束程式。



\---



\## 7. 雙訊號判斷規則與鎖定參數



| `person\_detected` | `light\_tamper` | 輸出狀態 | 是否觸發通知 |

| --- | --- | --- | --- |

| `False` | `False` | 正常 (`NORMAL`) | 否 |

| `True` | `False` | 有人 (`PERSON\_ONLY`) | 是（單響） |

| `False` | `True` | 異常受光防拆 (`TAMPER\_ONLY`) | 是（單響） |

| `True` | `True` | 高風險雙觸發 (`HIGH\_RISK`) | 是（雙響 `?level=high`） |



\* `PERSON\_CONF\_THRESHOLD`（`--conf`）：\*\*`0.35`\*\*

\* `ADC\_THRESHOLD`（`--adc-threshold`）：\*\*`900`\*\*

\* `ALERT\_COOLDOWN\_SEC`（`--cooldown`）：\*\*`8.0`\*\* 秒

\* `CAMERA\_ALERT\_COOLDOWN\_SEC`（`--camera-alert-cooldown`）：\*\*`1800`\*\* 秒（30 分鐘）

\* `LORA\_ENABLED`：\*\*`false`\*\*（日常關閉；LoRa 實測室內 2F＋遮蔽約 200 m，僅作延伸探討）



\---



\## 8. 隱私、安全、已知限制與 AI 協作



\* \*\*金鑰與隱私\*\*：`pc\_app/.env`、`esp32/secrets.py` 與 `\*.csv` 皆已列入 `.gitignore`；繳交壓縮檔與公開儲存庫\*\*切勿包含\*\*個人 LINE 金鑰、Wi-Fi 密碼或真人姓名。CSV 僅填匿名代號（`A`、`B`），資料僅存於本機與課程繳交區，評分結束後刪除。

\* \*\*實測現況與已知限制\*\*：

\* ESP32 僅支援 \*\*2.4 GHz Wi-Fi\*\*。

\* 合併實測結果 \*\*`n = 43`\*\*（受測者 `A` 21 筆＋受測者 `B` 22 筆自測模擬）：對 \*\*29\*\* 筆、漏報 \*\*14\*\* 筆、誤報 \*\*0\*\* 筆，整體準確率 \*\*67.44%\*\*、事件觸發召回率 \*\*21/33（63.64%）\*\*。

\* 遠距離、坐姿／歪斜、遮擋或室內全暗可能造成 YOLO 漏報；局部遮擋或弱光低於門檻 `900` 可能造成防拆端漏報。

\* 後續改進方向：將固定 `ADC\_THRESHOLD` 升級為開機基準值之動態差值門檻（ΔADC），並可評估加裝磁簧開關。





\* \*\*教學原型聲明\*\*：本作品為課程教學研究原型，非醫療器材亦非商業認證安防設備，不可作為人身安全唯一保障。

\* \*\*生成式 AI 協作聲明\*\*：

\* \*\*AI 協助部分\*\*：協助程式除錯與模組重構（`sentinel.py`、ARP 自動偵測、鏡頭離線降級與背景重連邏輯、`.gitignore` 資安檢查）、測試報告與文件排版。

\* \*\*作者親自完成部分\*\*：硬體組裝與接線、ESP32 實機燒錄、受測者 `A`／`B` 實際環境測試與 CSV 紀錄、LoRa 實地距離測試，以及最終系統驗證與口頭發表；作者能解釋每一行程式碼。







\---



\## 更新紀錄



\### 2026-12-25



\* 更新 `ALERT\_COOLDOWN\_SEC` 預設值為 `8.0` 秒、統一 `LORA\_ENABLED=false`（日常維持 Wi-Fi + LINE 推播）。

\* 同步合併測試結果基準（`n = 43`、67.44%、零誤報）與完整目錄結構（補列 `pc\_app/lora\_notifier.py`）。



\### 2026-12-24



\* \*\*新增 Meshtastic LoRa 雙重通知模組（`pc\_app/lora\_notifier.py`）\*\*：

\* 自動讀取 `pc\_app/.env` 參數：`LORA\_ENABLED`（預設已改為 `false`）、`LORA\_PORT`（預設 `COM6`）、`LORA\_CHANNEL\_INDEX`（預設 `0`）、`LORA\_COOLDOWN\_SEC`（預設 `30`）。

\* 採非同步執行緒（`daemon=True`）與非阻塞 `\_send\_lock` 防止併發搶佔 `COM6`；斷線或未接節點時僅印出 `\[LoRa 警告]`，不阻塞 YOLO 主迴圈與 LINE 通知。

\* 訊息採精簡格式（含時間戳、狀態、信心度／ADC），長度控制在 \*\*103 bytes UTF-8\*\* 以內。

\* 實測室內 2F＋車廂遮蔽上限約 \*\*200 m\*\*，目前作為延伸探討與選配保留。





\* \*\*新增鏡頭離線降級、獨立提醒冷卻與背景自動重連（`pc\_app/sentinel.py`）\*\*：

\* 啟動時無法開啟影像或執行期間連續讀取失敗超過 \*\*5 秒\*\*，不結束程式，自動切換為 `person\_detected = False` 的純防拆模式，持續輪詢 ESP32 `/adc` 並正常觸發 `TAMPER\_ONLY`、LINE 與 `/alert`。

\* `CAMERA\_ALERT\_COOLDOWN\_SEC` 預設 \*\*1800 秒（30 分鐘）\*\*，與人員／防拆警報冷卻互不干擾。

\* 透過 `CameraReconnector` 每 \*\*10 秒\*\*於背景嘗試重連並驗證有效畫面，成功後自動切回完整 YOLO 模式。





\* \*\*實體硬體聯調與排錯紀錄\*\*：

\* 硬體配置：ESP32 哨兵盒（`COM3`，MicroPython HTTP Server）、電腦端 LoRa `T19`（`COM6`）、手機端 LoRa `T24\_806e`。

\* 修正 `pc\_app/.env` 中 `ESP32\_IP` 格式錯誤並驗證 `/alert?level=high` 聲光觸發正常。







```



貼進去存成 \*\*`README.md`\*\*（順便刪掉舊的 `README\_fix\_new.md`）推上 GitHub 就全部完成了！



```

