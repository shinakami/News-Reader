import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import tkinter as tk

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from news_reader.margin import bind_margin_inspector, draw_margin, listed_margin_history


class MarginTests(unittest.TestCase):
    def test_inspect_and_redraw_by_trading_date(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        canvas = tk.Canvas(root)
        canvas.bind = Mock()
        canvas.winfo_width = Mock(return_value=450)
        canvas.winfo_height = Mock(return_value=140)
        theme = dict(line="gray", muted="gray", accent="cyan", surface="black", text="white")
        bind_margin_inspector(canvas, lambda: theme)
        click = canvas.bind.call_args.args[1]
        day = date(2026, 12, 7)
        rows = [(day-timedelta(days=1), 410000000000, 0), (day, 427640528000, 0)]
        draw_margin(canvas, rows, theme)
        x, y, _ = canvas.margin_samples[day]
        click(SimpleNamespace(x=round(x), y=round(y)))
        def tooltip():
            return [canvas.itemcget(i, "text") for i in canvas.find_withtag("margin_selection")
                    if canvas.type(i) == "text"]
        self.assertEqual(tooltip(), ["2026-12-07\n融資餘額 4,276.41 億元"])
        canvas.winfo_width.return_value = 300
        draw_margin(canvas, [(day, 430000000000, 0)], theme)
        self.assertEqual(tooltip(), ["2026-12-07\n融資餘額 4,300.00 億元"])
        click(SimpleNamespace(x=0, y=0))
        self.assertFalse(tooltip())

    def test_only_amounts_and_latest_60_reported_dates(self):
        today = date(2026, 12, 8)
        rows = [dict(name="MarginPurchaseMoney", date=str(today-timedelta(days=i)),
                     TodayBalance=100000000+i, YesBalance=110000000) for i in range(65)]
        rows += [rows[0], dict(rows[0], name="MarginPurchase", TodayBalance=1),
                 dict(rows[0], TodayBalance="--")]
        data = listed_margin_history(today, lambda _: {"status": 200, "data": rows})
        self.assertEqual(len(data), 60)
        self.assertEqual(data[0][0], today-timedelta(days=59))
        self.assertEqual(data[-1], (today, 100000000, -10000000))

    def test_no_report_is_not_zero(self):
        with self.assertRaises(ValueError):
            listed_margin_history(date.today(), lambda _: {"status": 200, "data": []})
