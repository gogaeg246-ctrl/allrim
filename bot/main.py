"""매진 유력 티켓오픈 알림봇.

python -m bot.main --mode run      # 새 공지 확인 → 알림 (+ 정해진 시각엔 요약)
python -m bot.main --mode check    # 수집·점수만 출력 (전송·저장 안 함, 점검용)
python -m bot.main --mode summary  # 지금 바로 요약 보내기
"""
import argparse
import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

import yaml

from . import sources, telegram
from .parse import KST, parse_notice
from .score import score_notice

ROOT = Path(__file__).resolve().parent.parent
STATE_PATH = ROOT / "state.json"


def load_cfg():
    return yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))


def load_state():
    if STATE_PATH.exists():
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    return {}


def save_state(st):
    STATE_PATH.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")


def collect(state, log, lookback=0):
    """모든 예매처 공지 목록 수집. 실패한 예매처는 건너뜀."""
    out = []
    jobs = [("interpark", lambda: sources.interpark_list(state, min(lookback * 10, 300))),
            ("melon", sources.melon_list),
            ("ticketlink", lambda: sources.ticketlink_list(state, lookback)),
            ("yes24", sources.yes24_list)]
    for name, fn in jobs:
        try:
            items, how = fn()
            if name == "ticketlink":
                ids = [int(i["id"]) for i in items if i["id"].isdigit()]
                if ids:
                    state["ticketlink_last_id"] = max(ids + [int(state.get("ticketlink_last_id") or 0)])
                items = [i for i in items if "오픈" in i["title"]]
            for i in items:
                i["source"] = name
            log(f"✅ {name}: {len(items)}건 ({how})")
            out += items
        except Exception as e:  # noqa: BLE001
            log(f"❌ {name}: {e}")
    return out


def evaluate(item, cfg):
    text = sources.fetch_detail(item)
    info = parse_notice(item["title"], text)
    info["rank"] = item.get("rank")
    score, reasons = score_notice(item["title"], text, info, cfg)
    return {**{k: v for k, v in item.items() if k not in ("extra", "text")}, **info,
            "score": score, "reasons": reasons}


def upcoming(state, start, end):
    rows = []
    for n in state.get("hot", {}).values():
        for kind, iso in n.get("times", []):
            dt = datetime.fromisoformat(iso)
            if start <= dt < end:
                rows.append((iso, n))
    return sorted(rows, key=lambda r: r[0])


def send_summary(state):
    now = datetime.now(KST)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    rows = upcoming(state, now, today + timedelta(days=2))
    telegram.send(telegram.summary_message(f"{now.month}/{now.day} 오늘·내일 매진 유력 오픈", rows))
    state["last_summary"] = now.date().isoformat()


def prune(state):
    """오픈이 지난 지 7일 넘은 공연, 날짜 없이 30일 넘은 공지는 정리."""
    now = datetime.now(KST)
    for bucket in ("hot", "all"):
        d = state.get(bucket, {})
        for key in list(d):
            times = [datetime.fromisoformat(t) for _, t in d[key].get("times", [])]
            found = datetime.fromisoformat(d[key].get("found") or now.isoformat())
            if (times and max(times) < now - timedelta(days=7)) or (not times and found < now - timedelta(days=30)):
                del d[key]
    state["updated"] = now.isoformat()
    state["threshold"] = load_cfg().get("threshold", 6)
    seen = state.get("seen", [])
    state["seen"] = seen[-3000:]


def run(mode):
    cfg = load_cfg()
    state = load_state()
    logs = []
    log = lambda m: (print(m), logs.append(m))  # noqa: E731

    if mode == "summary":
        send_summary(state); save_state(state); return

    first_run = "seen" not in state
    # 예전 기록(hot)을 목록 페이지용 기록(all)에 합침
    for k, v in state.get("hot", {}).items():
        state.setdefault("all", {}).setdefault(k, v)
    # 한 번만: 최근 공지를 넓게 다시 훑어서 목록을 채움 (이미 알림 보낸 건 다시 안 보냄)
    rescan = mode != "check" and not state.get("rescan_v2")
    lookback = 15 if mode == "check" else (60 if rescan else 0)
    seen = set(state.get("seen", []))
    items = collect(state, log, lookback=lookback)
    if rescan:
        new = items
        state["rescan_v2"] = True
    else:
        new = [i for i in items if f"{i['source']}:{i['id']}" not in seen]
    if mode == "check":
        # 점검 모드는 예매처마다 앞쪽 6건씩만 자세히
        new = [i for src in ("interpark", "melon", "ticketlink", "yes24")
               for i in [x for x in items if x["source"] == src][:6]]
    log(f"새 공지 {len(new)}건 분석")

    hot_new = []
    for item in new:
        n = evaluate(item, cfg)
        time.sleep(0.7)  # 예매처 서버에 부담 주지 않게
        mark = "🔥" if n["score"] >= cfg["threshold"] else "  "
        log(f"{mark} {n['score']:>2}점 [{n['source']}] {n['title'][:50]} | "
            f"{n['genre']} | {n['venue'][:20]} | {n['times']} | {', '.join(n['reasons'])}")
        if mode == "check":
            continue
        key = f"{n['source']}:{n['id']}"
        already = key in seen
        n["found"] = state.get("all", {}).get(key, {}).get("found") or datetime.now(KST).isoformat()
        old = state.get("all", {}).get(key)
        if old and old.get("times") and not n.get("times") and old.get("score", 0) > n["score"]:
            n = {**old, "found": n["found"]}           # 다시 읽기에 실패했으면 예전 정보 유지
        state.setdefault("all", {})[key] = n          # 목록 페이지(index.html)에 보여줄 전체 기록
        if not already:
            seen.add(key)
            state.setdefault("seen", []).append(key)
        if n["score"] >= cfg["threshold"]:
            state.setdefault("hot", {})[key] = n
            if not already:
                hot_new.append(n)

    if mode == "check":
        return

    if first_run:
        telegram.send(f"🤖 티켓오픈 알림봇 시작!\n현재 공지 {len(items)}건 중 매진 유력 {len(hot_new)}건을 찾았어요.\n"
                      "지금부터 새 공지만 알려드릴게요.")
        state["seen"] = sorted(seen)
        send_summary(state)
    else:
        for n in hot_new:
            telegram.send(telegram.notice_message(n))
            time.sleep(1)

    now = datetime.now(KST)
    if now.hour >= cfg.get("summary_hour", 9) and state.get("last_summary") != now.date().isoformat():
        send_summary(state)

    # 3개 예매처가 전부 실패하면 알려줌 (하루 한 번)
    if all(l.startswith("❌") for l in logs[:4]) and state.get("last_error_alert") != now.date().isoformat():
        telegram.send("⚠️ 티켓 알림봇: 예매처 공지를 하나도 못 가져왔어요. GitHub Actions 로그를 확인해 주세요.\n"
                      + "\n".join(logs[:4]))
        state["last_error_alert"] = now.date().isoformat()

    prune(state)
    save_state(state)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--mode", default=os.environ.get("MODE", "run"), choices=["run", "check", "summary"])
    run(p.parse_args().mode)
