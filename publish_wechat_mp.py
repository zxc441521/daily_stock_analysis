# -*- coding: utf-8 -*-
"""
把本次生成的分析报告发布到微信公众号（已认证订阅号）。

流程：access_token -> 上传封面图（永久素材）-> 新建草稿 -> 发布。
只发当天生成的报告；当天没有新报告则跳过，不发旧报告。
额度用完（45009）时只告警不报错，因为当天文章可能已由手动测试发出。
"""

import glob
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone

import requests

WX_TOKEN_URL = "https://api.weixin.qq.com/cgi-bin/token"
WX_MATERIAL_URL = "https://api.weixin.qq.com/cgi-bin/material/add_material"
WX_DRAFT_URL = "https://api.weixin.qq.com/cgi-bin/draft/add"
WX_PUBLISH_URL = "https://api.weixin.qq.com/cgi-bin/freepublish/submit"
WX_PUBLISH_GET_URL = "https://api.weixin.qq.com/cgi-bin/freepublish/get"

REPORT_DIR = "reports"
MAX_HTML_BYTES = 120_000
BJ = timezone(timedelta(hours=8))


def log(msg):
    print(msg, flush=True)


def today_str():
    return datetime.now(BJ).strftime("%Y%m%d")


def report_date(path):
    m = re.search(r"(\d{8})", os.path.basename(path))
    if m:
        d = m.group(1)
        return f"{d[:4]}-{d[4:6]}-{d[6:]}"
    return datetime.now(BJ).strftime("%Y-%m-%d")


def find_today_report():
    """只找今天生成的报告；没有则返回 None（不发旧报告）。"""
    today = today_str()
    for pattern in ("market_review_*.md", "report_*.md"):
        for path in sorted(glob.glob(os.path.join(REPORT_DIR, pattern))):
            if today in os.path.basename(path):
                return path
    return None


def strip_appendix(md):
    marker = "【结构化数据附录"
    idx = md.find(marker)
    if idx != -1:
        md = md[:idx].rstrip()
    md = re.sub(r"^\[dsa-market-region\]:.*$", "", md, flags=re.M)
    return md.strip()


def plain_text(md):
    text = re.sub(r"!\[.*?\]\(.*?\)", "", md)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"[#>*`_|]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def md_to_html(md):
    import markdown

    html = markdown.markdown(
        md, extensions=["tables", "fenced_code", "sane_lists"]
    )
    # 微信文章不支持外链/本地图片，直接去掉
    html = re.sub(r"<img[^>]*>", "", html)
    return html


def make_title(path, region):
    date = report_date(path)
    if "market_review" in os.path.basename(path):
        prefix = "美股大盘复盘" if region == "us" else "大盘复盘"
        return f"{prefix} {date}"
    return f"每日股票分析 {date}"


def make_cover(path_out, date):
    """生成 900x500 封面图（深蓝底 + 白字，无需中文字体）。"""
    from PIL import Image, ImageDraw, ImageFont

    w, h = 900, 500
    img = Image.new("RGB", (w, h), (13, 27, 62))
    draw = ImageDraw.Draw(img)
    # 顶部细金线 + 底部色块
    draw.rectangle([0, 0, w, 8], fill=(212, 175, 55))
    draw.rectangle([0, h - 90, w, h], fill=(9, 20, 48))
    for x in range(0, w, 4):
        draw.line([(x, 300), (x + 2, 300)], fill=(30, 60, 110), width=1)
    try:
        font_big = ImageFont.truetype(
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 76
        )
        font_small = ImageFont.truetype(
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 34
        )
    except Exception:
        font_big = ImageFont.load_default()
        font_small = font_big
    draw.text((60, 130), "US MARKET", fill=(255, 255, 255), font=font_big)
    draw.text((60, 230), "REVIEW", fill=(255, 255, 255), font=font_big)
    draw.text((60, 380), date, fill=(170, 195, 225), font=font_small)
    img.save(path_out, "PNG")


def wx_post_json(url, payload, token):
    r = requests.post(
        url, params={"access_token": token}, json=payload, timeout=30
    )
    r.raise_for_status()
    data = r.json()
    if data.get("errcode"):
        raise RuntimeError(
            f"微信接口错误 {data.get('errcode')}: {data.get('errmsg')}"
        )
    return data


def main():
    appid = os.environ.get("WECHAT_MP_APPID", "").strip()
    secret = os.environ.get("WECHAT_MP_APPSECRET", "").strip()
    if not appid or not secret:
        log("⚪ 未配置 WECHAT_MP_APPID/WECHAT_MP_APPSECRET，跳过公众号发布")
        return 0

    report = find_today_report()
    if not report:
        log("⚪ 今天没有新生成的报告，跳过公众号发布")
        return 0
    log(f"📄 待发布报告: {report}")

    region = os.environ.get("MARKET_REVIEW_REGION", "cn").strip().lower()
    with open(report, encoding="utf-8") as f:
        md = strip_appendix(f.read())
    html = md_to_html(md)
    if len(html.encode("utf-8")) > MAX_HTML_BYTES:
        log(f"⚠️ 报告 HTML 超过 {MAX_HTML_BYTES} 字节，截断后发布")
        md = md[: MAX_HTML_BYTES // 2] + "\n\n> （内容过长，已截断）"
        html = md_to_html(md)
    title = make_title(report, region)
    digest = plain_text(md)[:120]
    log(f"📰 标题: {title}")

    # 1. access_token
    r = requests.get(
        WX_TOKEN_URL,
        params={
            "grant_type": "client_credential",
            "appid": appid,
            "secret": secret,
        },
        timeout=30,
    )
    r.raise_for_status()
    data = r.json()
    if data.get("errcode"):
        log(f"❌ 获取 access_token 失败 {data.get('errcode')}: {data.get('errmsg')}")
        return 1
    token = data["access_token"]

    # 2. 上传封面图（永久素材）
    cover_path = "mp-cover.png"
    make_cover(cover_path, report_date(report))
    with open(cover_path, "rb") as f:
        r = requests.post(
            WX_MATERIAL_URL,
            params={"access_token": token, "type": "image"},
            files={"media": ("mp-cover.png", f, "image/png")},
            timeout=60,
        )
    r.raise_for_status()
    data = r.json()
    if data.get("errcode"):
        log(f"❌ 上传封面图失败 {data.get('errcode')}: {data.get('errmsg')}")
        return 1
    thumb_media_id = data["media_id"]
    log(f"✅ 封面图已上传 media_id={thumb_media_id}")

    # 3. 新建草稿
    content = (
        '<div style="font-size:16px;line-height:1.8;color:#222;">'
        f"{html}</div>"
    )
    draft = wx_post_json(
        WX_DRAFT_URL,
        {
            "articles": [
                {
                    "title": title,
                    "author": "",
                    "digest": digest,
                    "content": content,
                    "content_source_url": "",
                    "thumb_media_id": thumb_media_id,
                    "need_open_comment": 0,
                    "only_fans_can_comment": 0,
                }
            ]
        },
        token,
    )
    media_id = draft["media_id"]
    log(f"✅ 草稿已创建 media_id={media_id}")

    # 4. 发布
    try:
        pub = wx_post_json(WX_PUBLISH_URL, {"media_id": media_id}, token)
    except RuntimeError as e:
        if "45009" in str(e):
            log("⚠️ 今日群发额度已用完（45009），草稿已保存，可在公众号后台手动发布；本次不算失败")
            return 0
        log(f"❌ 发布失败: {e}")
        return 1
    publish_id = pub["publish_id"]
    log(f"✅ 已提交发布 publish_id={publish_id}")

    # 5. 查一次发布状态
    time.sleep(10)
    status = wx_post_json(WX_PUBLISH_GET_URL, {"publish_id": publish_id}, token)
    st = status.get("publish_status")
    log(f"发布状态: {st}（0=成功，1=发布中，2=失败）")
    if st == 0:
        try:
            url = status["article_detail"]["items"][0]["article_url"]
            log(f"🔗 文章链接: {url}")
        except Exception:
            pass
        return 0
    if st == 2:
        log(f"❌ 发布失败: {status}")
        return 1
    log("⏳ 仍在发布中，请稍后在公众号后台查看")
    return 0


if __name__ == "__main__":
    sys.exit(main())
