"""租屋處出門哨兵 — 主程式（支援實體 ESP32 連線與電腦模擬雙模式）。

支援兩種執行模式：
- mvp  （12/23 最小可動版本）：單一訊號（YOLOv8 ONNX 偵測人）→ 判斷 → Shell 清楚印出狀態。
- full （期末完整版，預設）：雙訊號融合（影像 + ESP32 太陽能板 ADC 輪詢／鍵盤模擬）→ LINE 推播（含冷卻）→ ESP32 聲光警報 → CSV 紀錄。

模型檔預設直接讀取上兩層 ../../yolov8n.onnx，不複製大檔案。
"""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import locale
import os
import re
import socket
import subprocess
import threading
import time
import cv2
import numpy as np
import onnxruntime as ort
import requests

from csv_logger import DEFAULT_CSV_PATH, TestCsvLogger
from fusion_rules import evaluate_state
from line_notifier import LineNotifier
from lora_notifier import LoraNotifier

# 取得目前檔案所在資料夾（fix_new/pc_app/），用來穩定計算相對路徑
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_ENV_PATH = os.path.join(BASE_DIR, ".env")
DEFAULT_MODEL_PATH = os.path.normpath(os.path.join(BASE_DIR, "..", "..", "yolov8n.onnx"))
DEFAULT_ADC_THRESHOLD = 900  # 實測盒內暗處 0~581、強光直射 1151~1941，取保守值 900
DEFAULT_CAMERA_FAIL_TIMEOUT_SEC = 5.0
DEFAULT_CAMERA_RECONNECT_INTERVAL_SEC = 10.0
DEFAULT_CAMERA_ALERT_COOLDOWN_SEC = 1800.0
CAMERA_OFFLINE_MSG = "[系統] 鏡頭未連線，已降級為純防拆模式"
CAMERA_RECOVERED_MSG = "[系統] 鏡頭已恢復連線"


def _env_str(key: str, default: str) -> str:
    """讀取環境變數；若未設定或為空字串，一律回退至預設值。"""
    val = os.getenv(key)
    if val is None or val.strip() == "":
        return default
    return val.strip()


def _env_int(key: str, default: int) -> int:
    """讀取整數環境變數；若未設定或為空字串，回退至預設值。"""
    raw = _env_str(key, "")
    return int(raw) if raw else int(default)


def _env_float(key: str, default: float) -> float:
    """讀取浮點數環境變數；若未設定或為空字串，回退至預設值。"""
    raw = _env_str(key, "")
    return float(raw) if raw else float(default)


def load_env_file(env_path: str = DEFAULT_ENV_PATH) -> None:
    """用純 Python 標準函式庫讀取 .env（免安裝 python-dotenv）。

    已經存在於系統環境變數的值不會被 .env 覆蓋。
    """
    if not os.path.exists(env_path):
        return
    with open(env_path, mode="r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


def parse_video_source(source_str: str):
    """將 '0'、'1' 等純數字轉成整數（筆電鏡頭索引），其餘視為串流網址或影片檔路徑。"""
    s = str(source_str).strip()
    return int(s) if s.isdigit() else s


def is_stream_source(source) -> bool:
    """判斷是否為網路串流來源（HTTP / HTTPS / RTSP）。"""
    return isinstance(source, str) and source.lower().startswith(("http://", "https://", "rtsp://"))


def open_video_capture(source):
    """嘗試開啟影像來源；失敗時釋放資源並回傳 None。"""
    cap = cv2.VideoCapture(source)
    if is_stream_source(source):
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    if not cap.isOpened():
        cap.release()
        return None
    return cap


class CameraReconnector:
    """離線期間以背景執行緒定期嘗試重連攝影機，避免阻塞防拆輪詢與主迴圈。"""

    def __init__(self, source, interval_sec: float = DEFAULT_CAMERA_RECONNECT_INTERVAL_SEC):
        self.source = source
        self.interval_sec = float(interval_sec)
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._reconnecting = False
        self._last_attempt_time = 0.0
        self._ready = None

    def reset_timer(self, now: float = None) -> None:
        """重設重連計時器（從現在起等待一個 interval_sec 後再嘗試）。"""
        with self._lock:
            self._last_attempt_time = time.time() if now is None else now

    def trigger_if_due(self, now: float = None) -> bool:
        """若距離上次嘗試已達間隔且目前無重連執行緒，啟動背景重連。"""
        current = time.time() if now is None else now
        with self._lock:
            if self._stop_event.is_set() or self._reconnecting or self._ready is not None:
                return False
            if (current - self._last_attempt_time) < self.interval_sec:
                return False
            self._last_attempt_time = current
            self._reconnecting = True

        threading.Thread(target=self._attempt_reconnect, daemon=True).start()
        return True

    def take_ready(self):
        """取得已成功恢復連線的 (cap, first_frame)；若尚未就緒則回傳 None。"""
        with self._lock:
            ready = self._ready
            self._ready = None
            return ready

    def stop(self) -> None:
        """停止重連並釋放尚未取走的 VideoCapture。"""
        self._stop_event.set()
        with self._lock:
            if self._ready is not None:
                cap, _ = self._ready
                self._ready = None
                try:
                    cap.release()
                except Exception:
                    pass

    def _attempt_reconnect(self) -> None:
        cap = None
        try:
            cap = open_video_capture(self.source)
            if cap is None:
                return
            ret, frame = cap.read()
            if not ret or frame is None:
                cap.release()
                cap = None
                return
            with self._lock:
                if self._stop_event.is_set():
                    cap.release()
                    cap = None
                    return
                if self._ready is not None:
                    old_cap, _ = self._ready
                    old_cap.release()
                self._ready = (cap, frame)
                cap = None
        except Exception:
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass
        finally:
            with self._lock:
                self._reconnecting = False


def send_camera_status_notification(
    line_notifier: LineNotifier,
    lora_notifier: LoraNotifier,
    message: str,
) -> None:
    """透過終端機、LINE 與 LoRa 發送鏡頭離線／恢復系統通知（不影響警報冷卻）。"""
    print(message)
    line_notifier.notify(message, async_mode=True)
    lora_notifier.notify(message, async_mode=True)


def letterbox(img: np.ndarray, new_shape=(640, 640), color=(114, 114, 114)) -> np.ndarray:
    """保持長寬比縮放影像並補灰邊，避免人體特徵擠壓變形。"""
    h, w = img.shape[:2]
    r = min(new_shape[0] / h, new_shape[1] / w)
    new_unpad = (int(round(w * r)), int(round(h * r)))
    dw = (new_shape[1] - new_unpad[0]) / 2
    dh = (new_shape[0] - new_unpad[1]) / 2

    if (w, h) != new_unpad:
        img = cv2.resize(img, new_unpad, interpolation=cv2.INTER_LINEAR)

    top, bottom = int(round(dh - 0.1)), int(round(dh + 0.1))
    left, right = int(round(dw - 0.1)), int(round(dw + 0.1))
    return cv2.copyMakeBorder(img, top, bottom, left, right, cv2.BORDER_CONSTANT, value=color)


def detect_person(session: ort.InferenceSession, input_name: str, frame: np.ndarray, conf_threshold: float):
    """執行 YOLOv8 ONNX 推論並回傳 (是否偵測到人, 最高人體信心度)。"""
    img_padded = letterbox(frame, (640, 640))
    img = img_padded.astype(np.float32) / 255.0
    img = np.transpose(img, (2, 0, 1))  # HWC -> CHW
    img = np.expand_dims(img, axis=0)

    outputs = session.run(None, {input_name: img})
    predictions = np.squeeze(outputs[0]).T

    # 前 4 欄為邊界框座標，第 4 欄起為各類別分數；COCO Class ID 0 = person
    scores = predictions[:, 4:]
    class_ids = np.argmax(scores, axis=1)
    confidences = np.max(scores, axis=1)

    person_confs = confidences[class_ids == 0]
    max_person_conf = float(np.max(person_confs)) if person_confs.size > 0 else 0.0
    return (max_person_conf > conf_threshold), max_person_conf


def normalize_esp32_ip(raw_ip: str) -> str:
    """清理 ESP32 IP 字串（移除空白、協議前綴與結尾斜線）。"""
    cleaned = str(raw_ip or "").strip()
    for prefix in ("http://", "https://"):
        if cleaned.lower().startswith(prefix):
            cleaned = cleaned[len(prefix):]
    return cleaned.rstrip("/")


def probe_esp32_adc(esp32_ip: str, timeout: float = 1.0) -> bool:
    """測試指定 IP 的 GET /adc 是否回傳 HTTP 200 且包含 "adc"。"""
    url = f"http://{esp32_ip}/adc"
    try:
        res = requests.get(url, timeout=timeout)
        if res.status_code != 200:
            return False
        try:
            data = res.json()
            if isinstance(data, dict) and "adc" in data:
                return True
        except ValueError:
            pass
        return "adc" in res.text
    except Exception:
        return False


def get_local_lan_ip() -> str:
    """取得筆電目前的區網 IPv4 位址（不實際送出網路封包）。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return ""
    finally:
        sock.close()


def get_arp_subnet_ips(prefix: str, exclude_ips: set) -> list:
    """執行 arp -a，解析出同 /24 網段的所有動態 IPv4（排除 .255 與指定 IP）。"""
    try:
        completed = subprocess.run(["arp", "-a"], capture_output=True, timeout=3.0)
        raw = completed.stdout
        try:
            output = raw.decode("utf-8")
        except UnicodeDecodeError:
            enc = locale.getpreferredencoding(False) or "cp950"
            output = raw.decode(enc, errors="ignore")
    except Exception:
        return []

    ips = []
    seen = set()
    pattern = re.compile(r"^\s*(\d{1,3}(?:\.\d{1,3}){3})\s+[0-9a-fA-F:-]+\s+(\S+)")
    for line in output.splitlines():
        match = pattern.match(line)
        if not match:
            continue
        ip, entry_type = match.group(1), match.group(2).lower()
        # 僅保留動態項目（相容英文 Windows dynamic 與繁中 Windows 動態）
        if entry_type not in ("dynamic", "動態"):
            continue
        if not ip.startswith(prefix + ".") or ip.endswith(".255") or ip in exclude_ips:
            continue
        if ip not in seen:
            seen.add(ip)
            ips.append(ip)
    return ips


def _scan_candidates(candidates: list, timeout: float, max_workers: int):
    """以 ThreadPoolExecutor 並發探測候選 IP，回傳第一個通過 /adc 的 IP。"""
    if not candidates:
        return None
    executor = ThreadPoolExecutor(max_workers=max_workers)
    futures = {executor.submit(probe_esp32_adc, ip, timeout): ip for ip in candidates}
    found_ip = None
    try:
        for future in as_completed(futures):
            if future.result():
                found_ip = futures[future]
                break
    finally:
        for future in futures:
            future.cancel()
        executor.shutdown(wait=False)
    return found_ip


def discover_esp32_ip(
    configured_ip: str,
    probe_timeout: float = 1.0,
    arp_timeout: float = 0.8,
    arp_workers: int = 4,
    scan_timeout: float = 1.0,
    max_workers: int = 8,
) -> str:
    """先測 .env 的 ESP32_IP；失敗先查 arp -a 動態清單，未找到再 fallback 低並發掃 /24。"""
    if probe_esp32_adc(configured_ip, timeout=probe_timeout):
        return configured_ip

    print(f"[ESP32 連線] {configured_ip} 無法連線，開始自動偵測...")
    local_ip = get_local_lan_ip()
    parts = local_ip.split(".")
    if len(parts) != 4 or local_ip.startswith("127."):
        print(f"[ESP32 連線] 無法取得有效區網 IP（{local_ip or '空值'}），維持原位址 {configured_ip}。")
        return configured_ip

    prefix = ".".join(parts[:3])
    exclude_ips = {configured_ip, local_ip}

    # 第一階段：先掃描 arp -a 中同 /24 網段的動態 IPv4（速度快、不打爆 ESP32）
    arp_candidates = get_arp_subnet_ips(prefix, exclude_ips)
    if arp_candidates:
        found_ip = _scan_candidates(arp_candidates, timeout=arp_timeout, max_workers=arp_workers)
        if found_ip:
            print(f"[自動偵測] 從 ARP 找到 ESP32: {found_ip}")
            return found_ip

    # 第二階段：ARP 沒找到時，fallback 低並發掃描同網段 .1~254
    print(f"[ESP32 自動偵測] ARP 未找到，改以低並發掃描 {prefix}.1~254...")
    subnet_exclude = exclude_ips | set(arp_candidates)
    candidates = [
        f"{prefix}.{i}"
        for i in range(1, 255)
        if f"{prefix}.{i}" not in subnet_exclude
    ]
    found_ip = _scan_candidates(candidates, timeout=scan_timeout, max_workers=max_workers)
    if found_ip:
        print(f"[自動偵測] 找到 ESP32: {found_ip}")
        return found_ip

    print(f"[ESP32 連線失敗] {prefix}.1~254 找不到可用裝置，維持原位址 {configured_ip}。")
    return configured_ip


class Esp32AdcPoller:
    """背景定期輪詢 ESP32 GET /adc，並比對門檻得出 light_tamper。"""

    def __init__(
        self,
        esp32_ip: str,
        adc_threshold: int = DEFAULT_ADC_THRESHOLD,
        poll_interval: float = 0.25,
        timeout: float = 0.8,
    ):
        self.esp32_ip = normalize_esp32_ip(esp32_ip)
        self.adc_threshold = int(adc_threshold)
        self.poll_interval = float(poll_interval)
        self.timeout = float(timeout)
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread = None

        self._light_tamper = False
        self._last_adc = None
        self._connected = False
        self._last_error_print = 0.0

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None

    def get_status(self):
        """回傳 (light_tamper, last_adc, connected)。"""
        with self._lock:
            return self._light_tamper, self._last_adc, self._connected

    @staticmethod
    def _parse_adc_response(res: requests.Response) -> int:
        text = res.text.strip()
        try:
            data = res.json()
            if isinstance(data, dict) and "adc" in data:
                return int(data["adc"])
            return int(data)
        except ValueError:
            return int(text)

    def _poll_loop(self) -> None:
        url = f"http://{self.esp32_ip}/adc"
        while not self._stop_event.is_set():
            try:
                res = requests.get(url, timeout=self.timeout)
                if res.status_code == 200:
                    adc_val = self._parse_adc_response(res)
                    tamper = adc_val > self.adc_threshold
                    with self._lock:
                        self._last_adc = adc_val
                        self._light_tamper = tamper
                        self._connected = True
                else:
                    raise RuntimeError(f"HTTP {res.status_code}")
            except Exception as exc:
                with self._lock:
                    self._connected = False
                now = time.time()
                if (now - self._last_error_print) >= 5.0:
                    print(f"[ESP32 ADC 輪詢失敗] {url} -> {exc}")
                    self._last_error_print = now

            self._stop_event.wait(self.poll_interval)


def send_esp32_alert_async(esp32_ip: str, high_risk: bool = False) -> None:
    """以背景執行緒非同步呼叫 ESP32 /alert 觸發實體聲光警報（高風險附加 ?level=high）。"""
    clean_ip = normalize_esp32_ip(esp32_ip)

    def _send():
        try:
            url = f"http://{clean_ip}/alert?level=high" if high_risk else f"http://{clean_ip}/alert"
            res = requests.get(url, timeout=1.2)
            print(f"[ESP32 回應] ({'high' if high_risk else 'normal'}) {res.text.strip()}")
        except Exception as exc:
            print(f"[ESP32 傳送失敗] {exc}")

    threading.Thread(target=_send, daemon=True).start()


def build_args():
    """解析 CLI 參數；未指定時優先使用 .env／環境變數，留空或未設時使用預設值。"""
    parser = argparse.ArgumentParser(description="租屋處出門哨兵")
    parser.add_argument(
        "--mode",
        choices=["mvp", "full"],
        default=_env_str("RUN_MODE", "full"),
        help="mvp=12/23單訊號最小可動版；full=期末雙訊號融合版（預設）",
    )
    parser.add_argument(
        "--source",
        default=_env_str("VIDEO_SOURCE", "0"),
        help="影像來源：筆電鏡頭索引(0)、手機串流網址(http://...) 或測試影片路徑",
    )
    parser.add_argument(
        "--model",
        default=_env_str("MODEL_PATH", DEFAULT_MODEL_PATH),
        help="YOLOv8 ONNX 模型路徑（預設 ../../yolov8n.onnx）",
    )
    parser.add_argument(
        "--conf",
        type=float,
        default=_env_float("PERSON_CONF_THRESHOLD", 0.35),
        help="人體偵測信心度門檻（預設 0.35，可由 .env 的 PERSON_CONF_THRESHOLD 覆蓋）",
    )
    parser.add_argument(
        "--cooldown",
        type=float,
        default=_env_float("ALERT_COOLDOWN_SEC", 8.0),
        help="推播與警報冷卻時間（秒，預設 8.0，可由 .env 的 ALERT_COOLDOWN_SEC 覆蓋）",
    )
    parser.add_argument(
        "--camera-alert-cooldown",
        type=float,
        default=_env_float("CAMERA_ALERT_COOLDOWN_SEC", DEFAULT_CAMERA_ALERT_COOLDOWN_SEC),
        help="鏡頭離線提醒獨立冷卻時間（秒，預設 1800，可由 .env 的 CAMERA_ALERT_COOLDOWN_SEC 覆蓋）",
    )
    parser.add_argument(
        "--esp32-ip",
        default=_env_str("ESP32_IP", ""),
        help="實體 ESP32 IP（留空則保留鍵盤 l 鍵模擬模式，不發送 HTTP）",
    )
    parser.add_argument(
        "--adc-threshold",
        type=int,
        default=_env_int("ADC_THRESHOLD", DEFAULT_ADC_THRESHOLD),
        help="ESP32 太陽能板 ADC 受光防拆門檻（預設 900，可由 .env 的 ADC_THRESHOLD 覆蓋）",
    )
    parser.add_argument(
        "--csv",
        default=_env_str("CSV_LOG_PATH", DEFAULT_CSV_PATH),
        help="CSV 測試紀錄檔輸出路徑（預設 fix_new/test_results.csv）",
    )
    parser.add_argument(
        "--no-gui",
        action="store_true",
        help="不開啟 OpenCV 預覽視窗（適合純終端機環境測試）",
    )
    return parser.parse_args()


def record_csv_interactive(logger: TestCsvLogger, system_label: str) -> None:
    """按 'r' 鍵後在 Shell 互動輸入欄位並寫入一筆 CSV 紀錄。"""
    print("\n--- 新增一筆 CSV 測試紀錄（按 Enter 可留空跳過備註）---")
    condition = input("測試條件（例如 室內開燈_近距離）: ").strip() or "未填寫"
    subject_code = input("受測者代號（不可填真名，例如 A）: ").strip() or "A"
    ground_truth = input("標準答案（正常 / 有人 / 異常受光防拆 / 高風險雙觸發）: ").strip() or system_label
    note = input("備註（可留空）: ").strip()

    row = logger.log_row(
        condition=condition,
        subject_code=subject_code,
        ground_truth=ground_truth,
        system_output=system_label,
        note=note,
    )
    if row is not None:
        print(f"[CSV 已寫入] {row['時間']} | {row['受測者代號']} | 答案={row['標準答案']} | 輸出={row['系統輸出']} | 判定={row['判定結果(對/漏報/誤報)']}\n")


def main() -> None:
    load_env_file()
    args = build_args()

    print("============================================================")
    print(f"啟動模式: {args.mode} | 信心度門檻: {args.conf} | 冷卻時間: {args.cooldown}s")
    print(f"模型路徑: {args.model}")
    print(f"影像來源: {args.source}")
    print("============================================================")

    if not os.path.exists(args.model):
        print(f"[錯誤] 找不到模型檔：{args.model}")
        print("請確認上兩層目錄存在 yolov8n.onnx（../../yolov8n.onnx），或用 --model 指定路徑。")
        return

    try:
        session = ort.InferenceSession(args.model, providers=["CPUExecutionProvider"])
        input_name = session.get_inputs()[0].name
    except Exception as exc:
        print(f"[錯誤] 無法載入 ONNX 模型（{args.model}）：{exc}")
        print("請檢查 yolov8n.onnx 是否完整存在，或使用 --model <路徑> 指定其他模型檔。")
        return

    notifier = LineNotifier(cooldown_sec=args.cooldown)
    lora_notifier = LoraNotifier()
    # 鏡頭系統狀態使用獨立實例，避免與人員／防拆警報冷卻時間互相影響
    camera_line_notifier = LineNotifier(cooldown_sec=0.0)
    camera_lora_notifier = LoraNotifier(cooldown_sec=0.0)
    camera_lora_notifier._send_lock = lora_notifier._send_lock
    logger = TestCsvLogger(args.csv) if args.mode == "full" else None
    esp32_ip = normalize_esp32_ip(args.esp32_ip)
    adc_poller = None

    if args.mode == "full":
        mode_text = "dry_run（未設定 LINE 金鑰，僅 Shell 印出）" if notifier.dry_run else "已啟用 LINE Messaging API"
        lora_text = (
            f"已啟用（{lora_notifier.port}, ch={lora_notifier.channel_index}, 冷卻={lora_notifier.cooldown_sec}s）"
            if lora_notifier.enabled
            else "已停用（LORA_ENABLED=false）"
        )
        print(f"LINE 狀態: {mode_text}")
        print(f"LoRa 狀態: {lora_text}")
        print(f"鏡頭離線提醒冷卻: {args.camera_alert_cooldown:.0f}s | 背景重連間隔: {DEFAULT_CAMERA_RECONNECT_INTERVAL_SEC:.0f}s")
        print(f"CSV 紀錄: {args.csv}")
        if esp32_ip:
            esp32_ip = discover_esp32_ip(esp32_ip)
            adc_poller = Esp32AdcPoller(esp32_ip=esp32_ip, adc_threshold=args.adc_threshold)
            adc_poller.start()
            print(f"ESP32 模式: 實體硬體連線 ({esp32_ip}) | ADC_THRESHOLD={args.adc_threshold}")
            print("操作按鍵（請點選 OpenCV 視窗後再按）: [r] 寫入一筆 CSV | [q] 退出")
        else:
            print("ESP32 模式: 未設定 ESP32_IP，維持鍵盤 [l] 鍵模擬受光")
            print("操作按鍵（請點選 OpenCV 視窗後再按）: [l] 切換模擬受光 | [r] 寫入一筆 CSV | [q] 退出")
    else:
        print("MVP 模式操作按鍵: [q] 退出")

    source = parse_video_source(args.source)
    is_local_video_file = isinstance(source, str) and not is_stream_source(source) and os.path.isfile(source)
    reconnector = CameraReconnector(source=source, interval_sec=DEFAULT_CAMERA_RECONNECT_INTERVAL_SEC)
    cap = open_video_capture(source)

    camera_offline = False
    camera_fail_start = None
    last_camera_alert_time = 0.0

    if cap is None:
        now = time.time()
        camera_offline = True
        last_camera_alert_time = now
        reconnector.reset_timer(now)
        send_camera_status_notification(camera_line_notifier, camera_lora_notifier, CAMERA_OFFLINE_MSG)

    # 模擬模式使用的狀態；若已啟用 ESP32 ADC 輪詢，則由 adc_poller 即時覆蓋
    light_tamper = False
    current_adc = None
    esp32_connected = False
    last_print_time = 0.0
    last_esp32_time = 0.0
    last_state_code = None

    try:
        while True:
            now = time.time()
            frame = None

            if camera_offline:
                # 離線期間每隔 CAMERA_ALERT_COOLDOWN_SEC 重複提醒一次（獨立冷卻）
                if (now - last_camera_alert_time) >= args.camera_alert_cooldown:
                    last_camera_alert_time = now
                    send_camera_status_notification(camera_line_notifier, camera_lora_notifier, CAMERA_OFFLINE_MSG)

                # 背景嘗試重連攝影機，成功即自動切回完整模式並重置離線提醒計時器
                reconnector.trigger_if_due(now)
                ready = reconnector.take_ready()
                if ready is not None:
                    cap, frame = ready
                    camera_offline = False
                    camera_fail_start = None
                    last_camera_alert_time = 0.0
                    send_camera_status_notification(camera_line_notifier, camera_lora_notifier, CAMERA_RECOVERED_MSG)
            else:
                # 針對網路串流主動丟棄舊幀，降低畫面延遲
                if is_stream_source(source):
                    cap.grab()

                ret, read_frame = cap.read()
                if not ret or read_frame is None:
                    # 僅針對實際存在的本地測試影片檔在播畢時結束
                    if is_local_video_file:
                        print("測試影片播放完畢。")
                        break
                    fail_now = time.time()
                    if camera_fail_start is None:
                        camera_fail_start = fail_now
                    elif (fail_now - camera_fail_start) >= DEFAULT_CAMERA_FAIL_TIMEOUT_SEC:
                        try:
                            cap.release()
                        except Exception:
                            pass
                        cap = None
                        camera_offline = True
                        camera_fail_start = None
                        last_camera_alert_time = fail_now
                        reconnector.reset_timer(fail_now)
                        send_camera_status_notification(camera_line_notifier, camera_lora_notifier, CAMERA_OFFLINE_MSG)
                else:
                    camera_fail_start = None
                    frame = read_frame

            if frame is not None:
                person_detected, max_conf = detect_person(session, input_name, frame, args.conf)
            else:
                person_detected, max_conf = False, 0.0

            now = time.time()

            if args.mode == "mvp":
                # 12/23 最小可動版：單一訊號 → 判斷 → Shell 清楚印出
                status_text = "鏡頭離線" if camera_offline else ("有人" if person_detected else "正常")
                color = (0, 165, 255) if camera_offline else ((0, 0, 255) if person_detected else (0, 200, 0))
                if (now - last_print_time) >= 1.0 or (person_detected and status_text != last_state_code):
                    print(f"[MVP] 狀態: {status_text} | person_detected={person_detected} | conf={max_conf:.2f} (門檻 {args.conf})")
                    last_print_time = now
                    last_state_code = status_text
                overlay_line1 = (
                    "MVP: CAMERA OFFLINE (RECONNECTING)"
                    if camera_offline
                    else f"MVP: {'PERSON' if person_detected else 'NORMAL'} ({max_conf:.2f})"
                )
                overlay_line2 = f"Threshold: {args.conf:.2f} | [q] Quit"
                current_label = status_text
            else:
                if adc_poller is not None:
                    light_tamper, current_adc, esp32_connected = adc_poller.get_status()

                # 期末完整版：雙訊號融合 → 通知（純防拆模式下 person_detected=False，仍可正常觸發 TAMPER_ONLY）
                state = evaluate_state(person_detected, light_tamper)
                current_label = state["label"]
                color = (0, 200, 0) if state["code"] == "NORMAL" else (0, 0, 255)

                adc_info = f" | adc={current_adc}({'OK' if esp32_connected else 'OFFLINE'})" if adc_poller is not None else ""
                cam_info = " | cam=OFFLINE(純防拆)" if camera_offline else ""

                # 狀態改變或每 1.0 秒於 Shell 印出目前狀態，方便 Demo 與除錯
                if state["code"] != last_state_code or (now - last_print_time) >= 1.0:
                    print(
                        f"[狀態] {state['label']} ({state['code']}) | "
                        f"person={person_detected}({max_conf:.2f}) | light_tamper={light_tamper}{adc_info}{cam_info}"
                    )
                    last_print_time = now
                    last_state_code = state["code"]

                if state["notify"]:
                    tamper_line = (
                        f"受光防拆：{light_tamper} (ADC={current_adc}, 門檻={args.adc_threshold})"
                        if adc_poller is not None
                        else f"受光防拆：{light_tamper} (鍵盤模擬)"
                    )
                    alert_msg = (
                        f"【租屋處出門哨兵警報】{state['label']}\n"
                        f"影像有人：{person_detected} (信心度 {max_conf:.2f})\n"
                        f"{tamper_line}\n"
                        f"{state['message']}"
                    )
                    notifier.notify(alert_msg, async_mode=True)
                    lora_tamper_info = (
                        f"tamper={light_tamper}(ADC={current_adc})"
                        if adc_poller is not None
                        else f"tamper={light_tamper}(sim)"
                    )
                    lora_msg = f"【哨兵警報】{state['label']} | person={person_detected}({max_conf:.2f}) | {lora_tamper_info}"
                    lora_notifier.notify(lora_msg, status=state["code"], async_mode=True)

                    # 若有填寫實體 ESP32 IP，依冷卻時間非同步發送 /alert（高風險附加 ?level=high 雙響）
                    if esp32_ip and (now - last_esp32_time) >= args.cooldown:
                        send_esp32_alert_async(esp32_ip, high_risk=(state["code"] == "HIGH_RISK"))
                        last_esp32_time = now

                if camera_offline:
                    overlay_line1 = f"CAM OFFLINE (TAMPER ONLY) | {state['code']}"
                else:
                    overlay_line1 = f"{state['code']} | conf={max_conf:.2f} (thr={args.conf:.2f})"
                if adc_poller is not None:
                    adc_text = f"{current_adc}" if current_adc is not None else "--"
                    conn_text = "OK" if esp32_connected else "ERR"
                    overlay_line2 = (
                        f"ADC={adc_text} (thr={args.adc_threshold},{conn_text}) "
                        f"tamper={'ON' if light_tamper else 'OFF'} | [r]CSV [q]Quit"
                    )
                else:
                    overlay_line2 = f"light_tamper={'ON' if light_tamper else 'OFF'} | [l]Toggle [r]CSV [q]Quit"

            if not args.no_gui:
                display_frame = frame if frame is not None else np.zeros((480, 640, 3), dtype=np.uint8)
                cv2.putText(display_frame, overlay_line1, (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.75, color, 2)
                cv2.putText(display_frame, overlay_line2, (20, 75), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (255, 255, 255), 2)
                cv2.imshow("Rental Sentinel (fix_new)", display_frame)
                key = cv2.waitKey(50 if frame is None else 1) & 0xFF
            else:
                key = 255
                if frame is None:
                    time.sleep(0.05)

            if key == ord("q"):
                break
            elif key == ord("l") and args.mode == "full":
                if adc_poller is not None:
                    print("[提示] 目前已啟用實體 ESP32 ADC 輪詢，停用鍵盤模擬切換。")
                else:
                    light_tamper = not light_tamper
                    print(f"[鍵盤模擬] light_tamper 已切換為: {light_tamper}")
            elif key == ord("r") and args.mode == "full" and logger is not None:
                record_csv_interactive(logger, current_label)
    finally:
        reconnector.stop()
        if adc_poller is not None:
            adc_poller.stop()
        if cap is not None:
            cap.release()
        if not args.no_gui:
            cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
