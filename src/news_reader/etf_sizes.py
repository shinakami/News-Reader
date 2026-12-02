"""Dated ETF assets, in NT$100 million. Never infer a data date from a quote."""
import json
import math
import os
import re
import tempfile
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path


@dataclass(frozen=True)
class Size:
    value: float
    day: str
    checked: str
    name: str


def profile_size(code, page, checked):
    marker = re.search(r'"QuoteETFStore"\s*:\s*\{\s*"etfInfo"\s*:\s*\{\s*"data"\s*:\s*\{\s*"basicInfo"\s*:\s*(?=\{)', page)
    if not marker:
        raise ValueError("無 ETF 基本資料")
    # Yahoo sometimes serializes optional JS properties as undefined.
    obj, _ = json.JSONDecoder().raw_decode(re.sub(r'(:\s*)undefined(?=\s*[,}])', r'\1null', page[marker.end():]))
    if obj.get("symbol") != code + ".TW" or (obj.get("currency") or {}).get("local") not in ("新台幣", "新臺幣"):
        raise ValueError("代號或幣別不符")
    value = float(str(obj["totalAssets"]).replace(",", "")) / 100_000_000
    day = date.fromisoformat(obj["totalAssetsDate"].replace("/", "-")).isoformat()
    if not math.isfinite(value) or value <= 0 or day > checked:
        raise ValueError("無效規模或日期")
    return Size(value, day, checked, obj.get("name") or code)


class SizeCache:
    def __init__(self, path=None):
        self.path = path or Path(os.getenv("LOCALAPPDATA") or Path.home()) / "News-Reader" / "etf-sizes.json"
        self.items = {}
        self.catalog = {}
        self.dirty = False
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("sizes"), dict):
                self.catalog = {k: v for k, v in (raw.get("catalog") or {}).items()
                                if re.fullmatch(r"00[0-9A-Z]+", k) and isinstance(v, str)}
                raw = raw["sizes"]
            for code, data in raw.items():
                try:
                    entry = Size(**data)
                    if re.fullmatch(r"00[0-9A-Z]+", code) and math.isfinite(entry.value) and entry.value >= 0:
                        date.fromisoformat(entry.checked)
                        if entry.day:
                            date.fromisoformat(entry.day)
                        self.items[code] = entry
                except (TypeError, ValueError):
                    continue
        except (OSError, ValueError, AttributeError):
            pass

    def put(self, code, entry):
        old = self.items.get(code)
        if old and old.day > entry.day:
            return
        if old != entry:
            self.items[code] = entry
            self.dirty = True

    def set_catalog(self, catalog):
        if catalog and catalog != self.catalog:
            self.catalog = catalog
            self.dirty = True

    def save(self):
        if not self.dirty:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent, delete=False) as f:
                tmp = f.name
                json.dump({"catalog": self.catalog, "sizes": {k: asdict(v) for k, v in self.items.items()}},
                          f, ensure_ascii=False)
            os.replace(tmp, self.path)
            self.dirty = False
        finally:
            if tmp and os.path.exists(tmp):
                os.unlink(tmp)
