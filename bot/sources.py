"""예매처별 티켓오픈 공지 수집.

각 예매처는 사이트 구조가 바뀔 수 있어서, 방법을 여러 개 준비해 두고
앞의 방법이 실패하면 다음 방법을 시도합니다.
"""
import json
import re
import time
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
    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    return soup.get_text("\n")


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


def interpark_list():
    diag = []
    # 방법 1: 새 사이트(NOL 티켓) 오픈공지 API — 후보 주소를 차례로 시도
    candidates = [
        ("https://tickets.interpark.com/contents/api/open-notice/notice-list",
         {"goodsGenre": "ALL", "goodsRegion": "ALL", "offset": 0, "pageSize": 60, "sorting": "OPEN_ASC"}),
        ("https://tickets.interpark.com/contents/api/open-notice/notice-list",
         {"goodsGenre": "ALL", "goodsRegion": "ALL", "offset": 0, "pageSize": 60, "sorting": "REG_DESC"}),
        ("https://api-ticketfront.interpark.com/v1/notice/open",
         {"page": 1, "pageSize": 60}),
    ]
    for url, params in candidates:
        try:
            r = S.get(url, params=params, timeout=20,
                      headers={"Accept": "application/json",
                               "Referer": "https://tickets.interpark.com/contents/notice"})
            body = r.text[:200].replace("\n", " ")
            if not r.ok:
                diag.append(f"{r.status_code} {url.split('/')[-1]}")
                continue
            items = []
            for d in _walk_json(r.json()):
                nid = d.get("noticeId") or d.get("noticeNo") or d.get("goodsCode") or d.get("id")
                title = d.get("title") or d.get("goodsName") or d.get("noticeTitle")
                if nid and title and isinstance(title, str):
                    items.append({"id": str(nid), "title": title,
                                  "url": INTERPARK_NEW_DETAIL.format(id=nid),
                                  "extra": json.dumps(d, ensure_ascii=False)})
            if items:
                return items, "new-api"
            diag.append(f"0건, 응답 앞부분: {body}")
        except Exception as e:  # noqa: BLE001
            diag.append(f"{type(e).__name__}: {str(e)[:120]}")

    # 방법 2: 예전 웹진 오픈공지 (제목에 '오픈'이 있는 것만, 1~3쪽)
    try:
        items, ids = [], set()
        for page in (1, 2, 3):
            r = _get("https://ticket.interpark.com/webzine/paper/TPNoticeList_iFrame.asp",
                     params={"bbsno": 34, "pageno": page, "KindOfGoods": "", "Genre": "",
                             "sort": "WriteDate", "stext": ""},
                     headers={"Referer": "https://ticket.interpark.com/webzine/paper/TPNoticeList.asp"})
            for i in _links(r.text, r"[?&]no=(\d+)", INTERPARK_OLD_DETAIL, page_url=r.url):
                if "오픈" in i["title"] and i["id"] not in ids:
                    ids.add(i["id"]); items.append(i)
        if items:
            return items, "old-webzine | new-api: " + " / ".join(diag)
        diag.append("old-webzine 오픈공지 0건")
    except Exception as e:  # noqa: BLE001
        diag.append(f"old-webzine 실패: {e}")
    raise RuntimeError(" / ".join(diag))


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
    errors = []
    # 방법 1: 목록을 불러오는 ajax
    try:
        r = S.post("https://ticket.melon.com/csoon/ajax/listTicketOpen.htm",
                   data={"orderType": "2", "pageIndex": "1", "schGcode": "GENRE_ALL",
                         "schText": "", "schDt": ""},
                   headers={"Referer": "https://ticket.melon.com/csoon/index.htm",
                            "X-Requested-With": "XMLHttpRequest"}, timeout=20)
        r.raise_for_status()
        items = _links(r.text, r"csoonId=(\d+)", MELON_DETAIL, page_url="https://ticket.melon.com/csoon/index.htm")
        if items:
            return items, "ajax"
    except Exception as e:  # noqa: BLE001
        errors.append(f"ajax 실패: {e}")
    # 방법 2: 목록 페이지 HTML
    try:
        r = _get("https://ticket.melon.com/csoon/index.htm")
        items = _links(r.text, r"csoonId=(\d+)", MELON_DETAIL, page_url="https://ticket.melon.com/csoon/index.htm")
        if items:
            return items, "index"
        errors.append("index 결과 0건")
    except Exception as e:  # noqa: BLE001
        errors.append(f"index 실패: {e}")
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


def ticketlink_list(state):
    # 공지 번호가 순서대로 붙으므로, 마지막으로 본 번호 다음부터 확인
    last_id = int(state.get("ticketlink_last_id") or 0)
    first = not last_id
    if first:
        last_id = tl_find_latest()
        start = last_id - 40   # 처음엔 최근 공지 40개 정도를 같이 봄
    else:
        start = last_id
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


def fetch_detail(item):
    """공지 상세 본문 텍스트."""
    text = ""
    try:
        r = _get(item["url"])
        text = main_part(page_text(r.text), item["title"])
    except Exception:  # noqa: BLE001
        pass
    if item.get("extra"):
        text = item["extra"] + "\n" + text
    return text
