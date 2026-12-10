#!/usr/bin/env python3
"""
Generate self-hosted, branded GitHub profile cards.

No third-party card services: the numbers come straight from the GitHub API and
the SVGs are committed to this repository. A scheduled GitHub Action re-runs this
script every day so the cards stay fresh.

Usage:
    GITHUB_TOKEN=<token> python scripts/generate_stats.py
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timezone
from xml.sax.saxutils import escape

LOGIN = os.environ.get("GH_LOGIN", "ADII1205")
TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
API = "https://api.github.com"
GRAPHQL = "https://api.github.com/graphql"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "assets")

# ---------------------------------------------------------------- palette ----
BG_1, BG_2 = "#121021", "#0d0b18"
BORDER = "#3a3260"
VIOLET = "#b39aff"
MINT = "#7fe5b5"
TEXT = "#f5f2ff"
MUTED = "#8f86ad"
FAINT = "#6c6488"
GRID = "#b39aff"

LANG_COLORS = {
    "JavaScript": "#f1e05a",
    "SQL": "#e38c00",
    "TypeScript": "#3178c6",
    "Python": "#6aa9e0",
    "HTML": "#e34f26",
    "CSS": "#a06bd6",
    "Go": "#00add8",
    "Shell": "#89e051",
    "PowerShell": "#5f9bd6",
    "Java": "#b07219",
    "C": "#7d8fa8",
    "C++": "#f34b7d",
    "Rust": "#dea584",
    "Ruby": "#cc342d",
    "PHP": "#a97bff",
    "C#": "#6ba85c",
    "Dart": "#00b4ab",
    "Kotlin": "#a97bff",
    "Swift": "#f05138",
    "Vue": "#41b883",
    "Svelte": "#ff3e00",
    "Jupyter Notebook": "#da5b0b",
    "Dockerfile": "#6aa9e0",
    "Makefile": "#6d5d4b",
    "SCSS": "#c6538c",
    "Astro": "#ff5a03",
}
FALLBACK_COLORS = ["#b39aff", "#7fe5b5", "#f1e05a", "#6aa9e0", "#ff9e64", "#a06bd6"]

# ------------------------------------------------------------------ utils ----


def api(path: str):
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "adii-profile-card-generator",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
    req = urllib.request.Request(f"{API}{path}", headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def graphql(query: str, variables: dict):
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "adii-profile-card-generator",
        "Content-Type": "application/json",
    }
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
    payload = json.dumps({"query": query, "variables": variables}).encode()
    req = urllib.request.Request(GRAPHQL, data=payload, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        body = json.load(r)
    if "errors" in body:
        raise RuntimeError(f"GraphQL error: {body['errors']}")
    return body["data"]


def fmt(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}".rstrip("0").rstrip(".") + "M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}".rstrip("0").rstrip(".") + "k"
    return str(n)


def fetch_all() -> dict:
    user = api(f"/users/{LOGIN}")

    repos = []
    page = 1
    while True:
        chunk = api(f"/users/{LOGIN}/repos?per_page=100&page={page}&type=owner&sort=pushed")
        repos.extend(chunk)
        if len(chunk) < 100:
            break
        page += 1

    owned = [r for r in repos if not r.get("fork")]
    stars = sum(r.get("stargazers_count", 0) for r in owned)
    forks = sum(r.get("forks_count", 0) for r in owned)

    languages: dict[str, int] = {}
    for repo in owned:
        if not repo.get("size"):
            continue
        try:
            data = api(f"/repos/{repo['full_name']}/languages")
        except urllib.error.HTTPError as exc:
            print(f"  skip languages for {repo['full_name']}: {exc}", file=sys.stderr)
            continue
        # The small Parcel Lab examples may not yet be indexed by Linguist.
        # Supplement its language API with actual source-file byte sizes
        # from the public default-branch tree, without double-counting.
        if repo["full_name"].lower() == f"{LOGIN}/Adi1205".lower():
            extensions = {
                ".rs": "Rust", ".cpp": "C++", ".java": "Java",
                ".kt": "Kotlin", ".ts": "TypeScript", ".sql": "SQL",
                ".sh": "Shell",
            }
            try:
                tree = api(f"/repos/{repo['full_name']}/git/trees/{repo['default_branch']}?recursive=1")
                if tree.get("truncated"):
                    raise RuntimeError("Parcel Lab tree was truncated")
                source_bytes: dict[str, int] = {}
                for entry in tree["tree"]:
                    if entry.get("type") != "blob" or not entry["path"].startswith("parcel-lab/"):
                        continue
                    language = extensions.get(os.path.splitext(entry["path"])[1])
                    if language:
                        source_bytes[language] = source_bytes.get(language, 0) + int(entry.get("size", 0))
                for name, size in source_bytes.items():
                    data[name] = max(int(data.get(name, 0)), size)
                print(f"  Parcel Lab source languages: {source_bytes}", file=sys.stderr)
            except (urllib.error.HTTPError, RuntimeError) as exc:
                print(f"  Parcel Lab source scan unavailable: {exc}", file=sys.stderr)
        for name, size in data.items():
            languages[name] = languages.get(name, 0) + int(size)

    query = """
    query($login: String!) {
      user(login: $login) {
        contributionsCollection {
          contributionCalendar {
            totalContributions
            weeks {
              contributionDays { date contributionCount }
            }
          }
        }
      }
    }
    """
    data = graphql(query, {"login": LOGIN})
    calendar = data["user"]["contributionsCollection"]["contributionCalendar"]

    days = []
    for week in calendar["weeks"]:
        for day in week["contributionDays"]:
            days.append((date.fromisoformat(day["date"]), day["contributionCount"]))
    days.sort()

    current, longest, run = 0, 0, 0
    for _, count in days:
        if count > 0:
            run += 1
            longest = max(longest, run)
        else:
            run = 0

    i = len(days) - 1
    if i >= 0 and days[i][0] == date.today() and days[i][1] == 0:
        i -= 1
    while i >= 0 and days[i][1] > 0:
        current += 1
        i -= 1

    # Count distinct contribution dates since 2022, independent of the
    # rolling 12-month calendar used for streak metrics.
    history_query = """
    query($login: String!, $from: DateTime!, $to: DateTime!) {
      user(login: $login) {
        contributionsCollection(from: $from, to: $to) {
          totalCommitContributions
          contributionCalendar {
            weeks { contributionDays { date contributionCount } }
          }
        }
      }
    }
    """
    now = datetime.now(timezone.utc)
    created = datetime.fromisoformat(user["created_at"].replace("Z", "+00:00"))
    start = max(datetime(2022, 1, 1, tzinfo=timezone.utc), created)
    active_dates = set()
    yearly_commits: dict[int, int] = {year: 0 for year in range(2022, now.year + 1)}
    for year in range(start.year, now.year + 1):
        from_dt = max(start, datetime(year, 1, 1, tzinfo=timezone.utc))
        to_dt = min(now, datetime(year, 12, 31, 23, 59, 59, tzinfo=timezone.utc))
        if from_dt > to_dt:
            continue
        history = graphql(history_query, {
            "login": LOGIN,
            "from": from_dt.isoformat(),
            "to": to_dt.isoformat(),
        })["user"]["contributionsCollection"]
        yearly_commits[year] = int(history["totalCommitContributions"])
        for week in history["contributionCalendar"]["weeks"]:
            for day in week["contributionDays"]:
                contribution_date = date.fromisoformat(day["date"])
                if (from_dt.date() <= contribution_date <= to_dt.date()
                        and day["contributionCount"] > 0):
                    active_dates.add(contribution_date)
    active_days = len(active_dates)
    print(f"  active days since 2022: {active_days}", file=sys.stderr)
    best_day = max((count for _, count in days), default=0)
    total_lang_bytes = sum(languages.values()) or 1
    top_langs = sorted(languages.items(), key=lambda kv: kv[1], reverse=True)
    print(f"  detected languages ({len(top_langs)}): {dict(top_langs)}", file=sys.stderr)

    return {
        "user": user,
        "repos": owned,
        "stars": stars,
        "forks": forks,
        "languages": top_langs,
        "language_count": len(languages),
        "total_lang_bytes": total_lang_bytes,
        "total_contributions": int(calendar["totalContributions"]),
        "current_streak": current,
        "longest_streak": longest,
        "active_days": active_days,
        "yearly_commits": yearly_commits,
        "best_day": best_day,
    }


# -------------------------------------------------------------------- svg ----


def shell(width: int, height: int, title: str, desc: str, body: str, extra_defs: str = "") -> str:
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-labelledby="cardTitle cardDesc">
  <title id="cardTitle">{escape(title)}</title>
  <desc id="cardDesc">{escape(desc)}</desc>
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="{BG_1}"/>
      <stop offset="1" stop-color="{BG_2}"/>
    </linearGradient>
    <linearGradient id="num" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0" stop-color="#ffffff"/>
      <stop offset="1" stop-color="{VIOLET}"/>
    </linearGradient>
    <linearGradient id="line" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0" stop-color="{VIOLET}" stop-opacity="0"/>
      <stop offset="0.5" stop-color="{VIOLET}" stop-opacity="0.65"/>
      <stop offset="1" stop-color="{MINT}" stop-opacity="0"/>
    </linearGradient>
    <linearGradient id="sweepGrad" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0" stop-color="{MINT}" stop-opacity="0"/>
      <stop offset="0.5" stop-color="{MINT}" stop-opacity="0.55"/>
      <stop offset="1" stop-color="{MINT}" stop-opacity="0"/>
    </linearGradient>
    <pattern id="grid" width="24" height="24" patternUnits="userSpaceOnUse">
      <path d="M24 0H0V24" fill="none" stroke="{GRID}" stroke-opacity="0.05"/>
    </pattern>
    <filter id="soft" x="-60%" y="-60%" width="220%" height="220%">
      <feGaussianBlur stdDeviation="26"/>
    </filter>
    {extra_defs}
    <style>
      text {{ font-family: 'Segoe UI', system-ui, -apple-system, sans-serif; }}
      .mono {{ font-family: ui-monospace, 'SFMono-Regular', Menlo, Consolas, 'Liberation Mono', monospace; }}
      .bar {{ transform-box: fill-box; transform-origin: left center; animation: grow 1.4s cubic-bezier(.2,.8,.2,1) both; }}
      .pulse {{ animation: pulse 2.6s ease-in-out infinite; }}
      .float {{ animation: float 9s ease-in-out infinite; }}
      .sweep {{ animation: sweep 6s linear infinite; }}
      @keyframes grow {{ from {{ transform: scaleX(0); }} to {{ transform: scaleX(1); }} }}
      @keyframes pulse {{ 0%,100% {{ opacity: 1; }} 50% {{ opacity: .25; }} }}
      @keyframes float {{ 0%,100% {{ transform: translate(0,0); }} 50% {{ transform: translate(0,-10px); }} }}
      @keyframes sweep {{ from {{ transform: translateX(-320px); }} to {{ transform: translateX({width + 320}px); }} }}
    </style>
  </defs>

  <rect width="{width}" height="{height}" rx="18" fill="url(#bg)"/>
  <rect width="{width}" height="{height}" rx="18" fill="url(#grid)"/>
  <rect x="1" y="1" width="{width - 2}" height="{height - 2}" rx="17" fill="none" stroke="{BORDER}" stroke-width="1.5"/>
{body}
</svg>
"""


def stats_card(data: dict) -> str:
    u = data["user"]
    metrics = [
        ("PUBLIC REPOS", str(u.get("public_repos", 0)), VIOLET),
        ("TOTAL STARS", fmt(data["stars"]), MINT),
        ("SOURCE LANGUAGES", str(data.get("language_count", 0)), VIOLET),
        ("ACTIVE DAYS · SINCE 2022", str(data["active_days"]), MINT),
    ]

    cells = []
    for idx, (label, value, color) in enumerate(metrics):
        col = idx % 2
        row = idx // 2
        x = 32 + col * 268
        y_value = 122 + row * 88
        y_label = 146 + row * 88
        cells.append(
            f'        <text x="{x}" y="{y_value}" fill="url(#num)" font-size="50" font-weight="800" '
            f'letter-spacing="-1" style="font-variant-numeric: tabular-nums">{value}</text>\n'
            f'        <text x="{x + 1}" y="{y_label}" fill="{color}" font-size="11.5" letter-spacing="1.5" '
            f'class="mono" opacity=".85">{label}</text>'
        )

    body = f"""  <ellipse cx="472" cy="18" rx="150" ry="90" fill="{VIOLET}" opacity=".14" filter="url(#soft)" class="float"/>
  <g>
    <circle cx="32" cy="35" r="4" fill="{MINT}" class="pulse"/>
    <text x="46" y="39" fill="{MUTED}" font-size="10.5" letter-spacing="2.2" class="mono">GITHUB SNAPSHOT</text>
    <text x="528" y="39" fill="{FAINT}" font-size="9.5" letter-spacing="1.2" text-anchor="end" class="mono">{date.today().isoformat()}</text>
    <rect x="28" y="54" width="504" height="1" fill="url(#line)"/>
    <rect x="292" y="84" width="1" height="160" fill="{BORDER}" opacity=".55"/>
    <rect x="28" y="172" width="504" height="1" fill="{BORDER}" opacity=".35"/>
{chr(10).join(cells)}
    <rect x="28" y="264" width="504" height="1" fill="{BORDER}" opacity=".35"/>
    <text x="30" y="284" fill="{FAINT}" font-size="9.5" letter-spacing="1.1" class="mono">github.com/{LOGIN}</text>
    <text x="530" y="284" fill="{FAINT}" font-size="9.5" letter-spacing="1.1" text-anchor="end" class="mono">AUTO-GENERATED</text>
    <rect x="28" y="292" width="504" height="2" rx="1" fill="url(#sweepGrad)" opacity=".5"/>
  </g>"""
    return shell(
        560,
        300,
        "GitHub snapshot",
        f"Repositories, stars, followers and contributions for {LOGIN}",
        body,
    )


def langs_card(data: dict) -> str:
    langs = data["languages"]
    total = data["total_lang_bytes"]
    height = 300 + max(0, len(langs) - 5) * 34
    rows = []
    for idx, (name, size) in enumerate(langs):
        pct = size / total * 100
        color = LANG_COLORS.get(name, FALLBACK_COLORS[idx % len(FALLBACK_COLORS)])
        label = name if len(name) <= 20 else name[:19] + "…"
        y = 96 + idx * 34
        bar_w = max(6.0, 504 * pct / 100)
        rows.append(
            f'    <circle cx="34" cy="{y - 4}" r="4" fill="{color}"/>\n'
            f'    <text x="48" y="{y}" fill="{TEXT}" font-size="14" font-weight="600">{escape(label)}</text>\n'
            f'    <text x="528" y="{y}" fill="{MUTED}" font-size="11.5" text-anchor="end" class="mono">{pct:.1f}%</text>\n'
            f'    <rect x="30" y="{y + 8}" width="504" height="5" rx="2.5" fill="#241f3d"/>\n'
            f'    <rect x="30" y="{y + 8}" width="{bar_w:.1f}" height="5" rx="2.5" fill="{color}" class="bar" style="animation-delay:{0.15 + idx * 0.12:.2f}s"/>'
        )

    mb = total / 1_000_000
    size_label = f"{mb:.1f} MB" if mb >= 1 else f"{total / 1000:.0f} KB"
    body = f"""  <ellipse cx="80" cy="{height}" rx="150" ry="90" fill="{MINT}" opacity=".10" filter="url(#soft)" class="float"/>
  <g>
    <circle cx="32" cy="35" r="4" fill="{VIOLET}" class="pulse"/>
    <text x="46" y="39" fill="{MUTED}" font-size="10.5" letter-spacing="2.2" class="mono">SOURCE LANGUAGES BY BYTES</text>
    <text x="528" y="39" fill="{FAINT}" font-size="9.5" letter-spacing="1.1" text-anchor="end" class="mono">{len(data['repos'])} REPOS · {size_label}</text>
    <rect x="28" y="54" width="504" height="1" fill="url(#line)"/>
{chr(10).join(rows)}
    <rect x="28" y="{height - 36}" width="504" height="1" fill="{BORDER}" opacity=".35"/>
    <text x="30" y="{height - 16}" fill="{FAINT}" font-size="9.5" letter-spacing="1.1" class="mono">API + PARCEL LAB SOURCE BYTES</text>
    <text x="530" y="{height - 16}" fill="{FAINT}" font-size="9.5" letter-spacing="1.1" text-anchor="end" class="mono">LIVE</text>
    <rect x="28" y="{height - 8}" width="504" height="2" rx="1" fill="url(#sweepGrad)" opacity=".5"/>
  </g>"""
    return shell(
        560,
        height,
        "Most used languages",
        f"Language breakdown by bytes for {LOGIN}",
        body,
    )


def streak_card(data: dict) -> str:
    metrics = [
        ("CURRENT STREAK", f"{data['current_streak']}", MINT),
        ("LONGEST STREAK", f"{data['longest_streak']}", VIOLET),
        ("CONTRIBUTIONS", fmt(data["total_contributions"]), TEXT),
        ("BUSIEST DAY", fmt(data["best_day"]), TEXT),
    ]
    cells = []
    for idx, (label, value, color) in enumerate(metrics):
        x = 30 + idx * 238
        cells.append(
            f'    <text x="{x}" y="122" fill="{color}" font-size="48" font-weight="800" '
            f'letter-spacing="-1" style="font-variant-numeric: tabular-nums">{value}</text>\n'
            f'    <text x="{x + 1}" y="148" fill="{MUTED}" font-size="14.5" letter-spacing="1.2" class="mono">{label}</text>'
        )

    body = f"""  <ellipse cx="120" cy="10" rx="180" ry="80" fill="{MINT}" opacity=".10" filter="url(#soft)" class="float"/>
  <g>
    <circle cx="30" cy="36" r="4" fill="{MINT}" class="pulse"/>
    <text x="44" y="40" fill="{MUTED}" font-size="11.5" letter-spacing="2" class="mono">CONTRIBUTION STREAK</text>
    <text x="968" y="40" fill="{FAINT}" font-size="10.5" letter-spacing="1.2" text-anchor="end" class="mono">LAST 12 MONTHS &#183; {date.today().isoformat()}</text>
    <rect x="30" y="56" width="940" height="1" fill="url(#line)"/>
    <rect x="258" y="82" width="1" height="78" fill="{BORDER}" opacity=".55"/>
    <rect x="496" y="82" width="1" height="78" fill="{BORDER}" opacity=".55"/>
    <rect x="734" y="82" width="1" height="78" fill="{BORDER}" opacity=".55"/>
{chr(10).join(cells)}
    <rect x="30" y="182" width="940" height="2" rx="1" fill="url(#sweepGrad)" opacity=".45"/>
  </g>"""
    return shell(
        1000,
        200,
        "Contribution streak",
        f"Current and longest contribution streaks for {LOGIN}",
        body,
    )


def yearly_commits_card(data: dict) -> str:
    totals = data["yearly_commits"]
    width, height = max(800, 112 * len(totals)), 100
    cell = width / len(totals)
    items = []
    for index, (year, count) in enumerate(sorted(totals.items())):
        x = (index + .5) * cell
        if index:
            items.append(f'<path d="M{index * cell:g} 20V65" stroke="{BORDER}" opacity=".65"/>')
        items.append(
            f'<text x="{x:g}" y="27" text-anchor="middle" font-size="13" fill="{VIOLET}">{year}</text>'
            f'<text x="{x:g}" y="59" text-anchor="middle" font-size="26" font-weight="700" fill="{MINT}" class="mono">{count:,}</text>'
        )
    items.append(
        f'<text x="{width / 2:g}" y="84" text-anchor="middle" font-size="10" '
        f'letter-spacing="1.2" fill="{MUTED}" class="mono">COMMITS PER YEAR</text>'
    )
    return shell(width, height, "Annual commit contributions",
                 "GitHub commit contributions visible to the stats API, by year; restricted private activity may be excluded.",
                 "\n".join(items))


def main() -> int:
    if not TOKEN:
        print("warning: GITHUB_TOKEN is empty; GraphQL calls will likely fail", file=sys.stderr)

    print(f"fetching data for {LOGIN} ...", file=sys.stderr)
    data = fetch_all()
    print(
        f"  repos={len(data['repos'])} stars={data['stars']} "
        f"contributions={data['total_contributions']} streak={data['current_streak']}",
        file=sys.stderr,
    )

    os.makedirs(OUT_DIR, exist_ok=True)
    cards = {
        "card-stats.svg": stats_card(data),
        "card-langs.svg": langs_card(data),
        "card-streak.svg": streak_card(data),
        "card-yearly-commits.svg": yearly_commits_card(data),
    }
    for name, svg in cards.items():
        path = os.path.join(OUT_DIR, name)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(svg)
        print(f"wrote {path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except urllib.error.HTTPError as exc:
        print(f"HTTP error {exc.code}: {exc.reason}", file=sys.stderr)
        raise SystemExit(1)
    except Exception as exc:  # noqa: BLE001
        print(f"failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
