"""租屋處出門哨兵 — Meshtastic LoRa USB 序列埠通知模組（含冷卻時間與非同步容錯）。

透過 USB 序列埠連接 Meshtastic 節點（預設 COM6），以背景執行緒發送警報文字
（含狀態與 HH:MM:SS 時間戳記），避免卡住即時 YOLO 偵測迴圈。
若節點未插、斷線或 COM 埠被佔用，僅捕捉例外並印出警告，不影響主程式與 LINE 通知。
"""

import os
import threading
import time

DEFAULT_ENV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")


def _load_env_file(env_path: str = DEFAULT_ENV_PATH) -> None:
    """用純 Python 標準函式庫讀取 .env（不覆蓋已存在的系統環境變數）。"""
    if not env_path or not os.path.exists(env_path):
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


def _parse_bool(raw: str, default: bool = False) -> bool:
    """將環境變數文字轉為布林值；空值或無法辨識時回退預設值。"""
    if raw is None:
        return default
    val = str(raw).strip().lower()
    if val in ("true", "1", "yes", "on"):
        return True
    if val in ("false", "0", "no", "off"):
        return False
    return default


def _parse_int(raw: str, default: int) -> int:
    """將環境變數文字轉為整數；空值或格式錯誤時回退預設值。"""
    if raw is None or str(raw).strip() == "":
        return int(default)
    try:
        return int(str(raw).strip())
    except ValueError:
        return int(default)


def _parse_float(raw: str, default: float) -> float:
    """將環境變數文字轉為浮點數；空值或格式錯誤時回退預設值。"""
    if raw is None or str(raw).strip() == "":
        return float(default)
    try:
        return float(str(raw).strip())
    except ValueError:
        return float(default)


class LoraNotifier:
    """負責透過 Meshtastic USB 序列埠發送文字警報並控制冷卻時間。"""

    def __init__(
        self,
        port: str = None,
        channel_index: int = None,
        enabled: bool = None,
        cooldown_sec: float = None,
        env_path: str = DEFAULT_ENV_PATH,
    ):
        """初始化 LoRa 通知器。

        Args:
            port: 序列埠名稱（未傳入則讀取 LORA_PORT，預設 COM6）。
            channel_index: Meshtastic 頻道索引（未傳入則讀取 LORA_CHANNEL_INDEX，預設 0）。
            enabled: 是否啟用 LoRa 推播（未傳入則讀取 LORA_ENABLED，預設 False）。
            cooldown_sec: 兩次發送之間的最小間隔秒數（未傳入則讀取 LORA_COOLDOWN_SEC，預設 30）。
            env_path: .env 設定檔路徑（預設 pc_app/.env）。
        """
        _load_env_file(env_path)

        env_port = os.getenv("LORA_PORT", "").strip()
        self.port = (port.strip() if port is not None else env_port) or "COM6"

        if channel_index is not None:
            self.channel_index = int(channel_index)
        else:
            self.channel_index = _parse_int(os.getenv("LORA_CHANNEL_INDEX"), 0)

        if enabled is not None:
            self.enabled = bool(enabled)
        else:
            self.enabled = _parse_bool(os.getenv("LORA_ENABLED"), False)

        if cooldown_sec is not None:
            self.cooldown_sec = float(cooldown_sec)
        else:
            self.cooldown_sec = _parse_float(os.getenv("LORA_COOLDOWN_SEC"), 30.0)

        self.last_sent_time = 0.0
        self._send_lock = threading.Lock()

    def can_send(self, now: float = None) -> bool:
        """檢查是否已超過冷卻時間。"""
        current = time.time() if now is None else now
        return (current - self.last_sent_time) >= self.cooldown_sec

    @staticmethod
    def format_message(text: str, status: str = None, now: float = None) -> str:
        """為訊息加上 HH:MM:SS 時間戳記與（選填的）狀態標籤。"""
        ts = time.strftime("%H:%M:%S", time.localtime(now))
        clean_text = str(text or "").strip()
        if status:
            clean_status = str(status).strip()
            return f"[{ts}] [{clean_status}] {clean_text}" if clean_text else f"[{ts}] [{clean_status}]"
        return f"[{ts}] {clean_text}"

    def notify(self, text: str, status: str = None, async_mode: bool = True) -> bool:
        """嘗試發送 LoRa 文字警報（受 LORA_ENABLED 與冷卻時間保護）。

        Args:
            text: 要發送的警報文字內容。
            status: 選填的狀態標籤（例如 HIGH_RISK / PERSON_ONLY / TAMPER_ONLY）。
            async_mode: True 時在背景執行緒發送，避免卡住 YOLO 偵測迴圈。

        Returns:
            True 代表已通過檢查並觸發發送，False 代表未啟用或仍在冷卻中。
        """
        if not self.enabled:
            return False

        now = time.time()
        if not self.can_send(now):
            return False

        # 先更新時間戳，避免高 FPS 或斷線重試時連續開啟多個執行緒與洗版警告
        self.last_sent_time = now
        message = self.format_message(text, status=status, now=now)

        if async_mode:
            threading.Thread(target=self._send_text, args=(message,), daemon=True).start()
        else:
            self._send_text(message)
        return True

    def _send_text(self, message: str) -> None:
        """透過 meshtastic SerialInterface 發送文字，所有例外皆捕捉並印出警告。"""
        if not self._send_lock.acquire(blocking=False):
            print(f"[LoRa 警告] {self.port} 尚在前一次傳送中，略過本次訊息：{message}")
            return

        interface = None
        try:
            from meshtastic.serial_interface import SerialInterface

            interface = SerialInterface(devPath=self.port, noNodes=True, timeout=15)
            interface.sendText(message, channelIndex=self.channel_index)
            print(f"[LoRa 已送出] ({self.port}, ch={self.channel_index}) {message}")
        except Exception as exc:
            print(f"[LoRa 警告] 透過 {self.port} 發送失敗：{exc}")
        finally:
            if interface is not None:
                try:
                    interface.close()
                except Exception:
                    pass
            self._send_lock.release()
