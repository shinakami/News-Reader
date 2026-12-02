import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from news_reader.api_cache import shared_report
from news_reader.yahoo_tw import fetch_yahoo_tw_chart_items


class ApiFlowTests(unittest.TestCase):
    def test_consumers_share_one_successful_report(self):
        calls, ready, finish = [], Event(), Event()

        @shared_report(30)
        def fetch(report):
            calls.append(report)
            ready.set()
            finish.wait(3)
            return [report]

        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(fetch, "ETF")
            self.assertTrue(ready.wait(2))
            second = pool.submit(fetch, "ETF")
            finish.set()
            self.assertEqual(first.result(), second.result())
        self.assertEqual(fetch("ETF"), ["ETF"])
        self.assertEqual(calls, ["ETF"])

    def test_failure_or_empty_response_is_not_cached(self):
        outcomes = iter([None, [], ["ok"]])
        @shared_report(30)
        def fetch():
            result = next(outcomes)
            if result is None:
                raise ValueError("bad response")
            return result
        with self.assertRaises(ValueError):
            fetch()
        self.assertEqual(fetch(), [])
        self.assertEqual(fetch(), ["ok"])

    def test_rate_limit_does_not_split_or_retry_batch(self):
        with patch("news_reader.yahoo_tw.urllib.request.urlopen",
                   side_effect=HTTPError("url", 429, "", {}, None)) as request:
            with self.assertRaises(RuntimeError):
                fetch_yahoo_tw_chart_items(["TSM", "NVDA", "AAPL"], 5, 2)
        self.assertEqual(request.call_count, 1)
