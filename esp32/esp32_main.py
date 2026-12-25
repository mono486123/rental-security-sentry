"""租屋處出門哨兵 — ESP32 MicroPython 韌體（感測與聲光執行端）。

功能：
- 從同目錄 secrets.py 讀取 WIFI_SSID 與 WIFI_PASS（絕不寫死帳密）。
- 保留原接線：
  - Pin 34：太陽能板 ADC（11dB）
  - Pin 12：蜂鳴器（輸出）
  - Pin 14：燈泡／燈絲（輸出）
- 啟動 Port 80 HTTP Server，提供兩個端點：
  - GET /adc：回傳當前 Pin 34 ADC 原始數值（JSON: {"adc": <int>}）。
  - GET /alert：觸發聲光警報（支援 ?level=high 雙響），回傳 ALARM_OK。
- 移除 ESP32 端獨立防拆判斷，統一由電腦端進行雙訊號融合判斷。
"""

import network
import time
import usocket as socket
from machine import ADC, Pin

# 1. 硬體腳位初始化（沿用原接線）
solar_adc = ADC(Pin(34))
solar_adc.atten(ADC.ATTN_11DB)

buzzer = Pin(12, Pin.OUT)
filament = Pin(14, Pin.OUT)
buzzer.value(0)
filament.value(0)

# 2. 從同目錄 secrets.py 讀取 Wi-Fi 帳密
try:
    import secrets

    WIFI_SSID = getattr(secrets, "WIFI_SSID", "").strip()
    WIFI_PASS = getattr(secrets, "WIFI_PASS", "")
except ImportError:
    WIFI_SSID = ""
    WIFI_PASS = ""
    print("[警告] 找不到 secrets.py，請先建立並填寫 WIFI_SSID / WIFI_PASS。")


def connect_wifi():
    """連線至 Wi-Fi 並於 Shell 印出 ESP32 IP。"""
    if not WIFI_SSID:
        print("[錯誤] WIFI_SSID 為空，請先填寫 secrets.py 後重新開機。")
        return None

    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    if not wlan.isconnected():
        print("Connecting to Wi-Fi:", WIFI_SSID)
        wlan.connect(WIFI_SSID, WIFI_PASS)

        # 最多等待 15 秒，避免無限卡死
        retry = 0
        while not wlan.isconnected() and retry < 30:
            time.sleep(0.5)
            print(".", end="")
            retry += 1
        print()

    if wlan.isconnected():
        ip = wlan.ifconfig()[0]
        print("=========================================")
        print("Wi-Fi Connected! ESP32 IP:", ip)
        print("Endpoints: GET /adc | GET /alert[?level=high]")
        print("=========================================")
        return ip

    print("[錯誤] Wi-Fi Connection Failed (Timeout).")
    return None


def pulse_alarm(double=False):
    """觸發蜂鳴器與燈泡聲光警報；double=True 時雙響（高風險）。"""
    count = 2 if double else 1
    for i in range(count):
        buzzer.value(1)
        filament.value(1)
        time.sleep(0.15)
        buzzer.value(0)
        filament.value(0)
        if i + 1 < count:
            time.sleep(0.10)


def send_http_response(conn, status, content_type, body):
    """送出標準 HTTP 回應並標示 Content-Length 與 Connection: close。"""
    body_bytes = body.encode("utf-8")
    header = (
        "HTTP/1.1 {}\r\n"
        "Content-Type: {}\r\n"
        "Content-Length: {}\r\n"
        "Connection: close\r\n"
        "\r\n"
    ).format(status, content_type, len(body_bytes))
    conn.send(header.encode("utf-8"))
    conn.send(body_bytes)


def parse_request_target(request_text):
    """從 HTTP 請求第一行解析出 (path, query_string)。"""
    first_line = request_text.split("\r\n", 1)[0]
    parts = first_line.split(" ")
    if len(parts) < 2:
        return "/", ""
    target = parts[1]
    if "?" in target:
        path, query = target.split("?", 1)
    else:
        path, query = target, ""
    return path, query


def handle_request(conn):
    """處理單一 HTTP 連線請求。"""
    conn.settimeout(1.0)
    raw = conn.recv(1024)
    if not raw:
        return

    request_text = raw.decode("utf-8", "ignore")
    path, query = parse_request_target(request_text)

    if path == "/adc":
        adc_val = solar_adc.read()
        send_http_response(
            conn,
            "200 OK",
            "application/json",
            '{{"adc": {}}}'.format(adc_val),
        )
    elif path == "/alert":
        is_high = "level=high" in query
        print("[ALARM] Triggered! level={}".format("high" if is_high else "normal"))
        pulse_alarm(double=is_high)
        send_http_response(conn, "200 OK", "text/plain", "ALARM_OK")
    else:
        send_http_response(conn, "200 OK", "text/plain", "ESP32_ONLINE")


def main():
    ip = connect_wifi()
    if not ip:
        return

    s = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("", 80))
        s.listen(3)
        s.setblocking(False)
        print("HTTP Server started on http://{}:80".format(ip))

        while True:
            try:
                conn, addr = s.accept()
            except OSError:
                time.sleep(0.02)
                continue

            try:
                handle_request(conn)
            except Exception as e:
                print("[HTTP 處理例外]", e)
            finally:
                try:
                    conn.close()
                except Exception:
                    pass
    finally:
        buzzer.value(0)
        filament.value(0)
        if s:
            s.close()


if __name__ == "__main__":
    main()
