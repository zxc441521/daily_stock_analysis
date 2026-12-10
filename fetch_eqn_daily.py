# -*- coding: utf-8 -*-
"""
把方程式新闻（eqn.news）过去 24 小时的 major + main 要闻汇总，
追加到今天生成的报告 Markdown 末尾，让公众号文章里带上每日资讯汇总。

只用标准库，免 key。失败时只告警不报错，不影响后面的公众号发布。
"""

import glob
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = "https://api.eqn.news/public/v1"
BJ = timezone(timedelta(hours=8))
MARKER = "<!-- eqn-daily-summary -->"
SECTION_TITLE = "## 📰 方程式新闻 · 每日汇总"
MAX_ITEMS = 5
SINCE_HOURS = 24


def log(msg):
    print(msg, flush=True)


def fetch(path, params=None):
    url = BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(
            {k: v for k, v in params.items() if v is not None}
        )
    req = urllib.request.Request(
        url, headers={"User-Agent": "muse-eqn-daily/1.0"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_channel(channel, since):
    """拉一个频道过去 24 小时的快讯，自动翻页。"""
    items = []
    before = None
    for _ in range(5):
        data = fetch(
            "/news", {"channel": channel, "limit": 20, "before": before}
        )
        batch = data.get("items") or []
        if not batch:
            break
        stop = False
        for item in batch:
            t = datetime.fromisoformat(item["time"].replace("Z", "+00:00"))
            if t < since:
                stop = True
                break
            items.append(item)
        if stop or not data.get("next_cursor"):
            break
        before = data["next_cursor"]
    return items


def fmt_time(iso):
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return dt.astimezone(BJ).strftime("%m-%d %H:%M")


def format_section(items):
    lines = [MARKER, "", SECTION_TITLE, ""]
    for item in items:
        title = (item.get("zh") or item.get("en") or "").replace("\n", " ").strip()
        url = item.get("url", "")
        lines.append(f"- **{fmt_time(item['time'])}** {title}")
        ai = item.get("ai") or {}
        points = (ai.get("summary") or {}).get("points") or []
        for p in points[:2]:
            if p.get("zh"):
                lines.append(f"  - {p['zh']}")
        if url:
            lines.append(f"  - [原文链接]({url})")
    lines.append("")
    lines.append("> 以上为方程式新闻过去 24 小时要闻汇总，AI 摘要由平台提供，仅供参考，不构成投资建议。")
    lines.append("")
    return "\n".join(lines)


def find_today_report():
    today = datetime.now(BJ).strftime("%Y%m%d")
    for pattern in ("market_review_*.md", "report_*.md"):
        for path in sorted(glob.glob(os.path.join("reports", pattern))):
            if today in os.path.basename(path):
                return path
    return None


def main():
    report = find_today_report()
    if not report:
        log("⚪ 今天没有新生成的报告，跳过方程式新闻汇总")
        return 0
    with open(report, encoding="utf-8") as f:
        content = f.read()
    if MARKER in content:
        log("⚪ 报告里已有今日方程式新闻汇总，跳过")
        return 0

    since = datetime.now(timezone.utc) - timedelta(hours=SINCE_HOURS)
    try:
        # 只取 main 频道：major 频道本身就是价格异动快讯（BTC/ETH 反弹 x%、全市场小涨/小跌），
        # 放进文章太吵；main 才是实质新闻。
        items = fetch_channel("main", since)
        items = sorted(items, key=lambda x: x["time"], reverse=True)[:MAX_ITEMS]
    except urllib.error.HTTPError as e:
        log(f"⚠️ 方程式新闻接口失败 HTTP {e.code}，跳过汇总")
        return 0
    except Exception as e:
        log(f"⚠️ 方程式新闻拉取失败 {e}，跳过汇总")
        return 0

    if not items:
        log("⚪ 过去 24 小时没有 main 要闻，跳过汇总")
        return 0

    section = format_section(items)
    # 插在结构化数据附录之前（附录必须留在报告最后，发布脚本会从附录标记处截断）
    appendix = "【结构化数据附录"
    idx = content.find(appendix)
    if idx != -1:
        content = content[:idx].rstrip() + "\n\n" + section + content[idx:]
    else:
        content = content.rstrip() + "\n\n" + section
    with open(report, "w", encoding="utf-8") as f:
        f.write(content)
    log(f"✅ 已追加方程式新闻汇总（{len(items)} 条）到 {report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
