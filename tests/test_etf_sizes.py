import json
import queue
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from news_reader.etf_sizes import Size, SizeCache, profile_size
from news_reader.stock_dynamic import StockDynamicApp, row_from_openapi


class EtfSizeTests(unittest.TestCase):
    def test_backfill_persists_chunks_but_publishes_only_at_end(self):
        with TemporaryDirectory() as tmp:
            view = StockDynamicApp.__new__(StockDynamicApp)
            view.size_cache = SizeCache(Path(tmp) / "sizes.json")
            view.size_before_batch, view.size_queue = {}, ["0056"]
            view.closed, view.root = False, Mock()
            view.result_queue = queue.Queue()
            view.etf_rows = {c: row_from_openapi({"Code": c}) for c in ("0050", "0056")}
            view.start_size_backfill = lambda: setattr(view, "size_worker_active", True)
            view.update_etfs = Mock()
            entry = Size(42, "2026-12-01", "2026-12-02", "Test")
            view.result_queue.put(("etf_sizes", ([("0050", entry)], False)))
            view.process_results()
            view.update_etfs.assert_not_called()
            self.assertIsNone(view.cached_size_row(view.etf_rows["0050"]).market_value)
            self.assertEqual(SizeCache(view.size_cache.path).items["0050"], entry)
            view.size_queue.clear()
            view.result_queue.put(("etf_sizes", ([("0056", entry)], False)))
            view.process_results()
            view.update_etfs.assert_called_once()
            self.assertEqual(view.cached_size_row(view.etf_rows["0050"]).market_value, 42)

    def test_profile_uses_data_date_and_ntd_base_units(self):
        info = dict(symbol="00401A.TW", totalAssets="4331000000.00", totalAssetsDate="2026/11/30",
                    currency={"local": "新台幣"})
        def parse():
            page = json.dumps({"QuoteETFStore": {"etfInfo": {"data": {"basicInfo": info}}}})
            return profile_size("00401A", page, "2026-12-01")
        self.assertEqual(parse(), Size(43.31, "2026-11-30", "2026-12-01", "00401A"))
        for field, bad in (("symbol", "00402A.TW"), ("currency", {"local": "美元"}),
                           ("totalAssetsDate", ""), ("totalAssets", "NaN")):
            old, info[field] = info[field], bad
            with self.assertRaises(ValueError):
                parse()
            info[field] = old

    def test_restart_without_network_keeps_rank_amount_and_original_date(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cache.json"
            first = SizeCache(path)
            first.put("0050", Size(10, "", "2026-12-01", "A"))
            latest = Size(20, "2026-11-30", "2026-12-01", "B")
            first.put("0056", latest)
            first.put("0056", Size(8, "2026-11-29", "2026-12-01", "B"))
            first.put("0056", Size(5, "", "2026-12-01", "B"))
            first.set_catalog({"0056": "B", "0050": "A", "00401A": "C"})
            first.save()
            view = StockDynamicApp.__new__(StockDynamicApp)
            view.size_cache, view.etf_heading, view.etf_tree = SizeCache(path), Mock(), Mock()
            view.size_before_batch = {}
            view.etf_tree.get_children.return_value = ()
            view.etf_rows = {}
            view.update_etfs([row_from_openapi({"Code": c}) for c in view.size_cache.catalog])
            self.assertEqual(list(view.etf_rows), ["0056", "0050", "00401A"])
            self.assertEqual((view.etf_rows["0056"].market_value, view.etf_rows["0056"].size_date),
                             (20, "2026-11-30"))
            self.assertIsNone(view.etf_rows["00401A"].market_value)
