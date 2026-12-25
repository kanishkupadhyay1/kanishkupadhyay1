#!/usr/bin/env python3
"""Generate two spacious, header-matched editorial GitHub Analytics SVGs using only Python stdlib."""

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

LANG_COLORS = [
    "#5DA9F6",  # Cobalt
    "#9B8AFB",  # Soft Iris
    "#46C69E",  # Emerald Sage
    "#E6A95F",  # Warm Amber
    "#484F58",  # Slate (Other)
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
            "User-Agent": "github-analytics-cards-generator",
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


def arc_path(cx: float, cy: float, r: float, a1_deg: float, a2_deg: float) -> str:
    r1, r2 = math.radians(a1_deg), math.radians(a2_deg)
    x1, y1 = cx + r * math.cos(r1), cy + r * math.sin(r1)
    x2, y2 = cx + r * math.cos(r2), cy + r * math.sin(r2)
    return f"M {x1:.2f} {y1:.2f} A {r} {r} 0 0 1 {x2:.2f} {y2:.2f}"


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

    days = []
    for w in cal["weeks"]:
        for d in w["contributionDays"]:
            days.append((d["date"], int(d["contributionCount"])))
    days.sort(key=lambda x: x[0])

    total_days = len(days)
    active_days = sum(1 for _, c in days if c > 0)

    # Current streak (handle mid-day zero gracefully by checking yesterday)
    cur_streak = 0
    cur_span = "no active streak"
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
            cur_span = (
                f"{fmt_date_short(days[start_idx][0])} – present"
                if today_active
                else f"{fmt_date_short(days[start_idx][0])} – yesterday"
            )

    # Longest streak in past 12 months
    best_len = 0
    best_range = "no active days"
    run_len = 0
    run_start = None
    for date_str, count in days:
        if count > 0:
            if run_len == 0:
                run_start = date_str
            run_len += 1
            if run_len >= best_len:
                best_len = run_len
                best_range = f"{fmt_date_short(run_start)} – {fmt_date_short(date_str)}"
        else:
            run_len = 0
            run_start = None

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
        diff = round(100.0 - sum(pcts), 1)
        if pcts:
            pcts[0] = round(pcts[0] + diff, 1)
        for i, ((name, b), pct) in enumerate(zip(raw, pcts)):
            top_langs.append(
                {"name": name, "bytes": b, "pct": pct, "color": LANG_COLORS[i]}
            )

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

    updated_date = days[-1][0] if days else datetime.date.today().isoformat()

    return {
        "updated": updated_date,
        "total_contrib": total_contrib,
        "total_commits": total_commits,
        "total_prs_issues": total_prs_issues,
        "cur_streak": cur_streak,
        "cur_span": cur_span,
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
    """Fritsch-Carlson monotone cubic Hermite spline (never overshoots below 0)."""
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
        m[i] = 0.0 if delta[i - 1] * delta[i] <= 0.0 else 0.5 * (delta[i - 1] + delta[i])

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
        cmds.append(
            f"C {xs[i]+h:.2f} {ys[i]+m[i]*h:.2f}, {xs[i+1]-h:.2f} {ys[i+1]-m[i+1]*h:.2f}, {xs[i+1]:.2f} {ys[i+1]:.2f}"
        )
    return " ".join(cmds)


def build_overview_svg(m: dict) -> str:
    arc_in = arc_path(1162, 18, 88, 90, 225)
    arc_out = arc_path(1162, 18, 138, 100, 220)
    updated_esc = html.escape(m["updated"], quote=False)
    cur_span_esc = html.escape(m["cur_span"], quote=False)
    best_range_esc = html.escape(m["best_range"], quote=False)

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 208" width="1200" height="208" role="img" aria-labelledby="ov-title ov-desc">
  <title id="ov-title">GitHub Analytics — Overview</title>
  <desc id="ov-desc">1-year GitHub contributions, current streak, longest streak, and stars across public repositories.</desc>

  <defs>
    <linearGradient id="ovBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#10151D"/>
      <stop offset="55%" stop-color="#0D1117"/>
      <stop offset="100%" stop-color="#0D1117"/>
    </linearGradient>
    <radialGradient id="ovCobalt" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#3B82F6" stop-opacity="0.15"/>
      <stop offset="100%" stop-color="#0D1117" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="ovIris" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#8B5CF6" stop-opacity="0.13"/>
      <stop offset="100%" stop-color="#0D1117" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="ovAmber" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#F59E0B" stop-opacity="0.12"/>
      <stop offset="100%" stop-color="#0D1117" stop-opacity="0"/>
    </radialGradient>
    <pattern id="ovDots" width="26" height="26" patternUnits="userSpaceOnUse">
      <circle cx="13" cy="13" r="0.7" fill="#E6EDF3" fill-opacity="0.045"/>
    </pattern>
    <radialGradient id="ovDotMaskGrad" gradientUnits="userSpaceOnUse" cx="1100" cy="40" r="260">
      <stop offset="0%" stop-color="#FFFFFF" stop-opacity="1"/>
      <stop offset="100%" stop-color="#FFFFFF" stop-opacity="0"/>
    </radialGradient>
    <mask id="ovDotMask">
      <rect x="820" y="0" width="380" height="208" fill="url(#ovDotMaskGrad)"/>
    </mask>
    <filter id="ovBlur" x="-40%" y="-40%" width="180%" height="180%">
      <feGaussianBlur stdDeviation="48"/>
    </filter>
    <clipPath id="ovClip">
      <rect x="0.5" y="0.5" width="1199" height="207" rx="12" ry="12"/>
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
    .hdr-l {{ font-size: 11.5px; font-weight: 500; letter-spacing: 0.16em; fill: #8B949E; }}
    .hdr-r {{ font-size: 10.5px; font-weight: 400; letter-spacing: 0.12em; fill: #6E7681; }}
    .kpi-lbl {{ font-size: 11.5px; font-weight: 500; letter-spacing: 0.13em; fill: #8B949E; }}
    .kpi-num {{ font-size: 46px; font-weight: 600; letter-spacing: -0.025em; fill: #F0F6FC; font-variant-numeric: tabular-nums; }}
    .kpi-unit {{ font-size: 22px; font-weight: 400; fill: #6E7681; }}
    .kpi-sub {{ font-size: 13px; font-weight: 400; fill: #8B949E; }}
    @media (prefers-reduced-motion: reduce) {{
      .pulse-dot {{ opacity: 0.9 !important; }}
    }}
  </style>

  <g clip-path="url(#ovClip)">
    <rect x="0.5" y="0.5" width="1199" height="207" rx="12" ry="12" fill="url(#ovBg)"/>

    <!-- Right-side soft ambient washes -->
    <g filter="url(#ovBlur)">
      <ellipse cx="1010" cy="40" rx="250" ry="120" fill="url(#ovCobalt)">
        <animate attributeName="opacity" values="0.80;1;0.80" dur="14s" repeatCount="indefinite"/>
      </ellipse>
      <ellipse cx="1110" cy="140" rx="220" ry="110" fill="url(#ovIris)">
        <animate attributeName="opacity" values="0.75;1;0.75" dur="17s" repeatCount="indefinite"/>
      </ellipse>
      <ellipse cx="760" cy="175" rx="210" ry="95" fill="url(#ovAmber)">
        <animate attributeName="opacity" values="0.70;1;0.70" dur="16s" repeatCount="indefinite"/>
      </ellipse>
    </g>

    <!-- Masked dot matrix & delicate orbital arcs (explicit 1162 18 pivot) -->
    <rect x="820" y="0" width="380" height="208" fill="url(#ovDots)" mask="url(#ovDotMask)"/>
    <g fill="none" stroke-linecap="round">
      <circle cx="1162" cy="18" r="88" stroke="#8B949E" stroke-width="0.9" stroke-opacity="0.10"/>
      <circle cx="1162" cy="18" r="138" stroke="#8B949E" stroke-width="0.9" stroke-opacity="0.08"/>
      <path d="{arc_in}" stroke="#5DA9F6" stroke-width="1" stroke-opacity="0.30">
        <animateTransform attributeName="transform" type="rotate" from="0 1162 18" to="360 1162 18" dur="64s" repeatCount="indefinite"/>
      </path>
      <path d="{arc_out}" stroke="#E6A95F" stroke-width="1" stroke-opacity="0.26">
        <animateTransform attributeName="transform" type="rotate" from="360 1162 18" to="0 1162 18" dur="82s" repeatCount="indefinite"/>
      </path>
    </g>

    <!-- Header bar (static 1px #21262D hairline) -->
    <text class="mono hdr-l" x="56" y="33">GITHUB ANALYTICS</text>
    <circle class="pulse-dot" cx="628" cy="29" r="2.8" fill="#46C69E">
      <animate attributeName="opacity" values="0.55;1;0.55" dur="4s" repeatCount="indefinite"/>
    </circle>
    <text class="mono hdr-r" x="1144" y="33" text-anchor="end">{fmt_num(m["total_commits"])} COMMITS  ·  {fmt_num(m["total_prs_issues"])} PRS &amp; ISSUES  ·  {m["active_days"]}/{m["total_days"]} ACTIVE DAYS  ·  {updated_esc}</text>
    <line x1="56" y1="52" x2="1144" y2="52" stroke="#21262D" stroke-width="1"/>

    <!-- Vertical static dividers -->
    <line x1="328" y1="82" x2="328" y2="178" stroke="#1B2028" stroke-width="1"/>
    <line x1="600" y1="82" x2="600" y2="178" stroke="#1B2028" stroke-width="1"/>
    <line x1="872" y1="82" x2="872" y2="178" stroke="#1B2028" stroke-width="1"/>

    <!-- Col 1: Contributions -->
    <circle cx="60" cy="94" r="3" fill="#5DA9F6"/>
    <text class="mono kpi-lbl" x="72" y="98">CONTRIBUTIONS</text>
    <text class="sans kpi-num" x="56" y="150">{fmt_num(m["total_contrib"])}</text>
    <text class="sans kpi-sub" x="56" y="179">past 12 months</text>

    <!-- Col 2: Current Streak -->
    <circle cx="360" cy="94" r="3" fill="#46C69E"/>
    <text class="mono kpi-lbl" x="372" y="98">CURRENT STREAK</text>
    <text class="sans kpi-num" x="356" y="150">{m["cur_streak"]}<tspan class="kpi-unit" dx="4">d</tspan></text>
    <text class="sans kpi-sub" x="356" y="179">{cur_span_esc}</text>

    <!-- Col 3: Longest Streak -->
    <circle cx="632" cy="94" r="3" fill="#E6A95F"/>
    <text class="mono kpi-lbl" x="644" y="98">LONGEST STREAK</text>
    <text class="sans kpi-num" x="628" y="150">{m["best_streak"]}<tspan class="kpi-unit" dx="4">d</tspan></text>
    <text class="sans kpi-sub" x="628" y="179">{best_range_esc}</text>

    <!-- Col 4: Stars & Reach -->
    <circle cx="904" cy="94" r="3" fill="#9B8AFB"/>
    <text class="mono kpi-lbl" x="916" y="98">STARS &amp; REACH</text>
    <text class="sans kpi-num" x="900" y="150">{fmt_num(m["total_stars"])}</text>
    <text class="sans kpi-sub" x="900" y="179">across {m["repo_total"]} public repos</text>
  </g>

  <rect x="0.5" y="0.5" width="1199" height="207" rx="12" ry="12" fill="none" stroke="#21262D" stroke-width="1"/>
</svg>
'''


def build_activity_svg(m: dict) -> str:
    # Languages bar (x=56..456, width=400, y=114, height=9, 3px #0D1117 gaps)
    bar_x, bar_y, bar_w, bar_h, gap = 56.0, 114.0, 400.0, 9.0, 3.0
    langs = m["top_langs"]
    seg_markup = []
    legend_markup = []
    if langs:
        total_gap = gap * (len(langs) - 1)
        usable = bar_w - total_gap
        raw_widths = [max(4.0, (l["pct"] / 100.0) * usable) for l in langs]
        scale = usable / sum(raw_widths) if sum(raw_widths) > 0 else 1.0
        cur_x = bar_x
        for i, (lang, w) in enumerate(zip(langs, [rw * scale for rw in raw_widths])):
            seg_markup.append(
                f'      <rect x="{cur_x:.2f}" y="{bar_y:.1f}" width="{w:.2f}" height="{bar_h:.1f}" fill="{lang["color"]}"/>'
            )
            cur_x += w + gap
            ly = 152 + i * 29
            lname = html.escape(lang["name"], quote=False)
            legend_markup.append(
                f'    <circle cx="60" cy="{ly - 4.5}" r="3.5" fill="{lang["color"]}"/>\n'
                f'    <text class="sans lang-name" x="74" y="{ly}">{lname}</text>\n'
                f'    <text class="mono lang-pct" x="456" y="{ly}" text-anchor="end">{lang["pct"]:.1f}%</text>'
            )
    else:
        legend_markup.append(
            '    <text class="sans lang-name" x="56" y="156" fill="#6E7681">No public language data</text>'
        )

    # 30-day spline chart (x=576..1144, y=124..252, height=128)
    cx0, cx1, cy_top, cy_bot = 576.0, 1144.0, 124.0, 252.0
    chart_w, chart_h = cx1 - cx0, cy_bot - cy_top
    counts = m["counts30"]
    peak, avg = m["peak_val"], m["avg_val"]
    y_max = max(peak, 2)
    if y_max % 2 != 0:
        y_max += 1
    y_mid = y_max // 2

    xs = (
        [cx0 + (i / (len(counts) - 1)) * chart_w for i in range(len(counts))]
        if len(counts) > 1
        else [cx0]
    )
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
            f'    <circle cx="{peak_x:.2f}" cy="{peak_y:.2f}" r="8" fill="#E6A95F" fill-opacity="0.18"/>\n'
            f'    <circle cx="{peak_x:.2f}" cy="{peak_y:.2f}" r="3.5" fill="#E6A95F"/>'
        )

    travel_bead = ""
    if peak > 0 and len(xs) >= 2:
        travel_bead = '''    <g>
      <circle r="6" fill="#5DA9F6" fill-opacity="0.24"/>
      <circle r="2.4" fill="#F0F6FC"/>
      <animateMotion dur="11s" repeatCount="indefinite" rotate="none">
        <mpath href="#activitySpline"/>
      </animateMotion>
      <animate attributeName="opacity" values="0;0.95;0.95;0" keyTimes="0;0.08;0.92;1" dur="11s" repeatCount="indefinite"/>
    </g>'''

    arc_in = arc_path(1162, 18, 84, 92, 225)
    arc_out = arc_path(1162, 18, 128, 98, 220)
    lbl_start = html.escape(m["label_start"], quote=False)
    lbl_mid = html.escape(m["label_mid"], quote=False)
    lbl_end = html.escape(m["label_end"], quote=False)

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 310" width="1200" height="310" role="img" aria-labelledby="ac-title ac-desc">
  <title id="ac-title">GitHub Analytics — Languages &amp; Momentum</title>
  <desc id="ac-desc">Top programming languages by code bytes and 30-day contribution activity curve.</desc>

  <defs>
    <linearGradient id="acBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#10151D"/>
      <stop offset="55%" stop-color="#0D1117"/>
      <stop offset="100%" stop-color="#0D1117"/>
    </linearGradient>
    <radialGradient id="acEmerald" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#10B981" stop-opacity="0.12"/>
      <stop offset="100%" stop-color="#0D1117" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="acCobalt" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="#3B82F6" stop-opacity="0.13"/>
      <stop offset="100%" stop-color="#0D1117" stop-opacity="0"/>
    </radialGradient>
    <pattern id="acDots" width="26" height="26" patternUnits="userSpaceOnUse">
      <circle cx="13" cy="13" r="0.7" fill="#E6EDF3" fill-opacity="0.045"/>
    </pattern>
    <radialGradient id="acDotMaskGrad" gradientUnits="userSpaceOnUse" cx="1090" cy="40" r="280">
      <stop offset="0%" stop-color="#FFFFFF" stop-opacity="1"/>
      <stop offset="100%" stop-color="#FFFFFF" stop-opacity="0"/>
    </radialGradient>
    <mask id="acDotMask">
      <rect x="780" y="0" width="420" height="260" fill="url(#acDotMaskGrad)"/>
    </mask>
    <linearGradient id="acSplineStroke" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#5DA9F6"/>
      <stop offset="50%" stop-color="#46C69E"/>
      <stop offset="100%" stop-color="#9B8AFB"/>
    </linearGradient>
    <linearGradient id="acAreaFade" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#5DA9F6" stop-opacity="0.16"/>
      <stop offset="100%" stop-color="#0D1117" stop-opacity="0"/>
    </linearGradient>
    <filter id="acBlur" x="-40%" y="-40%" width="180%" height="180%">
      <feGaussianBlur stdDeviation="52"/>
    </filter>
    <clipPath id="acClip">
      <rect x="0.5" y="0.5" width="1199" height="309" rx="12" ry="12"/>
    </clipPath>
    <clipPath id="acBarClip">
      <rect x="{bar_x:.1f}" y="{bar_y:.1f}" width="{bar_w:.1f}" height="{bar_h:.1f}" rx="4.5" ry="4.5"/>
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
    .hdr-l {{ font-size: 11.5px; font-weight: 500; letter-spacing: 0.16em; fill: #8B949E; }}
    .hdr-r {{ font-size: 10.5px; font-weight: 400; letter-spacing: 0.12em; fill: #6E7681; }}
    .sec-l {{ font-size: 11px; font-weight: 500; letter-spacing: 0.14em; fill: #8B949E; }}
    .sec-r {{ font-size: 10px; font-weight: 400; letter-spacing: 0.08em; fill: #6E7681; }}
    .sec-r-act {{ font-size: 10.5px; font-weight: 400; letter-spacing: 0.08em; fill: #8B949E; }}
    .lang-name {{ font-size: 14px; font-weight: 500; fill: #D0D7DE; }}
    .lang-pct {{ font-size: 13px; font-weight: 400; fill: #8B949E; }}
    .axis {{ font-size: 11px; font-weight: 400; fill: #6E7681; }}
    @media (prefers-reduced-motion: reduce) {{
      .pulse-dot {{ opacity: 0.9 !important; }}
    }}
  </style>

  <g clip-path="url(#acClip)">
    <rect x="0.5" y="0.5" width="1199" height="309" rx="12" ry="12" fill="url(#acBg)"/>

    <!-- Soft ambient color behind spline -->
    <g filter="url(#acBlur)">
      <ellipse cx="860" cy="200" rx="280" ry="130" fill="url(#acEmerald)">
        <animate attributeName="opacity" values="0.75;1;0.75" dur="15s" repeatCount="indefinite"/>
      </ellipse>
      <ellipse cx="1050" cy="110" rx="240" ry="120" fill="url(#acCobalt)">
        <animate attributeName="opacity" values="0.8;1;0.8" dur="18s" repeatCount="indefinite"/>
      </ellipse>
    </g>

    <!-- Faint right dot matrix & delicate orbital arcs (explicit 1162 18 pivot) -->
    <rect x="780" y="0" width="420" height="260" fill="url(#acDots)" mask="url(#acDotMask)"/>
    <g fill="none" stroke-linecap="round">
      <circle cx="1162" cy="18" r="84" stroke="#8B949E" stroke-width="0.9" stroke-opacity="0.09"/>
      <circle cx="1162" cy="18" r="128" stroke="#8B949E" stroke-width="0.9" stroke-opacity="0.07"/>
      <path d="{arc_in}" stroke="#46C69E" stroke-width="1" stroke-opacity="0.24">
        <animateTransform attributeName="transform" type="rotate" from="360 1162 18" to="0 1162 18" dur="70s" repeatCount="indefinite"/>
      </path>
      <path d="{arc_out}" stroke="#9B8AFB" stroke-width="1" stroke-opacity="0.20">
        <animateTransform attributeName="transform" type="rotate" from="0 1162 18" to="360 1162 18" dur="92s" repeatCount="indefinite"/>
      </path>
    </g>

    <!-- Header bar (static 1px #21262D hairline) -->
    <text class="mono hdr-l" x="56" y="33">LANGUAGES &amp; MOMENTUM</text>
    <text class="mono hdr-r" x="1144" y="33" text-anchor="end">{m["repo_total"]} PUBLIC REPOS  ·  PAST 30 DAYS</text>
    <line x1="56" y1="52" x2="1144" y2="52" stroke="#21262D" stroke-width="1"/>

    <!-- Vertical static divider -->
    <line x1="496" y1="82" x2="496" y2="276" stroke="#1B2028" stroke-width="1"/>

    <!-- Left Column: Top Languages (x=56..456) -->
    <text class="mono sec-l" x="56" y="94">TOP LANGUAGES</text>
    <text class="mono sec-r" x="456" y="94" text-anchor="end">BY CODE BYTES</text>
    <rect x="{bar_x:.1f}" y="{bar_y:.1f}" width="{bar_w:.1f}" height="{bar_h:.1f}" rx="4.5" ry="4.5" fill="#161B22"/>
    <g clip-path="url(#acBarClip)">
{chr(10).join(seg_markup)}
    </g>
{chr(10).join(legend_markup)}

    <!-- Right Column: 30-Day Activity (x=536..1144) -->
    <text class="mono sec-l" x="536" y="94">30-DAY ACTIVITY</text>
    <text class="mono sec-r-act" x="1144" y="94" text-anchor="end">PEAK {peak}/DAY  ·  AVG {avg:.1f}/DAY</text>

    <!-- 3 crisp static horizontal gridlines + Y-axis labels -->
    <line x1="{cx0:.1f}" y1="{cy_top:.1f}" x2="{cx1:.1f}" y2="{cy_top:.1f}" stroke="#1B2028" stroke-width="1"/>
    <text class="mono axis" x="536" y="{cy_top + 4:.1f}">{y_max}</text>

    <line x1="{cx0:.1f}" y1="{(cy_top + cy_bot)/2:.1f}" x2="{cx1:.1f}" y2="{(cy_top + cy_bot)/2:.1f}" stroke="#1B2028" stroke-width="1"/>
    <text class="mono axis" x="536" y="{(cy_top + cy_bot)/2 + 4:.1f}">{y_mid}</text>

    <line x1="{cx0:.1f}" y1="{cy_bot:.1f}" x2="{cx1:.1f}" y2="{cy_bot:.1f}" stroke="#1B2028" stroke-width="1"/>
    <text class="mono axis" x="536" y="{cy_bot + 4:.1f}">0</text>

    <!-- Dashed average reference line -->
    <line x1="{cx0:.1f}" y1="{avg_y:.2f}" x2="{cx1:.1f}" y2="{avg_y:.2f}" stroke="#6E7681" stroke-width="1" stroke-dasharray="3 4" stroke-opacity="0.38"/>

    <!-- Area fill + monotone cubic Hermite spline -->
    {f'<path d="{area_d}" fill="url(#acAreaFade)"/>' if area_d else ''}
    <path id="activitySpline" d="{spline_d}" fill="none" stroke="url(#acSplineStroke)" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/>

    <!-- Peak marker -->
{peak_marker}

    <!-- Traveling luminous bead -->
{travel_bead}

    <!-- Endpoint today dot -->
    <circle class="pulse-dot" cx="{end_x:.2f}" cy="{end_y:.2f}" r="3.2" fill="#46C69E">
      <animate attributeName="opacity" values="0.65;1;0.65" dur="4s" repeatCount="indefinite"/>
    </circle>

    <!-- X-axis date labels -->
    <text class="mono axis" x="{cx0:.1f}" y="278">{lbl_start}</text>
    <text class="mono axis" x="{(cx0 + cx1)/2:.1f}" y="278" text-anchor="middle">{lbl_mid}</text>
    <text class="mono axis" x="{cx1:.1f}" y="278" text-anchor="end">{lbl_end}</text>
  </g>

  <rect x="0.5" y="0.5" width="1199" height="309" rx="12" ry="12" fill="none" stroke="#21262D" stroke-width="1"/>
</svg>
'''


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        print("ERROR: GITHUB_TOKEN environment variable is required.", file=sys.stderr)
        return 1

    login = os.environ.get("GITHUB_USERNAME", "kanishkupadhyay1").strip() or "kanishkupadhyay1"
    out_dir = os.environ.get("OUTPUT_DIR", "assets").strip() or "assets"

    try:
        metrics = compute_metrics(token, login)
        ov_svg = build_overview_svg(metrics)
        ac_svg = build_activity_svg(metrics)
        ET.fromstring(ov_svg)
        ET.fromstring(ac_svg)
    except Exception as exc:
        print(f"ERROR: Failed to generate analytics cards: {exc}", file=sys.stderr)
        return 1

    os.makedirs(out_dir, exist_ok=True)
    ov_path = os.path.join(out_dir, "analytics-overview.svg")
    ac_path = os.path.join(out_dir, "analytics-activity.svg")
    with open(ov_path, "w", encoding="utf-8") as fh:
        fh.write(ov_svg)
    with open(ac_path, "w", encoding="utf-8") as fh:
        fh.write(ac_svg)

    print(
        f"Generated {ov_path} ({len(ov_svg)} B) and {ac_path} ({len(ac_svg)} B) "
        f"for {login}: {metrics['total_contrib']} contribs, {metrics['cur_streak']}d streak, "
        f"{metrics['best_streak']}d best, {metrics['total_stars']} stars."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
