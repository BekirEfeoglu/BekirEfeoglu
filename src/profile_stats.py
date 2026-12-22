"""Render the profile's contribution streaks and 31-day activity chart."""
import argparse
import math
import os
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

from generator import MONTHS, PALETTES, PROFILE_LOGINS, TURKEY, checked_weeks, mock_calendar, number, query_user

DAY = timedelta(days=1)
ACCOUNT_QUERY = """query($login: String!) {
  user(login: $login) { createdAt contributionsCollection { contributionYears } }
}"""
YEAR_QUERY = """query($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    contributionsCollection(from: $from, to: $to) {
      contributionCalendar { totalContributions weeks { contributionDays { date contributionCount } } }
    }
  }
}"""


def account_history(token, now, login):
    account = query_user(token, ACCOUNT_QUERY, login=login)
    joined = date.fromisoformat(account["createdAt"][:10])
    counts = {}
    for year in sorted(set(account["contributionsCollection"]["contributionYears"]) | {now.year}):
        first = datetime(year, 1, 1, tzinfo=TURKEY)
        end = min(datetime(year, 12, 31, 23, 59, 59, tzinfo=TURKEY), now)
        user = query_user(token, YEAR_QUERY, login=login, **{"from": first.isoformat(), "to": end.isoformat()})
        for week in checked_weeks(user):
            for item in week["contributionDays"]:
                day = date.fromisoformat(item["date"])
                if first.date() <= day <= end.date():
                    counts[day] = item["contributionCount"]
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
    """Use Turkish calendar days. An unfinished day does not break yesterday's streak."""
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
    cards = [("Toplam katkı", number(sum(counts.values())), date_range(joined, today))]
    for name, run in (("Güncel seri", current), ("En uzun seri", longest)):
        length = (run[1] - run[0]).days + 1 if run else 0
        cards.append((name, f"{length} gün", date_range(*run) if run else "—"))
    icons = (
        "M2 6L12 1L22 6L12 11Z M2 11L12 16L22 11 M2 16L12 21L22 16",
        "M13 1L3 14H11L10 22L21 9H13Z",
        "M6 3H18V9A6 6 0 0 1 6 9Z M6 5H2Q2 12 7 12 M18 5H22Q22 12 17 12 M12 15V21 M7 21H17",
    )
    parts = [f'<path d="M320 24v100m320-100v100" stroke="{colors["rim"]}"/>']
    for i, (name, value, period) in enumerate(cards):
        x = 30 + i * 320
        parts.extend((f'<path d="{icons[i]}" transform="translate({x} 19)" fill="none" '
                      f'stroke="{colors["accent"]}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>',
                      label(x + 34, 37, name, 18, colors["muted"], 600),
                      label(x, 89, value, 40, colors["accent" if i == 1 else "ink"], 700),
                      label(x, 122, period, 16, colors["muted"])))
    detail = " · ".join(f"{name} {value}" for name, value, _ in cards)
    return card(148, "GitHub katkı serileri", ("Örnek veri. " if mock else "") + detail, colors, parts)


def activity_svg(counts, today, theme, mock=False):
    colors = PALETTES[theme]
    days = [today - i * DAY for i in range(30, -1, -1)]
    values = [counts.get(d, 0) for d in days]
    # Four equally spaced integer ticks, rounded up to readable steps.
    peak = max(values)
    rough = max(1, peak / 3)
    unit = 10 ** math.floor(math.log10(rough))
    step = next(s for n in (10, 15, 20, 30, 40, 50, 60, 80, 100) if (s := n * unit // 10) >= rough)
    left, right, top, base = 62, 928, 78, 212
    total = number(sum(values))
    parts = [label(29, 40, "Son 31 gün", 22, colors["ink"], 700),
             label(186, 40, f"{total} katkı", 21, colors["accent"], 650),
             label(right, 39, date_range(days[0], today), 16, colors["muted"], anchor="end"),
             '<defs><linearGradient id="area" x2="0" y2="1">'
             f'<stop stop-color="{colors["accent"]}" stop-opacity=".35"/>'
             f'<stop offset="1" stop-color="{colors["accent"]}" stop-opacity=".02"/></linearGradient></defs>']
    for i in range(4):
        y = base - i * (base - top) / 3
        parts.extend((f'<path d="M{left} {y:.2f}H{right}" stroke="{colors["rim"]}" stroke-dasharray="3 5"/>',
                      label(47, round(y + 5, 2), i * step, 14, colors["muted"], anchor="end")))
    points = [(left + i * (right - left) / 30, base - n * (base - top) / (3 * step))
              for i, n in enumerate(values)]
    line = "M" + " L".join(f"{x:.2f} {y:.2f}" for x, y in points)
    parts.extend((f'<path d="{line}V{base}H{left}Z" fill="url(#area)"/>',
                  f'<path d="{line}" fill="none" stroke="{colors["accent"]}" stroke-width="2.8" '
                  'stroke-linejoin="round" stroke-linecap="round"/>'))
    for i, (x, y) in enumerate(points):
        radius = 5.5 if values[i] == peak and peak else 3.5
        parts.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{radius}" fill="{colors["accent"]}" '
                     f'stroke="{colors["bg"]}" stroke-width="1.5">'
                     f'<title>{days[i]}: {values[i]} katkı</title></circle>')
        if i % 5 == 0:
            parts.append(label(round(x, 2), 238, day_label(days[i], False), 14, colors["muted"], anchor="middle"))
    detail = f"Son 31 günde toplam {total} katkı."
    return card(254, "Günlük GitHub katkıları", ("Örnek veri. " if mock else "") + detail, colors, parts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mock", action="store_true", help="Use offline sample contributions")
    parser.add_argument("--out-dir", type=Path, default=Path("dist"))
    args = parser.parse_args()
    now = datetime.now(TURKEY)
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
