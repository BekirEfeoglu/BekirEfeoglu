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
CYCLE = 26
HOME = (68, 99)
LEVELS = ("NONE", "FIRST_QUARTILE", "SECOND_QUARTILE", "THIRD_QUARTILE", "FOURTH_QUARTILE")
STRATEGIES = ("adaptive_contour", "zigzag")
QUERY = """query Activity($login: String!) {
  user(login: $login) {
    contributionsCollection {
      contributionCalendar {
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
    """Align all accounts to the same 52 Sundays and mill one pocket per UTC date."""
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
                 "User-Agent": "cam-activity-svg"},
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


def fetch_calendar(token):
    calendars = []
    for login in PROFILE_LOGINS:
        user = query_user(token, QUERY, login=login)
        calendars.append(user["contributionsCollection"]["contributionCalendar"]["weeks"])
    return parse_weeks(*calendars)


def mock_calendar():
    today = datetime.now(timezone.utc).date()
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
    scale = (finish - start) / total
    for origin, dest, cell, weight in legs:
        end = start + weight * scale
        moves.append(Move(start, end, origin, dest, cell))
        start = end
    moves.append(Move(start, CYCLE, HOME, HOME))
    return moves


PALETTES = {
    "dark": dict(bg="#101419", panel="#1A2027", grid="#26303B", ink="#EFF4F6",
                 muted="#A5B4C1", faint="#82939F", accent="#72E5CD", pocket="#141920",
                 trace="#40505C", empty="#232D36", rim="#394753", spark="#FFE1A0",
                 stock=("#0E4429", "#006D32", "#26A641", "#39D353")),
    "light": dict(bg="#F6F8FA", panel="#FFFFFF", grid="#D0D7DE", ink="#192A39",
                  muted="#475B6D", faint="#566C7A", accent="#0969DA", pocket="#E6EBF1",
                  trace="#ADBBC7", empty="#EFF2F5", rim="#AFBCC8", spark="#B45216",
                  stock=("#9BE9A8", "#40C463", "#30A14E", "#216E39")),
}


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
        if not char.isdigit():
            parts.append(f'<text x="{left}" y="{y}" fill="{ink}">{char}</text>')
            continue
        changes = [(t, -17 * int(value[i])) for t, value in samples]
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
text{{font-family:'Cascadia Mono','JetBrains Mono',SFMono-Regular,Consolas,ui-monospace,monospace}}
.ink{{fill:{p['ink']}}}.muted{{fill:{p['muted']}}}.faint{{fill:{p['faint']}}}.accent{{fill:{p['accent']}}}
.led{{animation:led 2s ease-in-out infinite}}@keyframes led{{0%,100%{{opacity:1}}50%{{opacity:.42}}}}
.burst{{opacity:0;animation:chip {CYCLE}s linear infinite;transform-origin:0 0}}
@keyframes chip{{0%{{opacity:1;transform:scale(.25)}}.28%{{opacity:1;transform:scale(.8)}}
.85%{{opacity:0;transform:scale(1.5)}}100%{{opacity:0;transform:scale(1.5)}}}}
</style><defs>
<pattern id="blank" patternUnits="userSpaceOnUse" x="68" y="99" width="16" height="16">
<rect width="12" height="12" rx="1.2" fill="{p['empty']}"/></pattern>
<pattern id="toolmarks" patternUnits="userSpaceOnUse" x="68" y="99" width="16" height="16">
<rect width="16" height="16" fill="{p['pocket']}"/>
<path d="M-6 14Q-5 1 9 -2M-4 16Q-3 2 13 -1M-1 18Q0 4 16 0M3 19Q3 6 19 2M7 20Q7 9 20 5"
 fill="none" stroke="{p['trace']}" stroke-width=".7" opacity=".77"/></pattern>
<g id="stock"><rect width="12" height="12" rx="1.2"/>
<path d="M1 10.5V1H11" fill="none" stroke="#fff" opacity=".23" stroke-width=".8"/></g>
<g id="bolt"><circle r="5.8" fill="{p['bg']}" stroke="{p['rim']}"/>
<path d="M-2.7 0l1.35-2.34h2.7L2.7 0 1.35 2.34h-2.7z" fill="{p['grid']}" stroke="{p['faint']}" stroke-width=".65"/></g>
<g id="swarf" fill="none" stroke-linecap="round"><path d="M4 -3q6 -6 7 -3t4 -2M-3 3q-5 4 -7 1t-5 2M2 4q-1 6 3 6"
 stroke="{p['accent']}" stroke-width="1.25"/><path d="M-4 -4l-3 -5M5 1l7 1M0 5l-2 5"
 stroke="{p['spark']}" stroke-width="1.35"/></g>
<g id="flute"><path d="M.2 -.8C2 -3.2 1.4 -5.3 .5 -6.7C4.8 -6.4 6.9 -3.3 6.4 -.6L3.6 .5Z"
 fill="{p['ink']}" stroke="{p['bg']}" stroke-width=".65"/></g>
<g id="digits" font-size="14" font-weight="650" fill="{p['ink']}">""" + "".join(
        f'<text y="{12 + i * 17}">{i}</text>' for i in range(10)
    ) + "</g></defs>"


def controller(p, moves):
    x_axis, y_axis = dro_samples(moves)
    feed = [(m.start, int(m.feed)) for m in moves] + [(CYCLE, 0)]
    mode = animate("opacity", feed)
    rapid = animate("opacity", [(t, 1 - v) for t, v in feed])
    parts = [
        f'<path d="M0 57.5H960" stroke="{p["rim"]}"/>',
        f'<g transform="translate(17 13)" fill="none" stroke="{p["accent"]}" stroke-width="1.5">'
        '<path d="M0 7 12 0 24 7v15l-12 7L0 22zM5 10l7-4 7 4v9l-7 4-7-4zM12 6v8l7 5m-7-5-7 5"/></g>',
        text_at(54, 25, "@BekirEfeoglu // CAM_ACTIVITY.MPF", size=15, color="ink", weight=700),
        f'<circle class="led" cx="57" cy="42" r="3" fill="{p["accent"]}"/>',
        text_at(66, 45, "CYCLE RUN", size=9, color="accent", weight=700),
        text_at(132, 45, "AL-6061-T651", size=9.5),
        text_at(225, 45, "T01 Ø8.0mm 4FL CARBIDE", size=9.5),
        f'<path d="M425 12V46M548 16V42M664 16V42M774 12V46" stroke="{p["grid"]}"/>',
    ]
    for x, axis in [(445, "X"), (559, "Y"), (680, "Z")]:
        parts.append(text_at(x, 21, f"{axis} / mm", size=9, color="faint"))
    parts += ['<g font-size="14" font-weight="650">', digit_readout(445, 41, x_axis, p["ink"]),
              digit_readout(559, 41, y_axis, p["ink"]), '</g>']
    for state, depth, label, opacity, anim in (
        ("muted", "+5.00", "G00 RAPID", 1, rapid), ("accent", "-2.50", "G01 FEED", 0, mode)
    ):
        color = p[state]
        parts += [f'<g opacity="{opacity}">{anim}', text_at(680, 41, depth, size=14, color="ink", weight=650),
                  f'<rect x="801" y="17" width="139" height="27" rx="3" fill="{color}" fill-opacity=".09" '
                  f'stroke="{color}" stroke-opacity=".65"/>',
                  path("M813 25l5 5-5 5m6-10 5 5-5 5", f'fill="none" stroke="{color}" stroke-width="1.5"'),
                  text_at(835, 35, label, size=12, color=state, weight=700), '</g>']
    return "".join(parts)


def plate(p, cells, strategy, source):
    days = sorted(d.date for d in cells.values())
    span = f"{days[0]:%Y.%m.%d} — {days[-1]:%Y.%m.%d}" if days else "EMPTY"
    parts = [
        f'<rect x="16.5" y="65.5" width="927" height="160" rx="5" fill="{p["panel"]}" stroke="{p["rim"]}"/>',
        text_at(46, 81, "G54", color="accent", weight=700),
        text_at(80, 81, "XY  /  " + strategy.replace("_", " ").upper(), size=9, weight=650),
        text_at(912, 81, f"{source}   /   {span}", size=9, extra='text-anchor="end"'),
        f'<rect x="68" y="99" width="828" height="108" fill="url(#blank)"/>',
    ]
    ticks = []
    for i in range(104):
        x = HOME[0] + i * 8
        ticks.append(f"M{x} 94v-{5 if i % 8 == 0 else 2}")
    for i in range(14):
        y = HOME[1] + i * 8
        ticks.append(f"M63 {y}h-{5 if i % 2 == 0 else 2}")
    parts += [path("".join(ticks), f'stroke="{p["faint"]}" stroke-width=".8"'),
              path("M68 89v5h-5M64 99h8m-4-4v8", f'fill="none" stroke="{p["accent"]}"')]
    for i in (0, 2, 4, 6):
        parts.append(text_at(54, 102 + i * 16, str(-i * 8), size=8, extra='text-anchor="end"'))
    for i in range(0, 52, 4):
        parts.append(text_at(68 + 16 * i, 219, str(i * 8), size=8, color="faint"))
    for x in (29, 931):
        for y in (78, 213):
            parts.append(f'<use href="#bolt" x="{x}" y="{y}"/>')
    return "".join(parts)


def machining(p, cells, moves):
    hits = [m for m in moves if m.feed]
    pockets, stock, chips = [], [], []
    for m in hits:
        day = cells[m.cell]
        cx, cy = center(m.cell)
        x, y = cx - 6, cy - 6
        pockets.append(f"M{x} {y}h12v12h-12z")
        vanish = animate("opacity", [(0, 1), (m.start, 0), (CYCLE, 0)])
        stock.append(f'<use href="#stock" x="{x}" y="{y}" fill="{p["stock"][day.level - 1]}">{vanish}</use>')
        dx, dy = m.origin
        chips.append(f'<g transform="translate({dx} {dy}) rotate({(cx + cy) % 90})">'
                     f'<use class="burst" href="#swarf" style="animation-delay:{m.start:.6f}s"/></g>')
    parts = [path("".join(pockets), 'fill="url(#toolmarks)"') if pockets else "", *stock]
    for feed, alpha, dash in ((False, ".34", ' stroke-dasharray="2 5"'), (True, ".58", "")):
        trace = "".join(f"M{m.origin[0]} {m.origin[1]}L{m.dest[0]} {m.dest[1]}"
                        for m in moves if m.feed == feed and m.origin != m.dest)
        if trace:
            parts.append(path(trace, f'fill="none" stroke="{p["accent"]}" opacity="{alpha}" stroke-width=".85"{dash}'))
    locations = [(m.start, f"{m.origin[0]} {m.origin[1]}") for m in moves]
    locations.append((CYCLE, f"{HOME[0]} {HOME[1]}"))
    parts += chips + [f'<g id="cutter" transform="translate({HOME[0]} {HOME[1]})">',
                      animate("transform", locations, linear=True, transform=True),
                      f'<circle r="9.3" fill="{p["bg"]}" fill-opacity=".52" stroke="{p["accent"]}" stroke-width="1"/>',
                      path("M-13 0h2m22 0h2M0-13v2m0 22v2", f'stroke="{p["accent"]}"'),
                      '<g><animateTransform attributeName="transform" type="rotate" '
                      'from="0" to="360" dur=".43s" repeatCount="indefinite"/>',
                      *(f'<use href="#flute" transform="rotate({i})"/>' for i in range(0, 360, 90)),
                      f'</g><circle r="1.65" fill="{p["accent"]}"/></g>']
    return "".join(parts)


def footer(p, cells, moves):
    total = sum(d.count for d in cells.values())
    removed, progress, load = 0, [(0, 0)], []
    for m in moves:
        if m.feed:
            day = cells[m.cell]
            removed += day.count
            progress.append((m.start, round(100 * removed / total)))
            load.append((m.start, 18 + day.level * 16))
        else:
            load.append((m.start, 8 if m.origin != m.dest else 0))
    progress.append((CYCLE, progress[-1][1]))
    load.append((CYCLE, 0))
    parts = []
    for x, width, label, channel, ident in ((23, 236, "MATERIAL REMOVED", progress, "removed"),
                                             (312, 163, "SPINDLE LOAD (%)", load, "load")):
        parts += [text_at(x, 245, label, size=9.5, weight=650),
                  f'<rect x="{x}" y="255" width="{width}" height="8" rx="1" fill="{p["grid"]}"/>',
                  f'<rect id="{ident}" x="{x}" y="255" width="0" height="8" rx="1" fill="{p["accent"]}">',
                  animate("width", [(t, round(v * width / 100, 2)) for t, v in channel]), '</rect>']
        cuts = "".join(f"M{v} 255v8" for v in range(x + 7, x + width, 7))
        parts.append(path(cuts, f'stroke="{p["bg"]}" stroke-width="2"'))
    parts += [f'<g font-size="14" font-weight="650">', digit_readout(263, 264, [(t, f"{v:03}") for t, v in progress], p["ink"]),
              text_at(290, 264, "%", size=10), digit_readout(482, 264, [(t, f"{v:02}") for t, v in load], p["ink"]),
              text_at(502, 264, "%", size=10), '</g>',
              path("M534 237v31M711 237v31", f'stroke="{p["grid"]}"'),
              text_at(551, 245, "CONTRIBUTIONS", size=9.5, weight=650),
              text_at(551, 265, f"{total:,}", size=16, color="ink", weight=700),
              text_at(729, 245, "SPINDLE / FEED", size=9.5, weight=650),
              text_at(729, 264, "S18000 RPM | F2400 mm/min", size=12, color="ink", weight=650)]
    return "".join(parts)


def render_svg(cells, moves, theme, strategy, source):
    p = PALETTES[theme]
    return "\n".join([
        '<svg xmlns="http://www.w3.org/2000/svg" width="960" height="285" viewBox="0 0 960 285" '
        'role="img" aria-labelledby="title desc">',
        '<title id="title">Bekir Efeoğlu · CNC contribution calendar</title>',
        f'<desc id="desc">52 weeks of GitHub activity. {sum(d.count for d in cells.values())} contributions. '
        f'Four-flute end mill, {strategy.replace("_", " ")}. A 26-second machining cycle. {source}.</desc>',
        definitions(p), f'<rect width="960" height="285" rx="7" fill="{p["bg"]}"/>',
        controller(p, moves), plate(p, cells, strategy, source),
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
