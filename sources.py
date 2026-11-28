"""예매처별 티켓오픈 공지 수집.

각 예매처는 사이트 구조가 바뀔 수 있어서, 방법을 여러 개 준비해 두고
앞의 방법이 실패하면 다음 방법을 시도합니다.
"""
import json
import re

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


def _links(html, pattern, base):
    """HTML에서 pattern(정규식, 그룹1=ID)에 맞는 링크와 제목을 뽑음."""
    soup = BeautifulSoup(html, "html.parser")
    out = {}
    for a in soup.find_all("a"):
        href = a.get("href", "") + " " + a.get("onclick", "")
        m = re.search(pattern, href)
        if not m:
            continue
        title = " ".join(a.get_text(" ").split())
        nid = m.group(1)
        if nid not in out or len(title) > len(out[nid]):
            out[nid] = title
    return [{"id": k, "title": v, "url": base.format(id=k)} for k, v in out.items()]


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
    # 방법 1: 새 사이트(NOL 티켓) 오픈공지 API
    try:
        r = _get("https://tickets.interpark.com/contents/api/open-notice/notice-list",
                 params={"goodsGenre": "ALL", "goodsRegion": "ALL", "offset": 0,
                         "pageSize": 60, "sorting": "OPEN_ASC"},
                 headers={"Accept": "application/json",
                          "Referer": "https://tickets.interpark.com/contents/notice"})
        items = []
        for d in _walk_json(r.json()):
            nid = d.get("noticeId") or d.get("noticeNo") or d.get("id")
            title = d.get("title") or d.get("goodsName") or d.get("noticeTitle")
            if nid and title:
                items.append({"id": str(nid), "title": title,
                              "url": INTERPARK_NEW_DETAIL.format(id=nid),
                              # 목록 API 자체에 오픈일·장소가 들어있는 경우가 많아 같이 보관
                              "extra": json.dumps(d, ensure_ascii=False)})
        if items:
            return items, "new-api"
    except Exception as e:  # noqa: BLE001
        last = f"new-api 실패: {e}"
    else:
        last = "new-api 결과 0건"

    # 방법 2: 예전 웹진 공지 목록
    try:
        r = _get("https://ticket.interpark.com/webzine/paper/TPNoticeList_iFrame.asp",
                 params={"bbsno": 34, "pageno": 1, "KindOfGoods": "", "Genre": "",
                         "sort": "WriteDate", "stext": ""},
                 headers={"Referer": "https://ticket.interpark.com/webzine/paper/TPNoticeList.asp"})
        items = _links(r.text, r"[?&]no=(\d+)", INTERPARK_OLD_DETAIL)
        if items:
            return items, "old-webzine"
    except Exception as e:  # noqa: BLE001
        last += f" / old-webzine 실패: {e}"
    raise RuntimeError(last)


# ───────────────────────── 멜론티켓 ─────────────────────────
MELON_DETAIL = "https://ticket.melon.com/csoon/detail.htm?csoonId={id}"


def melon_list():
    errors = []
    # 방법 1: 목록을 불러오는 ajax
    try:
        r = S.post("https://ticket.melon.com/csoon/ajax/listTicketOpen.htm",
                   data={"orderType": "2", "pageIndex": "1", "schGcode": "GENRE_ALL",
                         "schText": "", "schDt": ""},
                   headers={"Referer": "https://ticket.melon.com/csoon/index.htm",
                            "X-Requested-With": "XMLHttpRequest"}, timeout=20)
        r.raise_for_status()
        items = _links(r.text, r"csoonId=(\d+)", MELON_DETAIL)
        if items:
            return items, "ajax"
    except Exception as e:  # noqa: BLE001
        errors.append(f"ajax 실패: {e}")
    # 방법 2: 목록 페이지 HTML
    try:
        r = _get("https://ticket.melon.com/csoon/index.htm")
        items = _links(r.text, r"csoonId=(\d+)", MELON_DETAIL)
        if items:
            return items, "index"
        errors.append("index 결과 0건")
    except Exception as e:  # noqa: BLE001
        errors.append(f"index 실패: {e}")
    raise RuntimeError(" / ".join(errors))


# ───────────────────────── 티켓링크 ─────────────────────────
TICKETLINK_DETAIL = "https://www.ticketlink.co.kr/help/notice/{id}"


def ticketlink_list(state):
    errors = []
    # 방법 1: 공지 목록 페이지
    try:
        r = _get("https://www.ticketlink.co.kr/help/notice")
        items = _links(r.text, r"/help/notice/(\d+)", TICKETLINK_DETAIL)
        if items:
            return items, "list"
        errors.append("list 결과 0건")
    except Exception as e:  # noqa: BLE001
        errors.append(f"list 실패: {e}")

    # 방법 2: 공지 번호가 순서대로 붙으므로, 마지막으로 본 번호 다음부터 확인
    last_id = int(state.get("ticketlink_last_id") or 0)
    if not last_id:
        errors.append("ticketlink_last_id 없음 (README 참고)")
        raise RuntimeError(" / ".join(errors))
    items, misses = [], 0
    nid = last_id
    while misses < 8 and len(items) < 30:
        nid += 1
        try:
            r = _get(TICKETLINK_DETAIL.format(id=nid))
            soup = BeautifulSoup(r.text, "html.parser")
            text = page_text(r.text)
            m = re.search(r"제목\s*\n\s*(.+)", text)
            title = m.group(1).strip() if m else ""
            if not title:
                misses += 1
                continue
            misses = 0
            items.append({"id": str(nid), "title": title, "url": TICKETLINK_DETAIL.format(id=nid)})
        except Exception:  # noqa: BLE001
            misses += 1
    return items, "probe"


def fetch_detail(item):
    """공지 상세 본문 텍스트."""
    text = ""
    try:
        r = _get(item["url"])
        text = page_text(r.text)
    except Exception:  # noqa: BLE001
        pass
    if item.get("extra"):
        text = item["extra"] + "\n" + text
    return text
