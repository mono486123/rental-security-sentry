"""租屋處出門哨兵 — LINE Messaging API 推播模組（含冷卻時間避免洗版與 dry_run 降級模式）。

僅使用 Python 內建標準函式庫與既有的 requests 套件，
Token 一律從環境變數或 .env 讀取，不可寫死在程式碼中。
"""

import os
import threading
import time
import requests

LINE_PUSH_URL = "https://api.line.me/v2/bot/message/push"


class LineNotifier:
    """負責發送 LINE Push Message 並控制冷卻時間。"""

    def __init__(self, cooldown_sec: float = 2.0, token: str = None, user_id: str = None):
        """初始化推播器。

        Args:
            cooldown_sec: 兩次推播之間的最小間隔（秒），避免連續洗版。
            token: LINE Channel Access Token（未傳入則讀取環境變數）。
            user_id: 接收通知的 LINE User ID（未傳入則讀取環境變數）。
        """
        self.cooldown_sec = float(cooldown_sec)
        self.token = (token if token is not None else os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "")).strip()
        self.user_id = (user_id if user_id is not None else os.getenv("LINE_USER_ID", "")).strip()
        self.last_sent_time = 0.0

        # 任一金鑰未設定時，自動切換為 dry_run（只在 Shell 印出，不發真實 HTTP 請求）
        self.dry_run = not (self.token and self.user_id)

    def can_send(self, now: float = None) -> bool:
        """檢查是否已超過冷卻時間。"""
        current = time.time() if now is None else now
        return (current - self.last_sent_time) >= self.cooldown_sec

    def notify(self, text: str, async_mode: bool = True) -> bool:
        """嘗試發送通知（受冷卻時間保護）。

        Args:
            text: 要推播的文字內容。
            async_mode: True 時在背景執行緒發送，避免卡住即時影像畫面。

        Returns:
            True 代表已通過冷卻並送出（或印出 dry_run），False 代表仍在冷卻中。
        """
        now = time.time()
        if not self.can_send(now):
            return False

        # 先更新時間戳，避免高 FPS 情況下連續開啟多個執行緒
        self.last_sent_time = now

        if self.dry_run:
            print(f"[LINE dry_run] {text}")
            return True

        if async_mode:
            threading.Thread(target=self._send_push, args=(text,), daemon=True).start()
        else:
            self._send_push(text)
        return True

    def _send_push(self, text: str) -> None:
        """呼叫 LINE Messaging API Push Message 端點。"""
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.token}",
        }
        payload = {
            "to": self.user_id,
            "messages": [{"type": "text", "text": text}],
        }
        try:
            res = requests.post(LINE_PUSH_URL, headers=headers, json=payload, timeout=5.0)
            if res.status_code == 200:
                print(f"[LINE 已送出] {text}")
            else:
                print(f"[LINE 發送失敗] HTTP {res.status_code}: {res.text.strip()}")
        except Exception as exc:
            print(f"[LINE 連線例外] {exc}")
