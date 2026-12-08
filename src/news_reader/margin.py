"""TWSE market-wide margin financing balance (NT dollars, not lots)."""
from datetime import date, timedelta


def listed_margin_history(today, read):
    url = ("https://api.finmindtrade.com/api/v4/data?"
           f"dataset=TaiwanStockTotalMarginPurchaseShortSale&start_date={today - timedelta(days=130)}"
           f"&end_date={today}")
    payload = read(url)
    if not isinstance(payload, dict) or payload.get("status") != 200:
        raise ValueError("融資日報來源未回傳成功")
    days = {}
    for row in payload.get("data") or []:
        if row.get("name") != "MarginPurchaseMoney":
            continue
        try:
            day = date.fromisoformat(row["date"])
            balance, previous = (int(str(row[k]).replace(",", "")) for k in ("TodayBalance", "YesBalance"))
        except (KeyError, TypeError, ValueError):
            continue
        if day <= today and min(balance, previous) >= 0:
            days[day] = (balance, balance - previous)
    if not days:
        raise ValueError("暫無上市融資金額日報")
    return [(day, *days[day]) for day in sorted(days)[-60:]]


def bind_margin_inspector(canvas, get_theme):
    canvas.margin_samples = {}
    canvas.margin_day = None
    canvas.configure(cursor="crosshair")

    def inspect(event):
        nearest = min(canvas.margin_samples, default=None, key=lambda day: (
            (canvas.margin_samples[day][0] - event.x)**2 + (canvas.margin_samples[day][1] - event.y)**2))
        canvas.margin_day = None
        if nearest is not None:
            x, y, _ = canvas.margin_samples[nearest]
            if (x - event.x)**2 + (y - event.y)**2 <= 10**2:
                canvas.margin_day = nearest
        show_margin_selection(canvas, get_theme())

    canvas.bind("<Button-1>", inspect)


def show_margin_selection(canvas, theme):
    tag = "margin_selection"
    canvas.delete(tag)
    day = canvas.margin_day
    if day not in canvas.margin_samples:
        return
    x, y, balance = canvas.margin_samples[day]
    canvas.create_oval(x-4, y-4, x+4, y+4, outline=theme["text"], width=2, tags=tag)
    label = canvas.create_text(x+8, y-8, anchor="sw", tags=tag, fill=theme["text"],
                               text=f"{day:%Y-%m-%d}\n融資餘額 {balance / 1e8:,.2f} 億元")
    l, t, r, b = canvas.bbox(label)
    dx = max(4-l, min(0, canvas.winfo_width()-4-r))
    dy = max(4-t, min(0, canvas.winfo_height()-4-b))
    canvas.move(label, dx, dy)
    box = canvas.create_rectangle(l+dx-3, t+dy-3, r+dx+3, b+dy+3, fill=theme["surface"],
                                  outline=theme["accent"], tags=tag)
    canvas.tag_lower(box, label)


def draw_margin(canvas, rows, theme):
    canvas.delete("all")
    canvas.margin_samples = {}
    if getattr(canvas, "margin_day", None) not in {day for day, _, _ in rows}:
        canvas.margin_day = None
    w, h = canvas.winfo_width(), canvas.winfo_height()
    if not rows or w < 120 or h < 70:
        return
    left, right, top, bottom = 82, w - 16, 14, h - 24
    vals = [balance / 1e8 for _, balance, _ in rows]
    lo, hi = min(vals), max(vals)
    pad = max((hi - lo) * .08, .01)
    lo, hi = lo - pad, hi + pad
    for frac in (0, .5, 1):
        y = bottom - frac * (bottom - top)
        canvas.create_line(left, y, right, y, fill=theme["line"])
        canvas.create_text(left-6, y, text=f"{lo+frac*(hi-lo):,.2f}", anchor="e", fill=theme["muted"])
    coords = [(left+i*(right-left)/max(1, len(vals)-1), bottom-(v-lo)*(bottom-top)/(hi-lo)) for i,v in enumerate(vals)]
    if len(coords) > 1:
        canvas.create_line(*[n for xy in coords for n in xy], fill=theme["accent"], width=2)
    for (x, y), (day, balance, _) in zip(coords, rows):
        canvas.margin_samples[day] = (x, y, balance)
        canvas.create_oval(x-2, y-2, x+2, y+2, fill=theme["accent"], outline="")
    for idx, anchor in ((0,"w"),(-1,"e")):
        canvas.create_text(left if idx == 0 else right, h-11, text=str(rows[idx][0]), anchor=anchor, fill=theme["muted"])
    show_margin_selection(canvas, theme)
