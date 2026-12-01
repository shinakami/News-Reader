import sys
import unittest
from datetime import date
from pathlib import Path
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from news_reader.vix_panel import daily_history


class TaiwanVixHistoryTests(unittest.TestCase):
    def test_month_boundary_keeps_available_history(self):
        requests = []
        def read(url):
            month = url.split("/")[-1][:6]
            requests.append(month)
            if month in ("202612", "202609"):
                raise HTTPError(url, 403, "Forbidden", {}, None)
            return f"{month}02\t13450000\t31.30\t31.28\r\n".encode()

        self.assertEqual(daily_history("taiwan", date(2026, 12, 1), read),
                         [(date(2026, 10, 2), 31.30), (date(2026, 11, 2), 31.30)])
        self.assertEqual(requests, ["202612", "202611", "202610", "202609"])
