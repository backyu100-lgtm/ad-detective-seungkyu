"""수집 기록 저장소 (data/ads.json) — 처음 본 날 / 마지막 본 날을 쌓아서 게재 기간을 계산."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import vault

PATH = Path("data/ads.json")          # 비밀번호 미설정 시
ENC_PATH = Path("data/ads.enc.json")   # 비밀번호 설정 시 (암호화)
KEEP_FROM_SCRAPE = ["page_id", "page_name", "start_date", "end_date", "is_active", "platforms",
                    "collation_count", "collation_id", "body", "title", "cta", "link_url",
                    "display_format", "ad_url", "link_caption"]
RANK = {"watch": 3, "brand": 2, "sweep": 1}
STALE_DAYS = 3   # 키워드 발굴 광고가 며칠 안 보이면 종료로 추정


def load() -> dict:
    pw = vault.password()
    if pw and ENC_PATH.exists():
        return vault.decrypt(ENC_PATH.read_text(encoding="utf-8"), pw)
    if PATH.exists():
        return json.loads(PATH.read_text(encoding="utf-8"))
    return {}


def save(db: dict):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    pw = vault.password()
    if pw:
        ENC_PATH.write_text(vault.encrypt(db, pw), encoding="utf-8")
        PATH.unlink(missing_ok=True)       # 평문 기록은 지움
    else:
        PATH.write_text(json.dumps(db, ensure_ascii=False, indent=1), encoding="utf-8")


def event(rec: dict, d: str | None, e: str, est: bool = False):
    """게재 히스토리 기록: start / end / resume. est=True 는 '추정'(키워드 발굴에서 안 보여서 종료로 본 경우)."""
    h = rec.setdefault("history", [])
    if h and h[-1]["e"] == e:
        return
    x = {"d": d or rec.get("last_seen") or rec.get("first_seen"), "e": e}
    if est:
        x["est"] = True
    h.append(x)


def init_history(rec: dict):
    """히스토리 기능 이전에 모은 기록은 시작(+종료)만으로 채워둔다."""
    if rec.get("history"):
        return
    event(rec, rec.get("start_date") or rec.get("first_seen"), "start")
    if not rec.get("is_active"):
        event(rec, rec.get("end_date") or rec.get("last_seen"), "end", est=rec.get("source") == "sweep")


def merge(db: dict, brand: str, ads: list[dict], today: str) -> list[dict]:
    """오늘 수집 결과를 합친다. 반환값 = 오늘 처음 발견한 광고 목록."""
    new = []
    seen_ids = set()
    for ad in ads:
        seen_ids.add(ad["id"])
        rec = db.get(ad["id"])
        if rec is None:
            rec = {"id": ad["id"], "first_seen": today, "files": [], "analysis": None,
                   "keywords": [], "brand": ad["brand"], "source": ad["source"]}
            db[ad["id"]] = rec
            new.append(rec)
            event(rec, ad.get("start_date") or today, "start")
            was_active = True
        else:
            init_history(rec)
            was_active = bool(rec.get("is_active"))
        # 감시 브랜드(watch)로 잡힌 적 있으면 그 이름이 우선
        if RANK.get(ad["source"], 0) >= RANK.get(rec.get("source"), 0):
            rec["brand"], rec["source"] = ad["brand"], ad["source"]
        rec["partner"], rec["accounts"] = ad.get("partner"), ad.get("accounts") or []
        rec["is_ja"], rec["has_text"] = ad.get("is_ja"), ad.get("has_text")
        if ad.get("keyword") and ad["keyword"] not in rec.setdefault("keywords", []):
            rec["keywords"].append(ad["keyword"])
        rec["_media"] = ad["media"]              # 오늘 받은 새 링크(만료 전), 저장 전 제거
        for k in KEEP_FROM_SCRAPE:
            if ad.get(k) not in (None, "", []):
                rec[k] = ad[k]
        now_active = bool(ad["is_active"])
        h = rec.get("history") or []
        if now_active and not was_active:
            if h and h[-1]["e"] == "end" and h[-1].get("est"):
                h.pop()                  # 검색에서 잠깐 안 보였던 것 → 계속 게재 중이었던 걸로
            else:
                event(rec, today, "resume")
        elif was_active and not now_active:
            event(rec, ad.get("end_date") or today, "end")
        rec["is_active"] = now_active
        rec["last_seen"] = today

    # 감시 브랜드: 수집이 정상(1건 이상)일 때, 오늘 안 보인 광고 → 종료 처리
    if ads and brand is not None:
        for rec in db.values():
            if rec.get("source") in ("watch", "brand") and rec.get("brand") == brand \
                    and rec["id"] not in seen_ids and rec.get("is_active"):
                rec["is_active"] = False
                rec["end_date"] = rec.get("last_seen")
                init_history(rec)
                event(rec, rec["end_date"], "end")
    return new


def expire_stale(db: dict, today: str):
    """키워드 발굴 광고는 검색 순위에서 밀려 안 보일 수 있으므로 며칠 연속 안 보이면 종료로 추정."""
    for rec in db.values():
        if rec.get("source") == "sweep" and rec.get("is_active") and rec.get("last_seen"):
            if (date.fromisoformat(today) - date.fromisoformat(rec["last_seen"])).days >= STALE_DAYS:
                rec["is_active"] = False
                rec["end_date"] = rec["last_seen"]
                init_history(rec)
                event(rec, rec["end_date"], "end", est=True)


def save_clean(db: dict):
    for rec in db.values():
        rec.pop("_media", None)
    save(db)


def run_days(rec: dict, today: str) -> int:
    start = rec.get("start_date") or rec.get("first_seen")
    end = today if rec.get("is_active") else (rec.get("end_date") or rec.get("last_seen") or today)
    try:
        return (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    except Exception:
        return 0


def active_days(rec: dict, today: str) -> int:
    """껐다 켠 기간을 뺀 실제 게재 일수 (히스토리 기준)."""
    h = rec.get("history") or []
    if not h:
        return run_days(rec, today)
    total, on = 0, None
    for x in h:
        try:
            d = date.fromisoformat(x["d"])
        except Exception:
            continue
        if x["e"] in ("start", "resume") and on is None:
            on = d
        elif x["e"] == "end" and on is not None:
            total += (d - on).days + 1
            on = None
    if on is not None:
        total += (date.fromisoformat(today) - on).days + 1
    return max(total, 0)
