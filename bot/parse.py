"""공지 본문 텍스트에서 오픈 일시·장소·매수 제한 등을 뽑아냅니다."""
import re
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))

# 2026년 12월 10일(수) 오후 8시 / 12.10(수) 20:00 / 2026.12.10 20시 등
DATE_RE = re.compile(
    r"(?:(20\d{2})\s*[년./-]\s*)?"
    r"(\d{1,2})\s*[월./-]\s*(\d{1,2})\s*일?\.?\s*"
    r"(?:\(\s*(?:[월화수목금토일]|MON|TUE|WED|THU|FRI|SAT|SUN)[A-Z]*\.?\s*\)|[월화수목금토일]요일)?\s*"
    r"(?:(오전|오후|AM|PM|am|pm)\s*)?"
    r"(\d{1,2})\s*(?::\s*(\d{2})|시\s*(?:(\d{1,2})\s*분)?|(?=\s*(?:AM|PM|am|pm)))"
    r"(?:\s*(AM|PM|am|pm))?",
    re.I,
)

PRESALE_WORDS = ("선예매", "팬클럽", "FAN CLUB", "FANCLUB", "멤버십 예매", "멤버십예매", "선 예매", "PRESALE", "PRE-SALE")
GENERAL_WORDS = ("일반예매", "일반 예매", "일반 판매", "일반판매", "티켓오픈", "티켓 오픈", "예매 오픈", "예매오픈", "오픈일", "GENERAL SALE", "GENERAL TICKET", "TICKET OPEN")


def _to_dt(m, now):
    year, mon, day, ampm, hour, minute, minute2, ampm2 = m.groups()
    ampm = ampm or ampm2
    mon, day, hour = int(mon), int(day), int(hour)
    minute = int(minute or minute2 or 0)
    if not (1 <= mon <= 12 and 1 <= day <= 31 and 0 <= hour <= 24 and minute < 60):
        return None
    ampm = (ampm or "").upper()
    if ampm in ("오후", "PM") and hour < 12:
        hour += 12
    if ampm in ("오전", "AM") and hour == 12:
        hour = 0
    if hour == 24:
        hour = 23
        minute = 59
    y = int(year) if year else now.year
    try:
        dt = datetime(y, mon, day, hour, minute, tzinfo=KST)
    except ValueError:
        return None
    # 연도 생략 + 한참 과거 날짜 → 내년으로 간주 (12월에 1월 오픈 공지 등)
    if not year and dt < now - timedelta(days=60):
        dt = dt.replace(year=y + 1)
    return dt


def find_dates(line, now):
    out = []
    for m in DATE_RE.finditer(line):
        dt = _to_dt(m, now)
        if dt:
            out.append(dt)
    return out


def _lines(text):
    return [l.strip() for l in text.splitlines() if l.strip()]


def extract_open_times(text, now=None):
    """[(구분, datetime)] 목록. 구분은 '선예매' 또는 '일반예매'."""
    now = now or datetime.now(KST)
    lines = _lines(text)
    found = []
    for i, line in enumerate(lines):
        kind = None
        up = line.upper()
        if any(w in up for w in PRESALE_WORDS):
            kind = "선예매"
        elif any(w in up for w in GENERAL_WORDS):
            kind = "일반예매"
        if not kind:
            continue
        # 같은 줄에 날짜가 없으면 다음 두 줄까지 봄
        chunk = " ".join(lines[i:i + 3]) if not find_dates(line, now) else line
        dates = find_dates(chunk, now)
        # 마감 시각(23:59 등)과 이미 하루 넘게 지난 시각은 뺌
        dates = [d for d in dates if d.minute != 59 and d > now - timedelta(days=1)]
        if dates:
            found.append((kind, dates[0]))
    # 중복 제거, 시간순
    pre = {dt for k, dt in found if k == "선예매"}
    found = [(k, dt) for k, dt in found if not (k == "일반예매" and dt in pre)]
    uniq = sorted(set(found), key=lambda x: x[1])
    return uniq


def extract_venue(text):
    lines = _lines(text)
    for i, line in enumerate(lines):
        m = re.match(r"^[\-·•▶■*\s]*(?:공연\s*)?장소\s*[:：]?\s*(.*)$", line)
        if not m:
            continue
        v = m.group(1).strip() or (lines[i + 1].lstrip(":： ").strip() if i + 1 < len(lines) else "")
        if v and len(v) < 60:
            return v
    return ""


def extract_limit(text):
    m = re.search(r"1\s*인\s*(?:당\s*)?(?:최대\s*)?(\d+)\s*매", text)
    return int(m.group(1)) if m else None


def extract_views(text):
    m = re.search(r"조회\s*수?\s*[:：]?\s*([\d,]{2,})", text)
    return int(m.group(1).replace(",", "")) if m else None


def extract_likes(text):
    """관심·찜·좋아요 수 (NOL 등 조회수 대신 관심 수를 보여주는 곳)."""
    m = re.search(r"(?:관심|찜|좋아요|기대평)\s*(?:수)?\s*[:：]?\s*([\d,]{2,})", text)
    return int(m.group(1).replace(",", "")) if m else None


def detect_genre(title, text=""):
    """장르는 제목으로만 판단 (본문엔 메뉴 글자가 섞여 있어서)."""
    t = title.upper()
    if any(k in t for k in ("팬미팅", "FANMEETING", "FAN MEETING", "FAN-CON", "FANCON", "팬콘", "팬 콘서트")):
        return "팬미팅"
    if "뮤지컬" in t or "MUSICAL" in t:
        return "뮤지컬"
    if "필름콘서트" in t.replace(" ", "") or "연극" in t or "클래식" in t or "오케스트라" in t:
        return "기타"
    if any(k in t for k in ("콘서트", "CONCERT", "TOUR", "투어", "LIVE", "라이브", "IN SEOUL",
                            "단독 공연", "단독공연", "페스티벌", "FESTIVAL", "쇼케이스", "SHOWCASE")):
        return "콘서트"
    return "기타"


def parse_notice(title, text, now=None):
    return {
        "times": [(k, dt.isoformat()) for k, dt in extract_open_times(text, now)],
        "venue": extract_venue(text),
        "limit": extract_limit(text),
        "views": extract_views(text),
        "likes": extract_likes(text),
        "genre": detect_genre(title, text),
        "exclusive": bool(re.search(r"단독\s*판매|\[단독\]|단독\s*오픈|EXCLUSIVE", title, re.I)),
    }
