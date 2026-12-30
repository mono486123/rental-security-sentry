"""CSV 測試紀錄模組（對應 w15 期末專題測試紀錄表）。

使用 utf-8-sig 編碼存檔，確保 Microsoft Excel 直接開啟時中文不會亂碼。
受測者請填寫匿名代號（如 A、B、S1），不可填入真實姓名。
"""

import csv
import os
from datetime import datetime

# 固定欄位順序（符合期末專題說明第 17 頁要求）
FIELDNAMES = [
    "時間",
    "條件",
    "受測者代號",
    "標準答案",
    "系統輸出",
    "判定結果(對/漏報/誤報)",
    "備註",
]


def judge_event(ground_truth: str, system_output: str) -> str:
    """協助判斷單筆事件紀錄是「對」、「漏報」或「誤報」。

    規則說明：
    - 若標準答案與系統輸出完全一致 → 對
    - 若標準答案為「正常」（無事件）但系統報出警報 → 誤報
    - 若標準答案為警報狀態，但系統判為「正常」或漏掉風險 → 漏報
    """
    gt = ground_truth.strip()
    pred = system_output.strip()

    if gt == pred:
        return "對"
    if gt == "正常" and pred != "正常":
        return "誤報"
    if gt != "正常" and pred == "正常":
        return "漏報"
    # 兩者皆非正常但類別不同（例如標準答案「高風險雙觸發」、系統判「有人」）
    return "漏報"


DEFAULT_CSV_PATH = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "test_results.csv")
)


class TestCsvLogger:
    """負責初始化與逐筆追加 CSV 測試紀錄。"""

    def __init__(self, csv_path: str = DEFAULT_CSV_PATH):
        self.csv_path = csv_path
        self._ensure_header()

    def _ensure_header(self) -> None:
        """若檔案不存在或為空，寫入標題列（utf-8-sig）。"""
        parent = os.path.dirname(self.csv_path)
        if parent:
            os.makedirs(parent, exist_ok=True)

        need_header = (not os.path.exists(self.csv_path)) or (os.path.getsize(self.csv_path) == 0)
        if need_header:
            try:
                with open(self.csv_path, mode="w", newline="", encoding="utf-8-sig") as f:
                    writer = csv.writer(f)
                    writer.writerow(FIELDNAMES)
            except PermissionError:
                print("[CSV 警告] 無法寫入 CSV，請先關閉 Excel 後再按 r 重試")

    def log_row(
        self,
        condition: str,
        subject_code: str,
        ground_truth: str,
        system_output: str,
        result: str = "",
        note: str = "",
    ) -> dict:
        """寫入一筆測試紀錄。

        Args:
            condition: 測試條件（如「室內開燈・近距離」或「暗處模擬防拆」）。
            subject_code: 受測者代號（不可使用真名，如 A、B）。
            ground_truth: 標準答案（如「正常」「有人」「異常受光防拆」「高風險雙觸發」）。
            system_output: 系統實際輸出狀態中文名稱。
            result: 判定結果（留空時自動呼叫 judge_event 判斷對／漏報／誤報）。
            note: 額外備註（例如光線反射、背光、動作過快等失敗原因）。
        """
        final_result = result.strip() if result.strip() else judge_event(ground_truth, system_output)
        row = {
            "時間": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "條件": condition.strip(),
            "受測者代號": subject_code.strip(),
            "標準答案": ground_truth.strip(),
            "系統輸出": system_output.strip(),
            "判定結果(對/漏報/誤報)": final_result,
            "備註": note.strip(),
        }

        try:
            with open(self.csv_path, mode="a", newline="", encoding="utf-8-sig") as f:
                writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
                writer.writerow(row)
        except PermissionError:
            print("[CSV 警告] 無法寫入 CSV，請先關閉 Excel 後再按 r 重試")
            return None

        return row
