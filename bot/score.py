"""매진 가능성 점수 계산."""


def _has(text, words):
    up = text.upper()
    return next((w for w in words if w.upper() in up), None)


def score_notice(title, text, info, cfg):
    s = cfg["scores"]
    full = f"{title}\n{text}"
    points, reasons = 0, []

    if _has(title, cfg.get("exclude_keywords", [])):
        return 0, ["제외 키워드"]

    if any(k == "선예매" for k, _ in info["times"]):
        points += s["presale"]; reasons.append("선예매")

    if info["limit"] and info["limit"] <= 2:
        points += s["limit"]; reasons.append(f"1인 {info['limit']}매")

    g = info["genre"]
    if g in ("콘서트", "팬미팅"):
        points += s["concert"]; reasons.append(g)
    elif g == "뮤지컬":
        points += s["musical"]; reasons.append("뮤지컬")

    venue_text = info["venue"] or full[:1500]
    if _has(venue_text, cfg.get("big_venues", [])):
        points += s["big_venue"]; reasons.append("대형 공연장")
    elif _has(venue_text, cfg.get("small_venues", [])) and points >= 3:
        points += s["small_venue"]; reasons.append("소규모 공연장")

    if info["exclusive"]:
        points += s["exclusive"]; reasons.append("단독판매")

    artist = _has(full, cfg.get("artists") or [])
    if artist:
        points += s["artist"]; reasons.append(f"관심: {artist}")

    if info["views"] and info["views"] >= cfg.get("popular_views", 10000):
        points += s["popular"]; reasons.append(f"조회 {info['views']:,}")

    if info.get("rank") and info["rank"] <= cfg.get("popular_rank", 10):
        points += s["popular"]; reasons.append(f"멜론 조회 {info['rank']}위")

    if info.get("likes") and info["likes"] >= cfg.get("popular_likes", 1000):
        points += s["popular"]; reasons.append(f"관심 {info['likes']:,}")

    return points, reasons
