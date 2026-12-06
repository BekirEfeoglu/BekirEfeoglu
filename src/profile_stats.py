"""Render the profile's contribution streaks and 31-day activity chart."""
import argparse
import math
import os
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from xml.sax.saxutils import escape

from generator import PALETTES, PROFILE_LOGINS, mock_calendar, query_user

DAY = timedelta(days=1)
MONTHS = "Oca Şub Mar Nis May Haz Tem Ağu Eyl Eki Kas Ara".split()
ACCOUNT_QUERY = """query($login: String!) {
  user(login: $login) { createdAt contributionsCollection { contributionYears } }
}"""
YEAR_QUERY = """query($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    contributionsCollection(from: $from, to: $to) {
      contributionCalendar { weeks { contributionDays { date contributionCount } } }
    }
  }
}"""


def account_history(token, now, login):
    account = query_user(token, ACCOUNT_QUERY, login=login)
    joined = date.fromisoformat(account["createdAt"][:10])
    counts = {}
    for year in sorted(set(account["contributionsCollection"]["contributionYears"]) | {now.year}):
        first = date(year, 1, 1)
        end = min(datetime(year, 12, 31, 23, 59, 59, tzinfo=timezone.utc), now)
        user = query_user(token, YEAR_QUERY, login=login, **{"from": f"{first}T00:00:00Z", "to": end.isoformat()})
        calendar = user["contributionsCollection"]["contributionCalendar"]
        if not calendar["weeks"]:
            raise ValueError(f"{year} için katkı takvimi alınamadı.")
        for week in calendar["weeks"]:
            for item in week["contributionDays"]:
                day = date.fromisoformat(item["date"])
                if first <= day <= end.date():
                    count = item["contributionCount"]
                    if type(count) is not int or count < 0:
                        raise ValueError(f"{day} için geçersiz katkı sayısı.")
                    counts[day] = count
    return counts, joined


def fetch_history(token, now):
    counts = Counter()
    join_dates = []
    for login in PROFILE_LOGINS:
        daily_counts, joined = account_history(token, now, login)
        counts.update(daily_counts)
        join_dates.append(joined)
    return counts, min(join_dates)


def contribution_runs(counts, today):
    """Use UTC calendar days. An unfinished day does not break yesterday's streak."""
    current = longest = None
    for day in sorted(d for d, count in counts.items() if count > 0 and d <= today):
        start = current[0] if current and day - current[1] == DAY else day
        current = (start, day)
        if longest is None or day - start > longest[1] - longest[0]:
            longest = current
    if current and today - current[1] > DAY:
        current = None
    return current, longest


def day_label(day, year=True):
    label = f"{day.day} {MONTHS[day.month - 1]}"
    return f"{label} {day.year}" if year else label


def date_range(first, last):
    if first == last:
        return day_label(first)
    return f"{day_label(first, first.year != last.year)} – {day_label(last)}"


def label(x, y, value, size, fill, weight=500, anchor="start"):
    return (f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" '
            f'font-weight="{weight}" fill="{fill}">{escape(str(value))}</text>')


def card(height, title, detail, p, content):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 {height}" width="960" '
            f'height="{height}" role="img" aria-labelledby="title desc"><title id="title">{escape(title)}</title>'
            f'<desc id="desc">{escape(detail)}</desc><rect x=".5" y=".5" width="959" height="{height - 1}" '
            f'rx="9" fill="{p["bg"]}" stroke="{p["rim"]}"/><g font-family="system-ui,sans-serif">'
            + "".join(content) + '</g></svg>\n')


def streak_svg(counts, joined, today, theme, mock=False):
    colors = PALETTES[theme]
    current, longest = contribution_runs(counts, today)
    cards = [("Toplam katkı", f"{sum(counts.values()):,}".replace(",", "."), date_range(joined, today))]
    for name, run in (("Güncel seri", current), ("En uzun seri", longest)):
        length = (run[1] - run[0]).days + 1 if run else 0
        cards.append((name, f"{length} gün", date_range(*run) if run else "—"))
    parts = [f'<rect x="321" y="1" width="318" height="146" fill="{colors["panel"]}"/>',
             f'<path d="M320 22v104m320-104v104" stroke="{colors["rim"]}"/>']
    for i, (name, number, period) in enumerate(cards):
        x = 160 + i * 320
        parts.extend((label(x, 37, name, 19, colors["muted"], 600, "middle"),
                      label(x, 89, number, 42, colors["accent" if i == 1 else "ink"], 720, "middle"),
                      label(x, 122, period, 15, colors["muted"], anchor="middle")))
    detail = " · ".join(f"{name}: {number}" for name, number, _ in cards)
    return card(148, "GitHub katkı serileri", ("Örnek veri. " if mock else "") + detail, colors, parts)


def activity_svg(counts, today, theme, mock=False):
    colors = PALETTES[theme]
    days = [today - i * DAY for i in range(30, -1, -1)]
    values = [counts.get(d, 0) for d in days]
    # Four equally spaced integer ticks, rounded up to readable steps.
    rough = max(1, max(values) / 3)
    unit = 10 ** math.floor(math.log10(rough))
    step = next(n * unit for n in (1, 2, 5, 10) if n * unit >= rough)
    left, right, top, base = 62, 928, 78, 212
    parts = [label(29, 39, "Günlük katkılar", 24, colors["ink"], 650),
             label(right, 37, date_range(days[0], today), 16, colors["muted"], anchor="end")]
    for i in range(4):
        y = base - i * (base - top) / 3
        parts.extend((f'<path d="M{left} {y:.2f}H{right}" stroke="{colors["rim"]}" stroke-dasharray="3 5"/>',
                      label(47, round(y + 5, 2), i * step, 14, colors["muted"], anchor="end")))
    points = [(left + i * (right - left) / 30, base - n * (base - top) / (3 * step))
              for i, n in enumerate(values)]
    line = "M" + " L".join(f"{x:.2f} {y:.2f}" for x, y in points)
    parts.extend((f'<path d="{line}V{base}H{left}Z" fill="{colors["accent"]}" fill-opacity=".12"/>',
                  f'<path d="{line}" fill="none" stroke="{colors["accent"]}" stroke-width="2.8" '
                  'stroke-linejoin="round" stroke-linecap="round"/>'))
    for i, (x, y) in enumerate(points):
        parts.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="3" fill="{colors["accent"]}">'
                     f'<title>{days[i]}: {values[i]} katkı</title></circle>')
        if i % 5 == 0:
            parts.append(label(round(x, 2), 238, day_label(days[i], False), 14, colors["muted"], anchor="middle"))
    detail = f"Son 31 günde toplam {sum(values)} katkı."
    return card(254, "Günlük GitHub katkıları", ("Örnek veri. " if mock else "") + detail, colors, parts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mock", action="store_true", help="Use offline sample contributions")
    parser.add_argument("--out-dir", type=Path, default=Path("dist"))
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    try:
        if args.mock:
            counts = {day.date: day.count for day in mock_calendar().values()}
            joined = min(counts)
        else:
            counts, joined = fetch_history(os.getenv("GH_PAT") or os.getenv("GITHUB_TOKEN"), now)
        args.out_dir.mkdir(parents=True, exist_ok=True)
        for theme in PALETTES:
            cards = {"streak": streak_svg(counts, joined, now.date(), theme, args.mock),
                     "activity": activity_svg(counts, now.date(), theme, args.mock)}
            for kind, svg in cards.items():
                target = args.out_dir / f"{kind}-{theme}.svg"
                target.write_text(svg, encoding="utf-8", newline="\n")
                print(target)
    except (ValueError, KeyError, TypeError, OSError) as err:
        parser.exit(1, f"profile_stats: {err}\n")


if __name__ == "__main__":
    main()
