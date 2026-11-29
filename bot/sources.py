"""예매처별 티켓오픈 공지 수집.

각 예매처는 사이트 구조가 바뀔 수 있어서, 방법을 여러 개 준비해 두고
앞의 방법이 실패하면 다음 방법을 시도합니다.
"""
import json
import re
import time
from datetime import datetime
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

S = requests.Session()
S.headers.update({"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"})


def _get(url, **kw):
    r = S.get(url, timeout=20, **kw)
    r.raise_for_status()
    if not r.encoding or r.encoding.lower() in ("iso-8859-1", "ascii"):
        r.encoding = r.apparent_encoding
    return r


def page_text(html):
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "noscript", "title", "head"]):
        t.decompose()
    return (soup.body or soup).get_text("\n")


def _links(html, pattern, base, page_url=None):
    """HTML에서 pattern(정규식, 그룹1=ID)에 맞는 링크와 제목을 뽑음.
    page_url을 주면 목록에 적힌 실제 링크 주소를 그대로 씀."""
    soup = BeautifulSoup(html, "html.parser")
    out = {}
    for a in soup.find_all("a"):
        raw = a.get("href", "")
        href = raw + " " + a.get("onclick", "")
        m = re.search(pattern, href)
        if not m:
            continue
        title = " ".join(a.get_text(" ").split())
        nid = m.group(1)
        url = base.format(id=nid)
        if page_url and raw and not raw.lower().startswith("javascript") and m.group(0) in raw:
            url = urljoin(page_url, raw)
        if nid not in out or len(title) > len(out[nid][0]):
            out[nid] = (title, url)
    return [{"id": k, "title": t, "url": u} for k, (t, u) in out.items()]


def _walk_json(obj):
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _walk_json(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk_json(v)


# ───────────────────────── 인터파크 (NOL 티켓) ─────────────────────────
INTERPARK_NEW_DETAIL = "https://tickets.interpark.com/contents/notice/detail/{id}"
INTERPARK_OLD_DETAIL = "https://ticket.interpark.com/webzine/paper/TPNoticeView.asp?bbsno=34&no={id}"


NOL_PRODUCT = "https://nol.yanolja.com/ticket/products/{id}"
_NOL_GENERIC = ("NOL", "NOL 티켓", "NOL TICKET", "야놀자", "")


def nol_page(pid):
    """상품 번호 → (제목, 본문) 또는 None."""
    try:
        r = _get(NOL_PRODUCT.format(id=pid))
    except Exception:  # noqa: BLE001
        return None
    soup = BeautifulSoup(r.text, "html.parser")
    t = soup.title.get_text(" ").strip() if soup.title else ""
    t = re.sub(r"\s*[|\-:]\s*(NOL|놀|야놀자).*$", "", t, flags=re.I).strip()
    if t.upper() in _NOL_GENERIC or "찾을 수 없" in t:
        return None
    return t, page_text(r.text)


def _is_upcoming(title, text):
    """메뉴에도 '오픈 예정' 글자가 있어서, 본문(제목 아래)에서만 확인."""
    if "공지된 일정에 맞춰 예매를 시작" in text:
        return True
    body = main_part(text, title)
    return "오픈 예정" in body or "오픈예정" in body


def nol_find_latest(start, log=print):
    n = start
    for _ in range(80):
        nxt = n + 200
        if any(nol_page(nxt + k) for k in range(0, 40, 8)):
            n = nxt
        else:
            break
    for k in range(n + 240, n - 1, -1):
        if nol_page(k):
            log(f"   NOL 최신 상품 번호: {k}")
            return k
    return n


def interpark_list(state, lookback=0):
    """인터파크 = NOL 티켓. 상품 번호를 따라가며 '오픈 예정' 공연만 모음."""
    yy = datetime.now().year % 100
    last = int(state.get("nol_last_id") or 0)
    first = not last
    if first:
        last = nol_find_latest(int(state.get("nol_seed") or 26014000))
        start = last - 150          # 처음엔 최근 상품 150개 정도를 같이 봄
    else:
        start = last - lookback
        if last // 1000000 < yy:     # 해가 바뀌면 새 번호대(예: 27000001~)도 확인
            if nol_page(yy * 1000000 + 1) or nol_page(yy * 1000000 + 2):
                start = yy * 1000000
    items, misses, pid, newest, readable = [], 0, start, last, 0
    while misses < 30 and pid - start < 400:
        pid += 1
        got = nol_page(pid)
        if not got:
            misses += 1
            continue
        misses = 0
        readable += 1
        newest = max(newest, pid)
        title, text = got
        if _is_upcoming(title, text):
            items.append({"id": str(pid), "title": title, "url": NOL_PRODUCT.format(id=pid), "text": text})
        time.sleep(0.3)
    if first and not readable:
        raise RuntimeError("NOL 상품 페이지를 읽지 못함")
    state["nol_last_id"] = newest
    return items, f"nol-probe (최신 {newest}, 읽은 상품 {readable}개 중 오픈예정 {len(items)}개)"


# ───────────────────────── 멜론티켓 ─────────────────────────
MELON_DETAIL = "https://ticket.melon.com/csoon/detail.htm?csoonId={id}"


def melon_list():
    """멜론은 일부 해외 서버를 가끔 막음(423) → 잠깐 쉬었다가 최대 3번 시도."""
    last = None
    for attempt in range(3):
        try:
            return _melon_once()
        except Exception as e:  # noqa: BLE001
            last = e
            if attempt < 2:
                time.sleep(20)
    raise RuntimeError(f"{last} (3번 시도, 다음 실행 때 다시 시도)")


def _melon_once():
    """멜론 티켓오픈 목록 전체. (조회수는 상세 페이지에서 읽음)"""
    errors = []
    # 방법 1: 목록을 불러오는 ajax (끝 쪽까지)
    items, seen = [], set()
    try:
        for page in range(1, 21):          # 목록 끝 쪽까지 (최대 20쪽)
            page = str(page)
            before = len(items)
            r = S.post("https://ticket.melon.com/csoon/ajax/listTicketOpen.htm",
                       data={"orderType": "2", "pageIndex": page, "schGcode": "GENRE_ALL",
                             "schText": "", "schDt": ""},
                       headers={"Referer": "https://ticket.melon.com/csoon/index.htm",
                                "X-Requested-With": "XMLHttpRequest"}, timeout=20)
            r.raise_for_status()
            for i in _links(r.text, r"csoonId=(\d+)", MELON_DETAIL,
                            page_url="https://ticket.melon.com/csoon/index.htm"):
                if i["id"] not in seen:
                    seen.add(i["id"]); items.append(i)
            if len(items) == before:       # 새 공지가 없으면 마지막 쪽
                break
            time.sleep(1)
        if items:
            return items, f"ajax {page}쪽까지"
        errors.append("ajax 0건")
    except Exception as e:  # noqa: BLE001
        if items:                          # 중간 쪽에서 막혀도 읽은 데까지는 사용
            return items, f"ajax (중간에 끊김: {str(e)[:40]})"
        errors.append(f"ajax 실패: {str(e)[:70]}")
    # 방법 2: 목록 페이지 HTML (PC → 모바일)
    for url in ("https://ticket.melon.com/csoon/index.htm", "https://m.ticket.melon.com/csoon/index.htm"):
        host = url.split("//")[1].split("/")[0]
        try:
            r = _get(url)
            items = _links(r.text, r"csoonId=(\d+)", MELON_DETAIL, page_url=url)
            if items:
                return items, host
            errors.append(f"{host} 0건")
        except Exception as e:  # noqa: BLE001
            errors.append(f"{host}: {str(e)[:60]}")
    raise RuntimeError(" / ".join(errors))


# ───────────────────────── 티켓링크 ─────────────────────────
TICKETLINK_DETAIL = "https://www.ticketlink.co.kr/help/notice/{id}"


TICKETLINK_MOBILE = "https://m.ticketlink.co.kr/help/notice/{id}"
_TL_GENERIC = ("티켓링크", "TICKETLINK", "공지사항", "")


def tl_title(nid):
    """공지 번호가 있으면 제목, 없으면 None. (모바일 페이지 <title>에 공지 제목이 들어 있음)"""
    for url in (TICKETLINK_MOBILE, TICKETLINK_DETAIL):
        try:
            r = _get(url.format(id=nid))
        except Exception:  # noqa: BLE001
            continue
        soup = BeautifulSoup(r.text, "html.parser")
        t = soup.title.get_text(" ").strip() if soup.title else ""
        t = re.sub(r"\s*[|:-]\s*(티켓링크|TICKETLINK).*$", "", t, flags=re.I).strip()
        if t.upper() not in _TL_GENERIC and "오류" not in t and "존재하지" not in t:
            return t
        m = re.search(r"제목\s*\n\s*(.+)", page_text(r.text))
        if m and m.group(1).strip():
            return m.group(1).strip()
    return None


def tl_find_latest(start=65400, log=print):
    """처음 한 번만: 가장 최근 공지 번호를 찾음 (중간에 빈 번호가 있어도 됨)."""
    n = start
    for _ in range(60):
        nxt = n + 100
        if any(tl_title(nxt + k) for k in range(0, 15, 3)):
            n = nxt
        else:
            break
    for k in range(n + 115, n - 1, -1):
        if tl_title(k):
            log(f"   티켓링크 최신 공지 번호: {k}")
            return k
    return n


def ticketlink_list(state, lookback=0):
    # 공지 번호가 순서대로 붙으므로, 마지막으로 본 번호 다음부터 확인
    last_id = int(state.get("ticketlink_last_id") or 0)
    first = not last_id
    if first:
        last_id = tl_find_latest()
        start = last_id - 40   # 처음엔 최근 공지 40개 정도를 같이 봄
    else:
        start = last_id - lookback
    items, misses, nid = [], 0, start
    while misses < 10 and len(items) < 60:
        nid += 1
        title = tl_title(nid)
        if not title:
            misses += 1
            continue
        misses = 0
        items.append({"id": str(nid), "title": title, "url": TICKETLINK_DETAIL.format(id=nid)})
    if not items and first:
        raise RuntimeError("티켓링크 공지 페이지를 읽지 못함")
    state["ticketlink_last_id"] = max([last_id] + [int(i["id"]) for i in items])
    return items, "probe"


def main_part(text, title):
    """메뉴·옆 목록에 섞인 다른 공연 날짜를 피하려고, 본문(제목이 나오는 곳부터)만 잘라냄."""
    key = re.sub(r"\s+", " ", title)[:14].strip()
    flat = ""
    if key:
        lines = text.splitlines()
        for i, line in enumerate(lines):
            if key and key in re.sub(r"\s+", " ", line):
                flat = "\n".join(lines[i:])
                break
    return flat[:6000]


# ───────────────────────── 예스24 티켓 ─────────────────────────
YES24_BASE = "http://ticket.yes24.com"
YES24_DETAIL = YES24_BASE + "/New/Notice/NoticeDetail.aspx?bid={id}"
_YES24_ID = (r"(?:[?&](?:bid|Bid|BID|nid|noticeId|NoticeId|idx|Idx|seq|no)=|"
             r"Notice\w*\(\s*['\"]?|/Notice/\w*/?)(\d{3,})")


def _sample_links(html, n=6):
    """점검용: Notice/Detail/bid가 들어간 링크 몇 개를 그대로 보여줌."""
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for a in soup.find_all(True):
        h = " ".join(x for x in (a.get("href", ""), a.get("onclick", ""), a.get("data-url", "")) if x)
        if h and re.search(r"otice|etail|bid|Bid", h):
            out.append(h[:90])
        if len(out) >= n:
            break
    title = soup.title.get_text(strip=True)[:30] if soup.title else ""
    return f"[제목:{title} 길이:{len(html)} 링크예시:{' | '.join(out) or '없음'}]"


def _yes24_parse(html, page_url):
    """목록의 '/Notice?#id=18899&Gcode=...' 링크에서 공지 번호·제목·목록 문구(오픈일 등)를 뽑음."""
    soup = BeautifulSoup(html, "html.parser")
    out, seen = [], set()
    for a in soup.find_all("a", href=True):
        m = re.search(r"[#?&]id=(\d+)", a["href"])
        if not m or "Notice" not in a["href"] or m.group(1) in seen:
            continue
        title = " ".join(a.get_text(" ").split())
        box = a.find_parent(["li", "tr", "dd", "div"]) or a
        box_text = box.get_text("\n")
        if not title:
            lines = [l.strip() for l in box_text.splitlines() if l.strip()]
            title = max(lines, key=len) if lines else ""
        if not title:
            continue
        seen.add(m.group(1))
        out.append({"id": m.group(1), "title": title, "url": urljoin(page_url, a["href"]),
                    "text": title + "\n" + box_text})
    return out


def yes24_list():
    """예스24 티켓오픈 공지 목록."""
    diag = []
    for url in ("https://ticket.yes24.com/Notice", YES24_BASE + "/New/Notice/NoticeMain.aspx"):
        try:
            r = _get(url)
            items = _yes24_parse(r.text, r.url)
            if items:
                return items, "Notice 목록"
            diag.append(f"{url.rsplit('/', 1)[-1]} 0건 {_sample_links(r.text)}")
        except Exception as e:  # noqa: BLE001
            diag.append(f"{url.rsplit('/', 1)[-1]}: {str(e)[:80]}")
    raise RuntimeError(" / ".join(diag))


def fetch_detail(item):
    """공지 상세 본문 텍스트."""
    if item.get("text"):
        return main_part(item["text"], item["title"]) or item["text"][:6000]
    text = ""
    try:
        r = _get(item["url"])
        text = main_part(page_text(r.text), item["title"])
    except Exception:  # noqa: BLE001
        pass
    if item.get("extra"):
        text = item["extra"] + "\n" + text
    return text
