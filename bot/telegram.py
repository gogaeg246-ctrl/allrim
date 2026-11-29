import html
import os
from datetime import datetime

import requests

WEEK = "월화수목금토일"
SOURCE_NAME = {"interpark": "인터파크(NOL)", "melon": "멜론티켓", "ticketlink": "티켓링크", "yes24": "예스24"}


def fmt_dt(iso):
    d = datetime.fromisoformat(iso)
    return f"{d.month}/{d.day}({WEEK[d.weekday()]}) {d:%H:%M}"


def notice_message(n):
    e = html.escape
    lines = [f"🔥 <b>매진 유력</b> | 점수 {n['score']}", "",
             f"<b>[{e(n['genre'])}] {e(n['title'])}</b>"]
    if n.get("venue"):
        lines.append(f"📍 {e(n['venue'])}")
    lines.append(f"🎟 {SOURCE_NAME.get(n['source'], n['source'])}")
    times = n.get("times", [])
    for kind, iso in times[:4]:
        lines.append(f"⏰ {kind}  {fmt_dt(iso)}")
    if len(times) > 4:
        lines.append(f"   … 외 {len(times) - 4}개 회차 (공지 참고)")
    if not n.get("times"):
        lines.append("⏰ 오픈 일시: 공지에서 확인")
    if n.get("limit"):
        lines.append(f"👤 1인 {n['limit']}매 제한")
    if n.get("views"):
        lines.append(f"👀 조회수 {n['views']:,}")
    if n.get("rank"):
        lines.append(f"🏆 멜론 조회순 {n['rank']}위")
    if n.get("likes"):
        lines.append(f"❤️ 관심 {n['likes']:,}")
    lines += ["", f"근거: {e(' · '.join(n['reasons']))}",
              f'🔗 <a href="{e(n["url"])}">공지 바로가기</a>']
    return "\n".join(lines)


def summary_message(title, rows):
    if not rows:
        return f"📅 <b>{title}</b>\n\n예정된 매진 유력 오픈이 없어요."
    lines = [f"📅 <b>{title}</b>", ""]
    for when, n in rows:
        lines.append(f"• {fmt_dt(when)} [{SOURCE_NAME.get(n['source'], n['source'])}] "
                     f'<a href="{html.escape(n["url"])}">{html.escape(n["title"])}</a> ({n["score"]}점)')
    return "\n".join(lines)


def send(text):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print("[텔레그램 미설정] 보낼 메시지:\n" + text + "\n")
        return
    for cid in [c.strip() for c in chat.split(",") if c.strip()]:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          data={"chat_id": cid, "text": text, "parse_mode": "HTML",
                                "disable_web_page_preview": "true"}, timeout=20)
        if not r.ok:
            print("텔레그램 전송 실패:", r.status_code, r.text[:300])
