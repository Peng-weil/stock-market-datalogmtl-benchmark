
from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path


@dataclass(frozen=True)
class Quote:
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal


def iso_day(value):
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"无效日期 {value!r}，应为 YYYY-MM-DD") from exc
    if parsed.isoformat() != value:
        raise ValueError(f"日期格式须为 YYYY-MM-DD，收到 {value!r}")
    return value


def records(path, fields):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ValueError(f"{path.name}: 表头为空或列名重复")
        missing = set(fields) - set(reader.fieldnames)
        if missing:
            raise ValueError(f"{path.name}: 缺少列 {sorted(missing)}")
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"{path.name}:{reader.line_num}: 列数与表头不同")
            row = {field: row[field].strip() for field in fields}
            if not all(row.values()):
                raise ValueError(f"{path.name}:{reader.line_num}: 必填字段为空")
            if "date" in row:
                try:
                    iso_day(row["date"])
                except ValueError as exc:
                    raise ValueError(f"{path.name}:{reader.line_num}: {exc}") from exc
            yield row, f"{path.name}:{reader.line_num}"


def number(row, field, origin):
    try:
        value = Decimal(row[field])
    except InvalidOperation as exc:
        raise ValueError(f"{origin}: {field} 不是有效数值") from exc
    if not value.is_finite() or value < 0 or (field != "volume" and value == 0):
        raise ValueError(f"{origin}: {field} 必须有限，价格须为正，成交量须非负")
    return value


@dataclass
class Market:
    quotes: dict
    indices: dict
    memberships: dict
    suspensions: set
    calendar: list
    stock_id: dict
    sector_id: dict
    window_names: dict | None = None

    def window_id(self, stock, dates):
        if self.window_names is not None:
            return self.window_names[stock]
        return f"W{self.stock_id[stock]}_{dates[0].replace('-', '')}_{dates[-1].replace('-', '')}"


def read_market(folder: Path):
    quotes, indices, links = defaultdict(dict), defaultdict(dict), defaultdict(set)
    suspended = set()
    prices = ("open", "high", "low", "close", "volume")
    for row, origin in records(folder / "quotes.csv", ("stock", "date", *prices)):
        stock, day = row["stock"], row["date"]
        if day in quotes[stock]:
            raise ValueError(f"{origin}: 股票与日期重复 {stock}, {day}")
        quote = Quote(*(number(row, field, origin) for field in prices))
        if quote.low > min(quote.open, quote.close) or quote.high < max(quote.open, quote.close):
            raise ValueError(f"{origin}: 开盘或收盘在最低价、最高价之外")
        quotes[stock][day] = quote

    for row, origin in records(folder / "indices.csv", ("sector", "date", "close")):
        sector, day = row["sector"], row["date"]
        if day in indices[sector]:
            raise ValueError(f"{origin}: 行业与日期重复 {sector}, {day}")
        indices[sector][day] = number(row, "close", origin)

    if not quotes or not indices:
        raise ValueError("quotes.csv 和 indices.csv 都需要行情")
    for row, origin in records(folder / "memberships.csv", ("stock", "sector")):
        stock, sector = row["stock"], row["sector"]
        if stock not in quotes or sector not in indices or sector in links[stock]:
            raise ValueError(f"{origin}: 未知股票、未知行业或重复归属 {stock}, {sector}")
        links[stock].add(sector)

    
    days = set().union(*(series.keys() for series in indices.values()))
    for stock, series in quotes.items():
        outside = set(series) - days
        if outside:
            raise ValueError(f"{stock}: 报价日期不在市场日历内 {min(outside)}")
    path = folder / "suspensions.csv"
    if path.exists():
        for row, origin in records(path, ("stock", "date")):
            stock, day = row["stock"], row["date"]
            if (
                stock not in quotes
                or day not in days
                or day in quotes[stock]
                or (stock, day) in suspended
            ):
                raise ValueError(f"{origin}: 停牌记录重复或与股票、日历、报价冲突 {stock}, {day}")
            suspended.add((stock, day))
    stock_ids = {s: "S" + s.encode().hex() for s in sorted(quotes)}
    sector_ids = {s: "I" + s.encode().hex() for s in sorted(indices)}
    return Market(
        dict(quotes),
        dict(indices),
        {s: tuple(sorted(links[s])) for s in quotes},
        suspended,
        sorted(days),
        stock_ids,
        sector_ids,
    )
