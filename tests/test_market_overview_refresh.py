import queue
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from news_reader.stock_dynamic import InstitutionSnapshot, MarketBreadth, MarketOverviewWindow, fetch_institution_trades


class OverviewRefreshTests(unittest.TestCase):
    def setUp(self):
        self.view = v = MarketOverviewWindow.__new__(MarketOverviewWindow)
        v.closed = False
        v.pending_sections = {"市場漲跌", "三大法人"}
        v.section_timers, v.section_status = {}, {}
        v.queue, v.window, v.status_text = queue.Queue(), Mock(), Mock()
        v.update_breadth, v.update_institutions = Mock(), Mock()
        v.institution_date_text, v.draw_institution_charts = Mock(), Mock()
        v.refresh_interval = 60
        v.institutions = None
        v.breadth = MarketBreadth("20261201", "20261201", 10, 0, 1, 9, 0,
                                  5, 0, 2, 3, 0, "Yahoo 盤中", "09:30:00", "09:30:00")

    def test_yesterday_does_not_replace_live_counts_and_institutions_still_update(self):
        v = self.view
        v.queue.put(("市場漲跌", replace(v.breadth, twse_date="20261130", tpex_date="20261130",
                                      twse_clock="", tpex_clock=""), None))
        snapshot = InstitutionSnapshot("20261130", [])
        v.queue.put(("三大法人", snapshot, None))
        v.process_results()
        v.update_breadth.assert_not_called()
        v.update_institutions.assert_called_once_with(snapshot)
        self.assertEqual(set(v.section_timers), {"市場漲跌", "三大法人"})

    def test_same_day_close_can_replace_intraday_even_if_other_section_failed(self):
        v = self.view
        close = replace(v.breadth, twse_clock="", tpex_clock="", source_label="收盤資料")
        v.queue.put(("三大法人", None, OSError("timeout")))
        v.queue.put(("市場漲跌", close, None))
        v.process_results()
        v.update_institutions.assert_not_called()
        v.update_breadth.assert_called_once_with(close)
        self.assertIn("timeout", v.section_status["三大法人"])
        self.assertIn("暫無資料", v.institution_date_text.set.call_args.args[0])
        v.draw_institution_charts.assert_called_once()

    def test_fallback_uses_latest_complete_day_without_double_counting(self):
        rows = [{"name": k, "date": "2026-11-30", "buy": 10, "sell": 3} for k in
                ("Foreign_Investor", "Investment_Trust", "Dealer_self", "Dealer_Hedging", "total")]
        rows.append(dict(rows[0], date="2026-12-01"))
        with patch("news_reader.stock_dynamic.fetch_json", side_effect=[
                OSError("disconnected"), {"status": 200, "data": rows}]):
            snapshot = fetch_institution_trades(5, True)
        self.assertEqual((snapshot.market_date, snapshot.source), ("20261130", "FinMind"))
        self.assertEqual([r.net_amount for r in snapshot.rows], [7, 7, 14])
