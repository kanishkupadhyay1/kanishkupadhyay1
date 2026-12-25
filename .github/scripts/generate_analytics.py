#!/usr/bin/env python3
"""Generate a self-hosted, editorial GitHub Analytics SVG using only the Python stdlib."""

import datetime
import html
import json
import math
import os
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

GRAPHQL_URL = "https://api.github.com/graphql"

PALETTE = {
    "bg": "#0D1117",
    "bg_lift": "#0F141A",
    "track": "#161B22",
    "border": "#21262D",
    "hairline": "#1B2028",
    "primary": "#F0F6FC",
    "body": "#D0D7DE",
    "secondary": "#8B949E",
    "muted": "#6E7681",
    "cobalt": "#5DA9F6",
    "iris": "#9B8AFB",
    "emerald": "#46C69E",
    "amber": "#E6A95F",
    "slate": "#484F58",
}

LANG_COLORS = [
    PALETTE["cobalt"],
    PALETTE["iris"],
    PALETTE["emerald"],
    PALETTE["amber"],
    PALETTE["slate"],
]

QUERY_FIRST = """
query($login: String!, $cursor: String) {
  user(login: $login) {
    contributionsCollection {
      totalCommitContributions
      totalPullRequestContributions
      totalIssueContributions
      totalRepositoryContributions
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            date
            contributionCount
          }
        }
      }
    }
    repositories(
      first: 100
      after: $cursor
      ownerAffiliations: OWNER
      isFork: false
      privacy: PUBLIC
    ) {
      totalCount
      pageInfo {
        hasNextPage
        endCursor
      }
      nodes {
        stargazerCount
        forkCount
        languages(first: 8, orderBy: { field: SIZE, direction: DESC }) {
          edges {
            size
            node {
              name
            }
          }
        }
      }
    }
  }
}
"""

QUERY_REPOS_PAGE = """
query($login: String!, $cursor: String) {
  user(login: $login) {
    repositories(
      first: 100
      after: $cursor
      ownerAffiliations: OWNER
      isFork: false
      privacy: PUBLIC
    ) {
      pageInfo {
        hasNextPage
        endCursor
      }
      nodes {
        stargazerCount
        forkCount
        languages(first: 8, orderBy: { field: SIZE, direction: DESC }) {
          edges {
            size
            node {
              name
            }
          }
        }
      }
    }
  }
}
"""


def graphql_post(token: str, query: str, variables: dict) -> dict:
    payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    req = urllib.request.Request(
        GRAPHQL_URL,
        data=payload,
        headers={
            "Authorization": f"bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "github-analytics-dashboard-generator",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub GraphQL HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"GitHub GraphQL network error: {exc}") from exc

    data = json.loads(body)
    if data.get("errors"):
        raise RuntimeError(f"GitHub GraphQL errors: {json.dumps(data['errors'])}")
    return data


def fmt_date_short(iso_date: str) -> str:
    dt = datetime.date.fromisoformat(iso_date)
    return f"{dt.strftime('%b')} {dt.day}"


def fmt_num(n: int) -> str:
    return f"{n:,}"


def compute_metrics(token: str, login: str) -> dict:
    res = graphql_post(token, QUERY_FIRST, {"login": login, "cursor": None})
    user = (res.get("data") or {}).get("user")
    if not user:
        raise RuntimeError(f"GraphQL returned no user for login '{login}'")

    cc = user["contributionsCollection"]
    cal = cc["contributionCalendar"]
    total_contrib = int(cal["totalContributions"])
    total_commits = int(cc["totalCommitContributions"])
    total_prs_issues = int(cc["totalPullRequestContributions"]) + int(
        cc["totalIssueContributions"]
    )

    # Flatten & sort contribution days chronologically
    days = []
    for w in cal["weeks"]:
        for d in w["contributionDays"]:
            days.append((d["date"], int(d["contributionCount"])))
    days.sort(key=lambda x: x[0])

    total_days = len(days)
    active_days = sum(1 for _, c in days if c > 0)

    # Current streak (if today has 0, start checking from yesterday)
    cur_streak = 0
    cur_start = None
    cur_status = "No active streak"
    if days:
        end_idx = len(days) - 1
        today_active = days[end_idx][1] > 0
        if not today_active and end_idx > 0:
            end_idx -= 1
        if days[end_idx][1] > 0:
            idx = end_idx
            while idx >= 0 and days[idx][1] > 0:
                idx -= 1
            start_idx = idx + 1
            cur_streak = end_idx - start_idx + 1
            cur_start = fmt_date_short(days[start_idx][0])
            cur_status = (
                f"{cur_start} – present · active today"
                if today_active
                else f"{cur_start} – yesterday · awaiting today"
            )
        else:
            cur_streak = 0
            cur_status = "awaiting today"

    # Longest streak in past 12 months
    best_len = 0
    best_range = "No active days"
    run_len = 0
    run_start_date = None
    for date_str, count in days:
        if count > 0:
            if run_len == 0:
                run_start_date = date_str
            run_len += 1
            if run_len >= best_len:
                best_len = run_len
                best_range = f"{fmt_date_short(run_start_date)} – {fmt_date_short(date_str)}"
        else:
            run_len = 0
            run_start_date = None

    # Paginate owned non-fork public repositories
    repos_info = user["repositories"]
    repo_total = int(repos_info["totalCount"])
    nodes = list(repos_info["nodes"] or [])
    page_info = repos_info["pageInfo"]
    while page_info.get("hasNextPage"):
        next_res = graphql_post(
            token, QUERY_REPOS_PAGE, {"login": login, "cursor": page_info["endCursor"]}
        )
        next_repos = ((next_res.get("data") or {}).get("user") or {}).get(
            "repositories"
        ) or {}
        nodes.extend(next_repos.get("nodes") or [])
        page_info = next_repos.get("pageInfo") or {}

    total_stars = sum(int(n.get("stargazerCount") or 0) for n in nodes)

    lang_bytes: dict[str, int] = {}
    for n in nodes:
        edges = ((n.get("languages") or {}).get("edges")) or []
        for edge in edges:
            size = int(edge.get("size") or 0)
            name = (edge.get("node") or {}).get("name")
            if name and size > 0:
                lang_bytes[name] = lang_bytes.get(name, 0) + size

    total_bytes = sum(lang_bytes.values())
    sorted_langs = sorted(lang_bytes.items(), key=lambda x: x[1], reverse=True)
    top_langs = []
    if total_bytes > 0:
        head = sorted_langs[:4]
        other_bytes = sum(b for _, b in sorted_langs[4:])
        raw = [(name, b) for name, b in head]
        if other_bytes > 0:
            raw.append(("Other", other_bytes))
        pcts = [round((b / total_bytes) * 100.0, 1) for _, b in raw]
        # Force exact 100.0% sum on largest segment
        diff = round(100.0 - sum(pcts), 1)
        if pcts:
            pcts[0] = round(pcts[0] + diff, 1)
        for i, ((name, b), pct) in enumerate(zip(raw, pcts)):
            top_langs.append(
                {"name": name, "bytes": b, "pct": pct, "color": LANG_COLORS[i]}
            )

    # Last 30 days series
    last30 = days[-30:] if len(days) >= 30 else days
    counts30 = [c for _, c in last30]
    if counts30:
        peak_val = max(counts30)
        peak_idx = counts30.index(peak_val)
        avg_val = sum(counts30) / len(counts30)
        label_start = fmt_date_short(last30[0][0])
        label_mid = fmt_date_short(last30[len(last30) // 2][0])
        label_end = fmt_date_short(last30[-1][0])
    else:
        peak_val, peak_idx, avg_val = 0, 0, 0.0
        label_start = label_mid = label_end = ""

    updated_date = (
        days[-1][0] if days else datetime.date.today().isoformat()
    )

    return {
        "updated": updated_date,
        "total_contrib": total_contrib,
        "total_commits": total_commits,
        "total_prs_issues": total_prs_issues,
        "cur_streak": cur_streak,
        "cur_status": cur_status,
        "best_streak": best_len,
        "best_range": best_range,
        "total_stars": total_stars,
        "repo_total": repo_total,
        "active_days": active_days,
        "total_days": total_days,
        "top_langs": top_langs,
        "counts30": counts30,
        "peak_val": peak_val,
        "peak_idx": peak_idx,
        "avg_val": avg_val,
        "label_start": label_start,
        "label_mid": label_mid,
        "label_end": label_end,
    }


def monotone_hermite_path(xs: list[float], ys: list[float]) -> str:
    """Compute a Fritsch-Carlson monotone cubic Hermite spline SVG path (no overshoot)."""
    n = len(xs)
    if n == 0:
        return ""
    if n == 1:
        return f"M {xs[0]:.2f} {ys[0]:.2f}"

    dx = [xs[i + 1] - xs[i] for i in range(n - 1)]
    dy = [ys[i + 1] - ys[i] for i in range(n - 1)]
    delta = [dy[i] / dx[i] if dx[i] != 0 else 0.0 for i in range(n - 1)]

    m = [0.0] * n
    m[0] = delta[0]
    m[-1] = delta[-1]
    for i in range(1, n - 1):
        if delta[i - 1] * delta[i] <= 0.0:
            m[i] = 0.0
        else:
            m[i] = 0.5 * (delta[i - 1] + delta[i])

    for i in range(n - 1):
        if abs(delta[i]) < 1e-12:
            m[i] = 0.0
            m[i + 1] = 0.0
        else:
            a = m[i] / delta[i]
            b = m[i + 1] / delta[i]
            sq = a * a + b * b
            if sq > 9.0:
                tau = 3.0 / math.sqrt(sq)
                m[i] = tau * a * delta[i]
                m[i + 1] = tau * b * delta[i]

    cmds = [f"M {xs[0]:.2f} {ys[0]:.2f}"]
    for i in range(n - 1):
        h = dx[i] / 3.0
        cp1x = xs[i] + h
        cp1y = ys[i] + m[i] * h
        cp2x = xs[i + 1] - h
        cp2y = ys[i + 1] - m[i + 1] * h
        cmds.append(
            f"C {cp1x:.2f} {cp1y:.2f}, {cp2x:.2f} {cp2y:.2f}, {xs[i+1]:.2f} {ys[i+1]:.2f}"
        )
    return " ".join(cmds)


def build_svg(m: dict) -> str:
    # Languages bar (x=56..484, width=428, y=236, height=8, 2px #0D1117 gaps)
    bar_x = 56.0
    bar_w = 428.0
    bar_y = 236.0
    bar_h = 8.0
    gap = 2.0

    langs = m["top_langs"]
    seg_markup = []
    legend_markup = []
    if langs:
        total_gap = gap * (len(langs) - 1)
        usable = bar_w - total_gap
        raw_widths = [max(4.0, (l["pct"] / 100.0) * usable) for l in langs]
        scale = usable / sum(raw_widths) if sum(raw_widths) > 0 else 1.0
        widths = [w * scale for w in raw_widths]
        cur_x = bar_x
        for i, (lang, w) in enumerate(zip(langs, widths)):
            seg_markup.append(
                f'      <rect x="{cur_x:.2f}" y="{bar_y:.1f}" width="{w:.2f}" height="{bar_h:.1f}" fill="{lang["color"]}"/>'
            )
            cur_x += w + gap

            ly = 270 + i * 24
            lname = html.escape(lang["name"], quote=False)
            legend_markup.append(
                f'    <circle cx="60" cy="{ly - 4}" r="3" fill="{lang["color"]}"/>\n'
                f'    <text class="sans lang-name" x="72" y="{ly}">{lname}</text>\n'
                f'    <text class="mono lang-pct" x="484" y="{ly}" text-anchor="end">{lang["pct"]:.1f}%</text>'
            )
    else:
        legend_markup.append(
            '    <text class="sans lang-name" x="56" y="274" fill="#6E7681">No public language data</text>'
        )

    # 30-day activity monotone spline chart (x=592..1144, y=238..362)
    cx0, cx1 = 592.0, 1144.0
    cy_top, cy_bot = 238.0, 362.0
    chart_w = cx1 - cx0
    chart_h = cy_bot - cy_top

    counts = m["counts30"]
    peak = m["peak_val"]
    avg = m["avg_val"]
    # Choose clean Y max >= 1 to avoid div-by-zero
    y_max = max(peak, 2)
    if y_max % 2 != 0:
        y_max += 1
    y_mid = y_max // 2

    if len(counts) > 1:
        xs = [cx0 + (i / (len(counts) - 1)) * chart_w for i in range(len(counts))]
    else:
        xs = [cx0]
    ys = [cy_bot - (c / y_max) * chart_h for c in counts] if counts else [cy_bot]

    spline_d = monotone_hermite_path(xs, ys)
    area_d = (
        f"{spline_d} L {xs[-1]:.2f} {cy_bot:.2f} L {xs[0]:.2f} {cy_bot:.2f} Z"
        if len(xs) >= 2
        else ""
    )

    avg_y = cy_bot - (avg / y_max) * chart_h
    peak_x = xs[m["peak_idx"]] if xs else cx0
    peak_y = ys[m["peak_idx"]] if ys else cy_bot
    end_x = xs[-1] if xs else cx1
    end_y = ys[-1] if ys else cy_bot

    peak_is_end = (m["peak_idx"] == len(counts) - 1) if counts else True
    peak_marker = ""
    if peak > 0 and not peak_is_end:
        peak_marker = (
            f'    <circle cx="{peak_x:.2f}" cy="{peak_y:.2f}" r="7" fill="#E6A95F" fill-opacity="0.16"/>\n'
            f'    <circle cx="{peak_x:.2f}" cy="{peak_y:.2f}" r="3.2" fill="#E6A95F"/>'
        )

    travel_bead = ""
    if peak > 0 and len(xs) >= 2:
        travel_bead = f'''    <g>
      <circle r="5.5" fill="#5DA9F6" fill-opacity="0.22"/>
      <circle r="2.1" fill="#F0F6FC"/>
      <animateMotion dur="12s" repeatCount="indefinite" rotate="none">
        <mpath href="#splinePath"/>
      </animateMotion>
      <animate attributeName="opacity" values="0;0.95;0.95;0" keyTimes="0;0.08;0.92;1" dur="12s" repeatCount="indefinite"/>
    </g>'''

    updated_esc = html.escape(m["updated"], quote=False)
    cur_status_esc = html.escape(m["cur_status"], quote=False)
    best_range_esc = html.escape(m["best_range"], quote=False)
    lbl_start = html.escape(m["label_start"], quote=False)
    lbl_mid = html.escape(m["label_mid"], quote=False)
    lbl_end = html.escape(m["label_end"], quote=False)

    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 412" width="1200" height="412" role="img" aria-labelledby="ga-title ga-desc">
  <title id="ga-title">GitHub Analytics</title>
  <desc id="ga-desc">Editorial GitHub analytics dashboard summarizing 1-year contributions, streaks, stars, top languages, and 30-day activity curve.</desc>

  <defs>
    <linearGradient id="bgWash" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#0F141A"/>
      <stop offset="55%" stop-color="#0D1117"/>
      <stop offset="100%" stop-color="#0D1117"/>
    </linearGradient>

    <radialGradient id="glowCobalt" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#5DA9F6" stop-opacity="0.065"/>
      <stop offset="100%" stop-color="#0D1117" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="glowIrisAmber" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#9B8AFB" stop-opacity="0.050"/>
      <stop offset="55%" stop-color="#E6A95F" stop-opacity="0.025"/>
      <stop offset="100%" stop-color="#0D1117" stop-opacity="0"/>
    </radialGradient>

    <pattern id="gaDots" width="24" height="24" patternUnits="userSpaceOnUse">
      <circle cx="12" cy="12" r="0.65" fill="#E6EDF3" fill-opacity="0.035"/>
    </pattern>
    <radialGradient id="gaDotMaskGrad" gradientUnits="userSpaceOnUse" cx="1110" cy="40" r="240">
      <stop offset="0%" stop-color="#FFFFFF" stop-opacity="1"/>
      <stop offset="100%" stop-color="#FFFFFF" stop-opacity="0"/>
    </radialGradient>
    <mask id="gaDotMask">
      <rect x="820" y="0" width="380" height="220" fill="url(#gaDotMaskGrad)"/>
    </mask>

    <linearGradient id="splineStroke" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#5DA9F6"/>
      <stop offset="52%" stop-color="#46C69E"/>
      <stop offset="100%" stop-color="#9B8AFB"/>
    </linearGradient>
    <linearGradient id="areaFade" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#5DA9F6" stop-opacity="0.16"/>
      <stop offset="100%" stop-color="#0D1117" stop-opacity="0"/>
    </linearGradient>

    <linearGradient id="glintGrad" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#5DA9F6" stop-opacity="0"/>
      <stop offset="30%" stop-color="#5DA9F6" stop-opacity="0.34"/>
      <stop offset="55%" stop-color="#9B8AFB" stop-opacity="0.30"/>
      <stop offset="80%" stop-color="#E6A95F" stop-opacity="0.30"/>
      <stop offset="100%" stop-color="#E6A95F" stop-opacity="0"/>
    </linearGradient>

    <clipPath id="gaClip">
      <rect x="0.5" y="0.5" width="1199" height="411" rx="12" ry="12"/>
    </clipPath>
    <clipPath id="segBarClip">
      <rect x="{bar_x:.1f}" y="{bar_y:.1f}" width="{bar_w:.1f}" height="{bar_h:.1f}" rx="4" ry="4"/>
    </clipPath>
    <clipPath id="innerLineClip">
      <rect x="56" y="47" width="1088" height="132"/>
    </clipPath>
  </defs>

  <style>
    .sans {{
      font-family: -apple-system, BlinkMacSystemFont, 'Inter', 'Segoe UI', 'Helvetica Neue', Arial, sans-serif;
    }}
    .mono {{
      font-family: 'JetBrains Mono', 'SFMono-Regular', ui-monospace, 'Cascadia Mono', Consolas, monospace;
      font-variant-numeric: tabular-nums;
    }}
    .hdr-left {{
      font-size: 10.5px;
      font-weight: 500;
      letter-spacing: 0.16em;
      fill: #8B949E;
    }}
    .hdr-right {{
      font-size: 10px;
      font-weight: 400;
      letter-spacing: 0.14em;
      fill: #6E7681;
    }}
    .kpi-eyebrow {{
      font-size: 10px;
      font-weight: 500;
      letter-spacing: 0.14em;
      fill: #8B949E;
    }}
    .kpi-num {{
      font-size: 40px;
      font-weight: 600;
      letter-spacing: -0.02em;
      fill: #F0F6FC;
      font-variant-numeric: tabular-nums;
    }}
    .kpi-unit {{
      font-size: 20px;
      font-weight: 400;
      fill: #6E7681;
    }}
    .kpi-sub {{
      font-size: 12px;
      font-weight: 400;
      fill: #8B949E;
    }}
    .kpi-meta {{
      font-size: 10.5px;
      font-weight: 400;
      fill: #6E7681;
    }}
    .sec-hdr {{
      font-size: 10px;
      font-weight: 500;
      letter-spacing: 0.14em;
      fill: #8B949E;
    }}
    .sec-meta {{
      font-size: 10px;
      font-weight: 400;
      letter-spacing: 0.08em;
      fill: #6E7681;
    }}
    .lang-name {{
      font-size: 12.5px;
      font-weight: 500;
      fill: #D0D7DE;
    }}
    .lang-pct {{
      font-size: 12px;
      font-weight: 400;
      fill: #8B949E;
    }}
    .axis {{
      font-size: 9.5px;
      font-weight: 400;
      fill: #6E7681;
    }}
    .footnote {{
      font-size: 10px;
      font-weight: 400;
      fill: #6E7681;
    }}
    @media (prefers-reduced-motion: reduce) {{
      .pulse-dot {{ opacity: 0.9 !important; }}
    }}
  </style>

  <g clip-path="url(#gaClip)">
    <!-- Base Obsidian canvas -->
    <rect x="0.5" y="0.5" width="1199" height="411" rx="12" ry="12" fill="url(#bgWash)"/>

    <!-- Whisper-soft corner washes -->
    <ellipse cx="1060" cy="60" rx="280" ry="170" fill="url(#glowCobalt)"/>
    <ellipse cx="140" cy="360" rx="260" ry="150" fill="url(#glowIrisAmber)"/>

    <!-- Subtle upper-right dot matrix & concentric hairline arcs -->
    <rect x="820" y="0" width="380" height="220" fill="url(#gaDots)" mask="url(#gaDotMask)"/>
    <g fill="none" stroke="#8B949E" stroke-width="0.75" stroke-opacity="0.09">
      <circle cx="1165" cy="24" r="84"/>
      <circle cx="1165" cy="24" r="128"/>
    </g>

    <!-- Header Bar (y=0..48) -->
    <text class="mono hdr-left" x="56" y="30">GITHUB ANALYTICS</text>
    <circle class="pulse-dot" cx="892" cy="26.5" r="2.5" fill="#46C69E">
      <animate attributeName="opacity" values="0.6;1;0.6" dur="4s" repeatCount="indefinite"/>
    </circle>
    <text class="mono hdr-right" x="1144" y="30" text-anchor="end">UPDATED {updated_esc}  ·  PAST 12 MONTHS</text>
    <line x1="56" y1="48" x2="1144" y2="48" stroke="#21262D" stroke-width="1"/>
    <g clip-path="url(#innerLineClip)">
      <rect x="-200" y="47.5" width="180" height="1" fill="url(#glintGrad)">
        <animate attributeName="x" values="-200; 1180; 1180" keyTimes="0; 0.28; 1" dur="22s" begin="-6s" repeatCount="indefinite"/>
      </rect>
    </g>

    <!-- Tier 1: 4-Column KPI Strip (y=48..176) -->
    <!-- Vertical hairlines -->
    <line x1="328" y1="74" x2="328" y2="150" stroke="#1B2028" stroke-width="1"/>
    <line x1="600" y1="74" x2="600" y2="150" stroke="#1B2028" stroke-width="1"/>
    <line x1="872" y1="74" x2="872" y2="150" stroke="#1B2028" stroke-width="1"/>

    <!-- Col 1: Contributions -->
    <circle cx="60" cy="77.5" r="2.6" fill="#5DA9F6"/>
    <text class="mono kpi-eyebrow" x="70" y="81">CONTRIBUTIONS</text>
    <text class="sans kpi-num" x="56" y="124">{fmt_num(m["total_contrib"])}</text>
    <text class="sans kpi-sub" x="56" y="144">past 12 months</text>
    <text class="mono kpi-meta" x="56" y="162">{fmt_num(m["total_commits"])} commits  ·  {fmt_num(m["total_prs_issues"])} PRs &amp; issues</text>

    <!-- Col 2: Current Streak -->
    <circle cx="360" cy="77.5" r="2.6" fill="#46C69E"/>
    <text class="mono kpi-eyebrow" x="370" y="81">CURRENT STREAK</text>
    <text class="sans kpi-num" x="356" y="124">{m["cur_streak"]}<tspan class="kpi-unit" dx="3">d</tspan></text>
    <text class="sans kpi-sub" x="356" y="144">consecutive active days</text>
    <text class="mono kpi-meta" x="356" y="162">{cur_status_esc}</text>

    <!-- Col 3: Longest Streak -->
    <circle cx="632" cy="77.5" r="2.6" fill="#E6A95F"/>
    <text class="mono kpi-eyebrow" x="642" y="81">LONGEST STREAK</text>
    <text class="sans kpi-num" x="628" y="124">{m["best_streak"]}<tspan class="kpi-unit" dx="3">d</tspan></text>
    <text class="sans kpi-sub" x="628" y="144">best run in past year</text>
    <text class="mono kpi-meta" x="628" y="162">{best_range_esc}</text>

    <!-- Col 4: Stars & Reach -->
    <circle cx="904" cy="77.5" r="2.6" fill="#9B8AFB"/>
    <text class="mono kpi-eyebrow" x="914" y="81">STARS &amp; REACH</text>
    <text class="sans kpi-num" x="900" y="124">{fmt_num(m["total_stars"])}</text>
    <text class="sans kpi-sub" x="900" y="144">across {m["repo_total"]} public repos</text>
    <text class="mono kpi-meta" x="900" y="162">{m["active_days"]}/{m["total_days"]} active days</text>

    <!-- Hairline separating Tier 1 & Tier 2 -->
    <line x1="56" y1="176" x2="1144" y2="176" stroke="#21262D" stroke-width="1"/>
    <g clip-path="url(#innerLineClip)">
      <rect x="-200" y="175.5" width="180" height="1" fill="url(#glintGrad)">
        <animate attributeName="x" values="-200; 1180; 1180" keyTimes="0; 0.28; 1" dur="26s" begin="-14s" repeatCount="indefinite"/>
      </rect>
    </g>

    <!-- Tier 2 Vertical Divider -->
    <line x1="520" y1="204" x2="520" y2="386" stroke="#1B2028" stroke-width="1"/>

    <!-- Tier 2 Left: Top Languages (x=56..484) -->
    <text class="mono sec-hdr" x="56" y="212">TOP LANGUAGES</text>
    <text class="mono sec-meta" x="484" y="212" text-anchor="end">{m["repo_total"]} REPOS</text>

    <rect x="{bar_x:.1f}" y="{bar_y:.1f}" width="{bar_w:.1f}" height="{bar_h:.1f}" rx="4" ry="4" fill="#161B22"/>
    <g clip-path="url(#segBarClip)">
{chr(10).join(seg_markup)}
    </g>

{chr(10).join(legend_markup)}

    <text class="mono footnote" x="56" y="386">By code bytes across owned non-fork public repos</text>

    <!-- Tier 2 Right: 30-Day Activity Spline Chart (x=556..1144) -->
    <text class="mono sec-hdr" x="556" y="212">30-DAY ACTIVITY</text>
    <text class="mono sec-meta" x="1144" y="212" text-anchor="end">PEAK {peak}/DAY  ·  AVG {avg:.1f}/DAY</text>

    <!-- 3 horizontal grid hairlines + Y-axis labels -->
    <line x1="{cx0:.1f}" y1="{cy_top:.1f}" x2="{cx1:.1f}" y2="{cy_top:.1f}" stroke="#1B2028" stroke-width="1"/>
    <text class="mono axis" x="556" y="{cy_top + 3:.1f}">{y_max}</text>

    <line x1="{cx0:.1f}" y1="{(cy_top + cy_bot)/2:.1f}" x2="{cx1:.1f}" y2="{(cy_top + cy_bot)/2:.1f}" stroke="#1B2028" stroke-width="1"/>
    <text class="mono axis" x="556" y="{(cy_top + cy_bot)/2 + 3:.1f}">{y_mid}</text>

    <line x1="{cx0:.1f}" y1="{cy_bot:.1f}" x2="{cx1:.1f}" y2="{cy_bot:.1f}" stroke="#1B2028" stroke-width="1"/>
    <text class="mono axis" x="556" y="{cy_bot + 3:.1f}">0</text>

    <!-- Dashed average reference line -->
    <line x1="{cx0:.1f}" y1="{avg_y:.2f}" x2="{cx1:.1f}" y2="{avg_y:.2f}" stroke="#6E7681" stroke-width="1" stroke-dasharray="3 4" stroke-opacity="0.35"/>

    <!-- Area fill & monotone cubic Hermite spline -->
    {f'<path d="{area_d}" fill="url(#areaFade)"/>' if area_d else ''}
    <path id="splinePath" d="{spline_d}" fill="none" stroke="url(#splineStroke)" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>

    <!-- Peak marker (skipped if peak is today) -->
{peak_marker}

    <!-- Traveling luminous bead along spline -->
{travel_bead}

    <!-- Endpoint today dot -->
    <circle class="pulse-dot" cx="{end_x:.2f}" cy="{end_y:.2f}" r="3" fill="#46C69E">
      <animate attributeName="opacity" values="0.7;1;0.7" dur="4s" repeatCount="indefinite"/>
    </circle>

    <!-- X-axis date labels -->
    <text class="mono axis" x="{cx0:.1f}" y="386">{lbl_start}</text>
    <text class="mono axis" x="{(cx0 + cx1)/2:.1f}" y="386" text-anchor="middle">{lbl_mid}</text>
    <text class="mono axis" x="{cx1:.1f}" y="386" text-anchor="end">{lbl_end}</text>

    <!-- Top-edge razor-thin specular glint -->
    <rect x="-200" y="0.5" width="180" height="1" fill="url(#glintGrad)">
      <animate attributeName="x" values="-200; 1240; 1240" keyTimes="0; 0.25; 1" dur="18s" repeatCount="indefinite"/>
    </rect>
  </g>

  <!-- Crisp 1px outer border -->
  <rect x="0.5" y="0.5" width="1199" height="411" rx="12" ry="12" fill="none" stroke="#21262D" stroke-width="1"/>
</svg>
'''
    return svg


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        print("ERROR: GITHUB_TOKEN environment variable is required.", file=sys.stderr)
        return 1

    login = os.environ.get("GITHUB_USERNAME", "kanishkupadhyay1").strip() or "kanishkupadhyay1"
    output_path = os.environ.get("OUTPUT_PATH", "assets/analytics-dashboard.svg").strip()

    try:
        metrics = compute_metrics(token, login)
        svg = build_svg(metrics)
        # Validate XML before writing so we never corrupt an existing SVG
        ET.fromstring(svg)
    except Exception as exc:
        print(f"ERROR: Failed to generate analytics dashboard: {exc}", file=sys.stderr)
        return 1

    parent = os.path.dirname(output_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as fh:
        fh.write(svg)

    print(
        f"Generated {output_path} ({len(svg)} bytes) for {login}: "
        f"{metrics['total_contrib']} contribs, {metrics['cur_streak']}d streak, "
        f"{metrics['best_streak']}d best, {metrics['total_stars']} stars, "
        f"{len(metrics['top_langs'])} lang entries."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
