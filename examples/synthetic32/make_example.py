
"""Regenerate the illustrative prices. No external market data or random seeds."""
import argparse
import csv
from datetime import date, timedelta
from pathlib import Path

HISTORY = 75
ASSESSMENT = 18
SECTORS = ("DEMO-TECH", "DEMO-BANK", "DEMO-HEALTH", "DEMO-ENERGY")

FOCUS_CLOSE = (99, 98, 97, 96, 95, 99, 105, 112, 122, 124, 126, 120, 117, 112, 98, 92, 89, 87)


def trading_dates():
    result = []
    day = date(2032, 1, 5)
    while len(result) < HISTORY + ASSESSMENT:
        if day.weekday() < 5:
            result.append(day.isoformat())
        day += timedelta(days=1)
    return result


def price(cents):
    return f"{cents // 100}.{cents % 100:02d}"


def write_rows(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as dest:
        writer = csv.writer(dest, lineterminator="\n")
        writer.writerow(fields)
        writer.writerows(rows)


def generate(folder):
    folder.mkdir(parents=True, exist_ok=True)
    dates = trading_dates()
    quotes, indices, memberships, suspensions = [], [], [], []
    for n in range(1, 33):
        stock = f"DEMO-{n:02d}"
        memberships.append((stock, SECTORS[(n - 1) % len(SECTORS)]))
        if n == 8:
            memberships.append((stock, SECTORS[0]))
        previous = 5500 + 211 * n
        for t, day in enumerate(dates):
            
            sector = (n - 1) % len(SECTORS)
            common = (t * 43 + sector * 31 + t * t * 19) % 431 - 215
            individual = ((t + n) ** 2 * (n + 11) + 83 * n * t) % 357 - 178
            close = max(100, (previous * (10000 + common + individual) + 5000) // 10000)
            if n == 1 and HISTORY - 20 <= t < HISTORY:
                close = (119 - (t - HISTORY + 20)) * 100
            if n == 1 and t >= HISTORY:
                close = 100 * FOCUS_CLOSE[t - HISTORY]
            if (n, t - HISTORY) in {(4, 3), (5, 2)}:
                if n == 4:
                    suspensions.append((stock, day))
                continue
            opening = max(1, previous + (n * 17 + t * 13) % 51 - 25)
            high = max(opening, close) + 20 + (n + t) % 23
            low = min(opening, close) - 15 - (n + t) % 9
            quotes.append((stock, day, price(opening), price(high), price(low), price(close),
                           320000 + 1200 * n + ((t * 47 + n * 61) % 151) * 2100))
            previous = close
    for n, sector in enumerate(SECTORS):
        close = 70000 + 1200 * n
        for i, day in enumerate(dates):
            change = (i * 47 + n * 19 + 11 * i * i) % 651 - 325
            close = (close * (10000 + change) + 5000) // 10000
            indices.append((sector, day, price(close)))
    write_rows(folder / "quotes.csv", ("stock", "date", "open", "high", "low", "close", "volume"), quotes)
    write_rows(folder / "indices.csv", ("sector", "date", "close"), indices)
    write_rows(folder / "memberships.csv", ("stock", "sector"), memberships)
    write_rows(folder / "suspensions.csv", ("stock", "date"), suspensions)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(__file__).parent / "input")
    generate(parser.parse_args().output)
