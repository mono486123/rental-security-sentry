"""雙訊號融合規則模組（不使用深度學習，全部為可解釋的 if-else 規則）。

將「影像有人偵測 (person_detected)」與「ESP32 太陽能板異常受光 (light_tamper)」
整合成 4 種狀態，方便發表時清楚解釋判斷邏輯與誤報/漏報原因。
"""

# 狀態常數定義（代碼 -> 中文名稱與是否需要通知）
STATE_INFO = {
    "NORMAL": {
        "label": "正常",
        "notify": False,
        "message": "租屋處無人且哨兵盒未受光，維持離家警戒待命。",
    },
    "PERSON_ONLY": {
        "label": "有人",
        "notify": True,
        "message": "離家期間偵測到有人進入租屋處畫面，但哨兵盒未受光（可能為室友、房東或未觸碰設備之進出）。",
    },
    "TAMPER_ONLY": {
        "label": "異常受光防拆",
        "notify": True,
        "message": "畫面未偵測到人，但租屋處哨兵盒異常受光（可能被打開遮蓋、光線照射或影像漏報）。",
    },
    "HIGH_RISK": {
        "label": "高風險雙觸發",
        "notify": True,
        "message": "離家期間同時偵測到租屋處有人且哨兵盒異常受光，疑似入侵或拆機，請立即確認！",
    },
}


def evaluate_state(person_detected: bool, light_tamper: bool) -> dict:
    """依據兩個布林訊號判斷系統狀態。

    Args:
        person_detected: YOLOv8 ONNX 是否偵測到人（信心度超過門檻）。
        light_tamper: ESP32 太陽能板是否偵測到異常受光（或鍵盤模擬開啟）。

    Returns:
        包含 code、label、notify、message 的字典。
    """
    # 四種組合逐一對應，邏輯直覺且容易驗證
    if person_detected and light_tamper:
        code = "HIGH_RISK"
    elif person_detected and not light_tamper:
        code = "PERSON_ONLY"
    elif not person_detected and light_tamper:
        code = "TAMPER_ONLY"
    else:
        code = "NORMAL"

    info = STATE_INFO[code]
    return {
        "code": code,
        "label": info["label"],
        "notify": info["notify"],
        "message": info["message"],
    }
