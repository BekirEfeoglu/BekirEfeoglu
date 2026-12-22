"""Compile a GitHub contribution calendar to a pair of self-contained SMIL images."""
import argparse
import bisect
import json
import math
import os
import random
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from xml.sax.saxutils import escape

PROFILE_LOGINS = ("BekirEfeoglu", "befeogluu")
# Türkiye is UTC+3 all year since 2016. A fixed offset needs no tzdata package on Windows.
TURKEY = timezone(timedelta(hours=3))
MONTHS = "Oca Şub Mar Nis May Haz Tem Ağu Eyl Eki Kas Ara".split()
CYCLE = 26
HOME = (68, 99)
LEVELS = ("NONE", "FIRST_QUARTILE", "SECOND_QUARTILE", "THIRD_QUARTILE", "FOURTH_QUARTILE")
STRATEGIES = ("adaptive_contour", "zigzag")
QUERY = """query Activity($login: String!) {
  user(login: $login) {
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks { firstDay contributionDays { date contributionCount contributionLevel } }
      }
    }
  }
}"""


@dataclass(frozen=True)
class Day:
    date: date
    count: int
    level: int


def account_cells(weeks, first):
    cells = {}
    for week in weeks:
        for item in week["contributionDays"]:
            day = date.fromisoformat(item["date"])
            col, row = divmod((day - first).days, 7)
            if 0 <= col < 52:
                count = item["contributionCount"]
                level = LEVELS.index(item["contributionLevel"])
                if type(count) is not int or count < 0 or (count == 0) != (level == 0):
                    raise ValueError("GitHub katkı sayısı ve seviyesi tutarsız.")
                if (col, row) in cells:
                    raise ValueError("GitHub takviminde yinelenen gün var.")
                cells[col, row] = Day(day, count, level)
    if not cells:
        raise ValueError("GitHub görünür haftalar için gün döndürmedi.")
    return cells


def parse_weeks(weeks, *other_calendars):
    """Align all accounts to the same 52 Sundays and mill one pocket per Turkish date."""
    calendars = (weeks, *other_calendars)
    if not all(calendars):
        raise ValueError("GitHub boş bir takvim döndürdü.")
    last_week = max(date.fromisoformat(w["firstDay"]) for calendar in calendars for w in calendar)
    first = last_week - timedelta(weeks=51)
    cells = {}
    for calendar in calendars:
        for position, day in account_cells(calendar, first).items():
            previous = cells.get(position)
            if previous:
                day = Day(day.date, previous.count + day.count, max(previous.level, day.level))
            cells[position] = day
    return cells


def query_user(token, query, *, login=PROFILE_LOGINS[0], **variables):
    if not token:
        raise ValueError("Canlı veri için GITHUB_TOKEN veya GH_PAT gerekli. Örnek veri için --mock kullanın.")
    request = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": query, "variables": {"login": login, **variables}}).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                 "User-Agent": "cam-activity-svg", "Time-Zone": "Europe/Istanbul"},
    )
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                payload = json.load(response)
            break
        except urllib.error.HTTPError as err:
            if err.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise ValueError(f"GitHub GraphQL HTTP {err.code}.") from None
        except (urllib.error.URLError, TimeoutError) as err:
            if attempt == 2:
                raise ValueError("GitHub GraphQL bağlantısı kurulamadı.") from err
        time.sleep(2 ** attempt)
    if payload.get("errors") or not (payload.get("data") or {}).get("user"):
        raise ValueError(f"GitHub {login} için katkı verisini döndürmedi. Hesap ve token erişimini kontrol edin.")
    return payload["data"]["user"]


def checked_weeks(user):
    """Check the full GitHub response before trimming dates or merging accounts."""
    calendar = user["contributionsCollection"]["contributionCalendar"]
    weeks = calendar["weeks"]
    counts = {}
    for week in weeks:
        for item in week["contributionDays"]:
            day, count = item["date"], item["contributionCount"]
            if day in counts or type(count) is not int or count < 0:
                raise ValueError(f"{day} için yinelenen veya geçersiz katkı verisi.")
            counts[day] = count
    if not counts or sum(counts.values()) != calendar["totalContributions"]:
        raise ValueError("Günlük katkılar GitHub toplamıyla uyuşmuyor veya takvim boş.")
    return weeks


def fetch_calendar(token):
    calendars = []
    for login in PROFILE_LOGINS:
        user = query_user(token, QUERY, login=login)
        calendars.append(checked_weeks(user))
    return parse_weeks(*calendars)


def mock_calendar():
    today = datetime.now(TURKEY).date()
    sunday = today - timedelta(days=(today.weekday() + 1) % 7, weeks=51)
    rng = random.Random(6061)
    cells = {}
    for col in range(52):
        activity = 0.52 + 0.26 * math.sin(col * 0.47)
        for row in range(7):
            day = sunday + timedelta(weeks=col, days=row)
            if day > today:
                continue
            chance = activity * (0.53 if row in (0, 6) else 1)
            count = 1 + int(rng.random() ** 1.7 * 17) if rng.random() < chance else 0
            level = bisect.bisect_left([0, 3, 7, 12], count)
            cells[col, row] = Day(day, count, level)
    return cells


def center(cell):
    col, row = cell
    return HOME[0] + 6 + 16 * col, HOME[1] + 6 + 16 * row


def traverse(cells, strategy):
    scan = [(col, row) for row in range(7)
            for col in (range(52) if row % 2 == 0 else reversed(range(52)))]
    if strategy == "zigzag":
        return scan
    # Compare a nearest-neighbour tour with two serpentine tours on the occupied cells.
    occupied = {cell for cell, day in cells.items() if day.count}
    remaining = set(occupied)
    greedy = []
    last = HOME
    while remaining:
        def next_cost(cell):
            x, y = center(cell)
            return ((x - 3 - last[0]) ** 2 + (y - last[1]) ** 2, cell)
        cell = min(remaining, key=next_cost)
        remaining.remove(cell)
        greedy.append(cell)
        x, y = center(cell)
        last = (x + 3, y)

    def transit_distance(order):
        last = HOME
        length = 0
        for cell in order:
            x, y = center(cell)
            length += math.dist(last, (x - 3, y))
            last = (x + 3, y)
        return length + math.dist(last, HOME)

    by_row = [c for c in scan if c in occupied]
    by_col = sorted(occupied, key=lambda c: (c[0], c[1] if c[0] % 2 == 0 else -c[1]))
    return min((greedy, by_row, by_col), key=transit_distance)


@dataclass(frozen=True)
class Move:
    start: float
    end: float
    origin: tuple
    dest: tuple
    cell: tuple | None = None

    @property
    def feed(self):
        return self.cell is not None


def plan_cycle(cells, strategy):
    legs = []
    position = HOME

    def travel(dest, cell=None):
        nonlocal position
        distance = math.dist(position, dest)
        if distance:
            weight = distance * (1 + cells[cell].level * 0.1) if cell is not None else distance / 3.7
            legs.append((position, dest, cell, weight))
            position = dest

    for cell in traverse(cells, strategy):
        x, y = center(cell)
        if cell in cells and cells[cell].count:
            travel((x - 3, y))         # Approach at clearance height.
            travel((x + 3, y), cell)   # Plunge at entry and mill across the pocket.
        else:
            travel((x, y))
    travel(HOME)
    if not legs:
        return [Move(0, CYCLE, HOME, HOME)]
    start, finish = 1.4, 24.4
    moves = [Move(0, start, HOME, HOME)]
    total = sum(leg[3] for leg in legs)
    # Sparse calendars can finish early instead of spending seconds on one pocket.
    scale = min((finish - start) / total, .04)
    for origin, dest, cell, weight in legs:
        end = start + weight * scale
        moves.append(Move(start, end, origin, dest, cell))
        start = end
    moves.append(Move(start, CYCLE, HOME, HOME))
    return moves


PALETTES = {
    "dark": dict(bg="#0D1923", panel="#142633", grid="#213847", ink="#F2F8FA",
                 muted="#AAC0CC", faint="#8DA9B9", accent="#56E6D1", empty="#233B49",
                 rim="#304B5C", spark="#C7FFF6", stock=("#206665", "#189087", "#23C6AE", "#77F5D7")),
    "light": dict(bg="#FFFFFF", panel="#F1F6F8", grid="#DCE7EC", ink="#122A37",
                  muted="#436072", faint="#506F7D", accent="#00766B", empty="#D9E6EB",
                  rim="#BDCFD8", spark="#FFFFFF", stock=("#8AD9CC", "#3AB9AC", "#009184", "#00584F")),
}


def number(n):
    return f"{n:,}".replace(",", ".")


def fraction(t):
    return f"{t / CYCLE:.7f}".rstrip("0").rstrip(".") or "0"


def animate(attr, samples, *, linear=False, transform=False):
    """Encode one global timeline. Discrete channels keep only changes."""
    kept = []
    for t, value in samples:
        if linear or not kept or value != kept[-1][1] or t == CYCLE:
            kept.append((t, value))
    if len({v for _, v in kept}) == 1:
        return ""
    tag = "animateTransform" if transform else "animate"
    extra = ' type="translate"' if transform else ""
    times = ";".join(fraction(t) for t, _ in kept)
    values = ";".join(str(v) for _, v in kept)
    mode = "linear" if linear else "discrete"
    return (f'<{tag} attributeName="{attr}"{extra} calcMode="{mode}" dur="{CYCLE}s" '
            f'repeatCount="indefinite" keyTimes="{times}" values="{values}"/>')


def digit_readout(x, y, samples, ink):
    """A miniature clipped digit strip per column; punctuation stays in place."""
    parts = []
    for i, char in enumerate(samples[0][1]):
        left = x + i * 8.5
        if char in ".-":
            parts.append(f'<text x="{left}" y="{y}" fill="{ink}">{char}</text>')
            continue
        changes = [(t, -17 * "0123456789 ".index(value[i])) for t, value in samples]
        parts.append(f'<svg x="{left}" y="{y - 12}" width="9" height="16" overflow="hidden">'
                     f'<use href="#digits" y="{changes[0][1]}">{animate("y", changes)}</use></svg>')
    return "".join(parts)


def dro_samples(moves):
    # Digital controller refresh at 25 Hz, with an exact sample at every change of motion.
    ends = [m.end for m in moves]
    times = sorted({i / 25 for i in range(CYCLE * 25 + 1)} | {m.start for m in moves})
    axes = [[], []]
    for t in times:
        m = moves[min(bisect.bisect_right(ends, t), len(moves) - 1)]
        u = (t - m.start) / (m.end - m.start)
        for i, axis in enumerate(axes):
            position = m.origin[i] + u * (m.dest[i] - m.origin[i])
            mm = abs(position - HOME[i]) / 2
            axis.append((t, f"{mm:06.2f}" if i == 0 else f"-{mm:05.2f}"))
    return axes


def text_at(x, y, value, *, size=10, color="muted", weight=500, extra=""):
    return (f'<text x="{x}" y="{y}" class="{color}" font-size="{size}" '
            f'font-weight="{weight}" {extra}>{escape(str(value))}</text>')


def path(d, attrs):
    return f'<path d="{d}" {attrs}/>'


def definitions(p):
    return f"""<style>
text{{font-family:system-ui,'Segoe UI',sans-serif;font-variant-numeric:tabular-nums}}
.dro text,#digits text{{font-family:Consolas,'Liberation Mono',monospace}}
.ink{{fill:{p['ink']}}}.muted{{fill:{p['muted']}}}.faint{{fill:{p['faint']}}}.accent{{fill:{p['accent']}}}
.burst{{opacity:0;animation:chip {CYCLE}s ease-out infinite;transform-origin:0 0}}
@keyframes chip{{0%{{opacity:0;transform:scale(.6)}}.15%{{opacity:.9}}
.88%,100%{{opacity:0;transform:scale(1.55) rotate(24deg)}}}}
.still{{display:none}}
@media (prefers-reduced-motion:reduce){{
  .motion,.burst{{display:none}}.still{{display:inline}}.cell{{opacity:1!important}}
}}
</style><defs>
<linearGradient id="steel" x2="1" y2=".25">
<stop stop-color="#516577"/><stop offset=".21" stop-color="#F3FBFF"/>
<stop offset=".47" stop-color="#96ADBF"/><stop offset=".72" stop-color="#43586C"/>
<stop offset=".9" stop-color="#D0E3EF"/><stop offset="1" stop-color="#6F8699"/></linearGradient>
<radialGradient id="shine" cx=".35" cy=".25" r=".78">
<stop stop-color="#FFFFFF"/><stop offset=".5" stop-color="#A2B9CC"/><stop offset="1" stop-color="#405369"/>
</radialGradient>
<radialGradient id="glow"><stop stop-color="#46FDE4" stop-opacity=".8"/>
<stop offset="1" stop-color="#16DCC7" stop-opacity="0"/></radialGradient>
<pattern id="blank" patternUnits="userSpaceOnUse" x="68" y="99" width="16" height="16">
<rect width="12" height="12" rx="2" fill="{p['empty']}"/></pattern>
<g id="stock"><rect width="12" height="12" rx="2"/>
<path d="M1 10V2Q1 1 2 1H10" fill="none" stroke="#fff" opacity=".24" stroke-width=".9"/>
<path d="M2 11H10Q11 11 11 9" fill="none" stroke="#002834" opacity=".22"/></g>
<g id="bolt"><circle r="5.8" fill="url(#steel)" stroke="{p['rim']}"/>
<path d="M-2.7 0l1.35-2.34h2.7L2.7 0 1.35 2.34h-2.7z" fill="#263C4A"/></g>
<g id="swarf" fill="none" stroke-linecap="round" stroke-width="1.55">
<path d="M9 -8q5 -7 9 -5M-10 7q-3 6 -8 4M3 12l2 5" stroke="{p['accent']}"/>
<path d="M-9 -9l-4 -5M12 4l6 3M-4 12l-2 3" stroke="{p['spark']}"/></g>
<g id="flute"><path d="M0 -1C3 -4 2 -8 -1 -11C5 -12 10 -7 10 -2L4 1Z"
 fill="url(#steel)" stroke="#253647" stroke-width=".8"/>
<path d="M0 -10Q7 -10 9 -3L4 -4Z" fill="#EAFBFF" opacity=".62"/></g>
<g id="digits" font-size="15" font-weight="650" fill="{p['ink']}">""" + "".join(
        f'<text y="{12 + i * 17}">{i}</text>' for i in range(10)
    ) + "</g></defs>"


def controller(p, cells, moves):
    total = sum(d.count for d in cells.values())
    parts = [
        '<g transform="translate(38 31) rotate(32)">',
        '<path fill="url(#steel)" d="M-10 -20H10V-10L6 -5V19H-6V-5L-10 -10Z"/>',
        '<path d="M-10 -14H10M-6 -5H6M-6 5L6 -1M-6 12L6 6M-6 19L6 13" '
        'fill="none" stroke="#243D50" stroke-width="2.5"/>',
        f'<path d="M-10 -10H10" stroke="{p["accent"]}" stroke-width="3"/></g>',
        text_at(71, 30, "Bekir Efeoğlu", size=22, color="ink", weight=700),
        text_at(72, 50, "CNC katkı takvimi", size=13, weight=550),
        text_at(935, 30, f"{number(total)} katkı", size=22, color="accent", weight=700, extra='text-anchor="end"'),
        text_at(935, 50, "Son 52 hafta", size=13, extra='text-anchor="end"'),
        '<g class="motion dro">',
        path("M322 17V49M637 17V49", f'stroke="{p["rim"]}"'),
    ]
    for x, axis, samples in zip((349, 453), "XY", dro_samples(moves)):
        parts += [text_at(x, 26, axis + " / mm", size=11), digit_readout(x, 47, samples, p["ink"])]
    parts.append(text_at(558, 26, "Z / mm", size=11))
    for cutting, depth in ((False, "+5.00"), (True, "−2.50")):
        state = [(m.start, int(m.feed == cutting)) for m in moves] + [(CYCLE, int(not cutting))]
        parts += [f'<g opacity="{state[0][1]}">', animate("opacity", state),
                  text_at(558, 47, depth, size=15, color="ink", weight=650), '</g>']
    parts += ['</g><g class="still">', text_at(480, 37, "GitHub", size=15, extra='text-anchor="middle"'), '</g>']
    return "".join(parts)


def plate(p, cells, strategy, source):
    days = sorted(d.date for d in cells.values())
    span = f"{days[0]:%d.%m.%Y} – {days[-1]:%d.%m.%Y}" if days else "—"
    mode = "Zikzak" if strategy == "zigzag" else "Adaptif kontur"
    parts = [
        f'<rect x="16.5" y="65.5" width="927" height="171" rx="7" fill="{p["panel"]}" stroke="{p["rim"]}"/>',
        text_at(68, 229, f"G54  /  {mode}  ·  T01  Ø8 mm", size=11, color="muted", weight=600),
        text_at(896, 229, ("Örnek veri   ·   " if source == "MOCK" else "") + span,
                size=11, extra='text-anchor="end"'),
    ]
    if cells:
        # Stop the last column at today so future days do not look like zeros.
        last = max(cells)
        parts.append(path(f"M68 99H{80 + 16 * last[0]}v{16 * last[1] + 12}h-12V207H68Z",
                          'fill="url(#blank)"'))
    ticks = []
    for i in range(104):
        x = HOME[0] + i * 8
        ticks.append(f"M{x} 94v-{5 if i % 8 == 0 else 2}")
    parts.append(path("".join(ticks), f'stroke="{p["faint"]}" stroke-width=".8"'))
    for i, label in ((1, "Pzt"), (3, "Çar"), (5, "Cum")):
        parts.append(text_at(57, 109 + i * 16, label, size=11, extra='text-anchor="end"'))
    for i in range(52):
        first = cells.get((i, 0))
        if first and first.date.day <= 7:
            parts.append(text_at(68 + 16 * i, 84, MONTHS[first.date.month - 1], size=12, weight=600))
    for x in (31, 929):
        for y in (80, 222):
            parts.append(f'<use href="#bolt" x="{x}" y="{y}"/>')
    return "".join(parts)


def machining(p, cells, moves):
    hits = [m for m in moves if m.feed]
    if not hits:
        return ""
    # Rank combined counts in this window. Tied days always get the same shade.
    counts = sorted(cells[m.cell].count for m in hits)
    stock, chips = [], []
    for m in hits:
        day = cells[m.cell]
        cx, cy = center(m.cell)
        shade = 4 * bisect.bisect_left(counts, day.count) // len(counts)
        reveal = animate("opacity", [(0, .58), (m.start, .58), (m.end, 1), (CYCLE, 1)], linear=True)
        stock.append(f'<use class="cell" href="#stock" x="{cx - 6}" y="{cy - 6}" fill="{p["stock"][shade]}">'
                     f'<title>{day.date} · {day.count} katkı</title>{reveal}</use>')
        chips.append(f'<g transform="translate({cx} {cy}) rotate({(cx + cy) % 90})">'
                     f'<use class="burst" href="#swarf" style="animation-delay:{m.start:.6f}s"/></g>')

    # A short dash follows the same distance and time samples as the cutter.
    distance = 0
    locations, offsets = [], []
    for m in moves:
        locations.append((m.start, f"{m.origin[0]} {m.origin[1]}"))
        offsets.append((m.start, round(48 - distance, 2)))
        distance += math.dist(m.origin, m.dest)
    locations.append((CYCLE, locations[-1][1]))
    offsets.append((CYCLE, offsets[-1][1]))
    route = "M" + "L".join(point for _, point in locations)
    visibility = [(0, 0), (moves[1].start, 1), (moves[-1].start, 0), (CYCLE, 0)]
    return "".join([
        *stock, '<g class="motion">', *chips,
        '<g opacity="0">', animate("opacity", visibility),
        f'<path d="{route}" fill="none" stroke="{p["accent"]}" stroke-width="2.5" '
        f'stroke-linecap="round" stroke-dasharray="48 {math.ceil(distance) + 48}">',
        animate("stroke-dashoffset", offsets, linear=True), '</path></g>',
        f'<g id="cutter" transform="translate({HOME[0]} {HOME[1]})">',
        animate("transform", locations, linear=True, transform=True),
        '<circle r="24" fill="url(#glow)"/>',
        '<circle cy="2" r="14" fill="#001C28" opacity=".45"/>',
        '<circle r="13" fill="url(#shine)" stroke="#173744"/>',
        '<circle r="11" fill="#203747" stroke="#D6EBF7" stroke-width=".7"/>',
        '<g><animateTransform attributeName="transform" type="rotate" '
        'from="0" to="360" dur=".8s" repeatCount="indefinite"/>',
        *(f'<use href="#flute" transform="rotate({i})"/>' for i in range(0, 360, 90)),
        '</g><circle r="3.5" fill="url(#shine)" stroke="#162C3D"/>',
        '<circle r="1.45" fill="#132D3D"/>',
        path("M-18 0h4m28 0h4M0-18v4m0 28v4", f'stroke="{p["accent"]}" stroke-width="1.8"'),
        '</g></g>',
    ])


def footer(p, cells, moves):
    total = sum(d.count for d in cells.values())
    active = sum(d.count > 0 for d in cells.values())
    removed, progress = 0, [(0, 0)]
    for m in moves:
        if m.feed:
            removed += cells[m.cell].count
            progress.append((m.end, 100 * removed // total))
    progress.append((CYCLE, progress[-1][1]))
    parts = [
        text_at(27, 261, f"{active} aktif gün", size=16, color="ink", weight=650),
        '<g class="motion dro">',
        text_at(208, 261, "Kesim", size=14, weight=600),
        f'<rect x="268" y="251" width="300" height="9" rx="4.5" fill="{p["grid"]}"/>',
        f'<rect id="removed" x="268" y="251" width="0" height="9" rx="4.5" fill="{p["accent"]}">',
        animate("width", [(t, v * 3) for t, v in progress]), '</rect>',
        text_at(583, 261, "%", size=14, weight=650),
        digit_readout(594, 261, [(t, f"{v:<3}") for t, v in progress], p["ink"]), '</g>',
        text_at(757, 260, "Az", size=13, weight=550),
        text_at(909, 260, "Çok", size=13, weight=550),
    ]
    for i, color in enumerate((p["empty"], *p["stock"])):
        parts.append(f'<rect x="{789 + i * 23}" y="248" width="15" height="15" rx="3" fill="{color}"/>')
    return "".join(parts)


def render_svg(cells, moves, theme, strategy, source):
    p = PALETTES[theme]
    mode = "zikzak" if strategy == "zigzag" else "adaptif kontur"
    return "\n".join([
        '<svg xmlns="http://www.w3.org/2000/svg" width="960" height="285" viewBox="0 0 960 285" '
        'role="img" aria-labelledby="title desc">',
        '<title id="title">Bekir Efeoğlu · CNC katkı takvimi</title>',
        f'<desc id="desc">Son 52 haftada {number(sum(d.count for d in cells.values()))} katkı. '
        f'Dört ağızlı freze, {mode}, {CYCLE} saniye. {source}.</desc>',
        definitions(p), f'<rect x=".5" y=".5" width="959" height="284" rx="10" fill="{p["bg"]}" stroke="{p["rim"]}"/>',
        controller(p, cells, moves), plate(p, cells, strategy, source),
        machining(p, cells, moves), footer(p, cells, moves), '</svg>\n',
    ])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mock", action="store_true", help="Generate a repeatable offline example")
    parser.add_argument("--strategy", choices=STRATEGIES, default=STRATEGIES[0])
    parser.add_argument("--out-dir", type=Path, default=Path("dist"))
    args = parser.parse_args()
    try:
        cells = mock_calendar() if args.mock else fetch_calendar(os.getenv("GH_PAT") or os.getenv("GITHUB_TOKEN"))
        moves = plan_cycle(cells, args.strategy)
        assets = {}
        for theme in PALETTES:
            content = render_svg(cells, moves, theme, args.strategy, "MOCK" if args.mock else "GITHUB").encode()
            if len(content) >= 350_000:
                raise ValueError(f"{theme} SVG 350 KB boyut sınırını aşıyor ({len(content)} bayt).")
            assets[f"cnc-toolpath-{theme}.svg"] = content
        args.out_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=args.out_dir) as staging:
            for name, content in assets.items():
                (Path(staging) / name).write_bytes(content)
            for name, content in assets.items():
                (Path(staging) / name).replace(args.out_dir / name)
                print(f"{args.out_dir / name} ({len(content)} bytes)")
    except (ValueError, TypeError, KeyError, OSError) as err:
        parser.exit(1, f"generator: {err}\n")


if __name__ == "__main__":
    main()
