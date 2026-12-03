"""VetSync 입원 대시보드 수집기.

10분마다 VetSync 입원 명단과 환자별 오늘 차트를 읽어 web/state.json에 저장하고,
같은 프로그램이 http://127.0.0.1:8765/ 로 대시보드 화면을 제공한다.
LLM을 쓰지 않는다. 지연·바이탈 판정은 화면(web/index.html)이 현재 시각 기준으로 계산한다.

사용법
  python collector.py            수집 + 화면 서버 (상시 실행)
  python collector.py --once     한 번만 수집하고 종료 (점검용)
  python collector.py --login    VetSync 로그인 창 열기 (최초 1회, 로그인이 풀렸을 때)
"""
import argparse
import base64
import datetime as dt
import hashlib
import hmac
import json
import urllib.request
import re
import sys
import threading
import time
import traceback
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE = Path(__file__).resolve().parent
WEB = BASE / "web"
DATA = BASE / "data"
PROFILE = BASE / "profile"          # 수집 전용 Chrome 프로필 (로그인 쿠키 보관)
STATE = WEB / "state.json"
EVENTS = DATA / "events.json"
YDAY = DATA / "elim_yday.json"     # 전날 차트의 배뇨·배변 기록 (하루 한 번 읽고 보관)
LOG = DATA / "collector.log"
REPORT_PW = BASE / "report_password.txt"   # 인계 사이트 비밀번호 (install.ps1이 물어서 저장)
CFG = json.loads((BASE / "config.json").read_text(encoding="utf-8"))
JS = "() => {\n" + (BASE / "vetsync_dash.js").read_text(encoding="utf-8") + "\n}"   # 함수로 감싸서 주입


class LoginRequired(Exception):
    pass


def now():
    return dt.datetime.now().astimezone()


def log(msg):
    DATA.mkdir(exist_ok=True)
    line = f"{now():%Y-%m-%d %H:%M:%S} {msg}"
    print(line, flush=True)
    try:
        if LOG.exists() and LOG.stat().st_size > 2_000_000:
            LOG.replace(LOG.with_suffix(".old.log"))
        with LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def write_json(path, obj):
    path.parent.mkdir(exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


# ---------- 화면 서버 ----------
class Handler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, *args):
        pass

    def do_POST(self):
        # 화면의 "화면 닫기" 버튼: 키오스크 Chrome(kiosk-profile)만 닫는다. 수집은 계속된다.
        if self.path.split("?")[0] != "/api/close-kiosk":
            self.send_error(404)
            return
        self.send_response(204)
        self.end_headers()
        threading.Thread(target=close_kiosk, daemon=True).start()


def close_kiosk():
    import subprocess
    time.sleep(0.5)
    kp = str(BASE / "kiosk-profile").replace("'", "''")
    cmd = ("Get-CimInstance Win32_Process -Filter \"Name = 'chrome.exe'\" | "
           f"Where-Object {{ $_.CommandLine -like '*{kp}*' }} | "
           "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", cmd], timeout=30,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        log("화면 닫기 버튼으로 키오스크 화면을 닫음")
    except Exception as e:
        log(f"화면 닫기 실패: {e}")


def serve():
    handler = partial(Handler, directory=str(WEB))
    srv = ThreadingHTTPServer((CFG["host"], CFG["port"]), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"화면 서버 http://{CFG['host']}:{CFG['port']}/")


# ---------- 분류 ----------
def classify(label):
    for key, rx in CFG["vital_rows"].items():
        if re.search(rx, label):
            return "vital", key
    if re.search(CFG["ignore_rows"], label):
        return "ignore", None
    if re.search(CFG["obs_rows"], label):
        return "obs", None
    if re.search(CFG["important_rows"], label, re.I):
        return "med", None        # 주사·투약 등: 누락을 화면 앞에 띄움
    return "care", None           # 물급여·아이스팩·라인체크 등: 상세 화면에만


def zone_of(ward):
    z = re.sub(r"-\d+$", "", ward or "").strip() or "미지정"
    return CFG.get("zone_labels", {}).get(z, z)


def species_of(hdr):
    if "고양이 /" in hdr:
        return "cat"
    if "개 /" in hdr:
        return "dog"
    return "unknown"


def weight_of(hdr, rows):
    m = re.search(r"(\d+(?:\.\d+)?)\s*kg", hdr or "")
    if m:
        return float(m.group(1))
    for r in rows:                      # 헤더에 없으면 오늘 체중 칸
        if r["label"].startswith("체중"):
            vals = [num(t) for _h, _f, t in r["cells"] if t]
            vals = [v for v in vals if v]
            if vals:
                return vals[-1]
    return None


def cpr_of(hdr):
    m = re.search(r"\b(CPR|DNR)\b", hdr)
    return m.group(1) if m else ""


# ---------- 수집 ----------
def ensure_js(page):
    if not page.evaluate("() => !!window.__vd"):
        page.evaluate(JS)


def collect(page):
    page.goto(CFG["vetsync_url"], wait_until="domcontentloaded", timeout=60_000)
    # VetSync CSP가 문자열 eval을 막아 wait_for_function을 쓸 수 없다 → evaluate로 직접 확인하며 기다린다.
    for _ in range(90):
        ready = page.evaluate(
            "() => /#\\d{9}/.test(document.querySelector('main')?.innerText || '')"
            " || !!document.querySelector('input[type=password]')")
        if ready:
            break
        page.wait_for_timeout(500)
    else:
        raise RuntimeError("VetSync 목록 화면이 45초 안에 뜨지 않음")
    page.evaluate(JS)
    if page.evaluate("() => window.__vd.isLogin()"):
        raise LoginRequired()
    roster = page.evaluate("async () => await window.__vd.roster()")
    active = [r for r in roster if not r["discharged"]]
    discharged = [r["name"] for r in roster if r["discharged"]]
    if not active:
        return [], discharged
    msg = page.evaluate("async (n) => await window.__vd.openChart(n)", active[0]["animalNo"])
    if msg != "ok":
        raise RuntimeError(f"차트 화면 진입 실패: {msg}")
    patients = []
    for r in active:
        ensure_js(page)
        d = page.evaluate("async (n) => await window.__vd.collect(n)", r["name"])
        p = {
            "name": r["name"], "animalNo": r["animalNo"], "ward": r["ward"], "zone": zone_of(r["ward"]),
            "cc": r.get("cc", ""), "dx": r.get("dx", ""),
        }
        if d.get("error"):
            p.update(error=d["error"], species="unknown", cpr="", rows=[], caution="")
            log(f"  {r['name']}: {d['error']}")
        else:
            rows = []
            for row in d["rows"]:
                kind, key = classify(row["label"])
                rows.append({"label": row["label"], "kind": kind, "key": key, "cells": row["cells"]})
            p.update(species=species_of(d["hdr"]), cpr=cpr_of(d["hdr"]), rows=rows,
                     weight=weight_of(d["hdr"], d["rows"]), caution=d.get("caution", ""))
        patients.append(p)
    attach_elim(page, patients, now())
    return patients, discharged


# ---------- 배뇨·배변 (12/24시간) ----------
def elim_hours(rows, row_rx):
    """그 항목 줄에서 '실제로 나온' 시간 칸들. 기록 글자가 있으면 나온 것으로 보되 '없음·X·안쌈'으로 시작하면 뺀다."""
    neg = re.compile(CFG["elim"]["none"])
    hours = set()
    for r in rows:
        if not re.search(row_rx, r["label"]):
            continue
        for h, _f, t in r["cells"]:
            t = (t or "").strip()
            if t and not neg.search(t):
                hours.add(h)
    return sorted(hours)


def first_entry_hour(rows):
    hs = [h for r in rows for h, f, t in r["cells"] if (t or "").strip() or "D" in f]
    return min(hs) if hs else None


def fetch_yday(page, patients, t):
    """전날 차트의 배뇨·배변 시간을 읽는다. 환자별로 하루 한 번만 읽고 data/elim_yday.json에 보관한다.
    자정~01시에 읽은 것은 늦게 입력된 기록이 있을 수 있어 01시 이후 한 번 더 읽는다."""
    yd = (t - dt.timedelta(days=1)).date().isoformat()
    cache = read_json(YDAY, {})
    if cache.get("date") != yd:
        cache = {"date": yd, "pts": {}}
    pts = cache["pts"]
    fresh = lambda e: e.get("at", "")[:13] >= f"{t:%Y-%m-%d}T01" and ("first" in e or e.get("absent"))
    need = [p for p in patients if not p.get("error") and not (p["animalNo"] in pts and fresh(pts[p["animalNo"]]))]
    if not need:
        return pts
    ensure_js(page)
    r = page.evaluate("async () => await window.__vd.toPrevDay()")
    if r.get("error"):
        log(f"전날 차트 이동 실패: {r['error']}")
        return pts
    want = f"{t.year}년 {t.month}월 {t.day}일"
    yname = f"{int(yd[:4])}년 {int(yd[5:7])}월 {int(yd[8:])}일"
    if r["date"] != yname:
        log(f"전날 차트 날짜가 다름: {r['date']} (기대 {yname}, 오늘 {want})")
        page.evaluate("async () => await window.__vd.goToday()")
        return pts
    for p in need:
        d = page.evaluate("async (n) => await window.__vd.collectHere(n)", p["name"])
        stamp = t.isoformat(timespec="seconds")
        if d.get("absent"):
            pts[p["animalNo"]] = {"absent": True, "at": stamp}
        elif d.get("error") or d.get("date") != yname:
            log(f"  {p['name']} 전날 차트: {d.get('error') or d.get('date')}")
        else:
            E = CFG["elim"]
            pts[p["animalNo"]] = {"u": elim_hours(d["rows"], E["urine"]["row"]),
                                  "f": elim_hours(d["rows"], E["feces"]["row"]),
                                  "first": first_entry_hour(d["rows"]), "at": stamp}
    page.evaluate("async () => await window.__vd.goToday()")
    write_json(YDAY, cache)
    log(f"전날({yd}) 배뇨·배변 기록 {len(need)}마리 읽음")
    return pts


def attach_elim(page, patients, t):
    """p['elim'] = {urine:{last}, feces:{last}, since}. 시각은 ISO 문자열이며 칸 시간의 정각으로 둔다.
    since = 기록을 확인한 범위의 시작 ≈ 입원 시각: 전날 차트의 첫 기록 시간(전날 입원이면 그 시각),
    오늘 입원(전날 목록에 없음)이면 오늘 첫 기록 시간."""
    try:
        Y = fetch_yday(page, patients, t)
    except Exception as e:  # noqa: BLE001 — 전날 차트를 못 읽어도 오늘 현황은 계속 보여 준다
        log("전날 차트 읽기 실패: " + "".join(traceback.format_exception_only(type(e), e)).strip())
        Y = {}
    E = CFG["elim"]
    day0 = t.replace(hour=0, minute=0, second=0, microsecond=0)
    yday0 = day0 - dt.timedelta(days=1)
    for p in patients:
        if p.get("error"):
            continue
        y = Y.get(p["animalNo"])
        if y and not y.get("absent"):
            since = yday0 + dt.timedelta(hours=y.get("first") or 0)
        elif y and y.get("absent"):
            fh = first_entry_hour(p["rows"])
            since = day0 + dt.timedelta(hours=fh) if fh is not None else t
        else:
            since = day0        # 전날 차트를 못 읽음 → 오늘 0시부터만 확인
        out = {"since": since.isoformat(timespec="minutes"), "yday": bool(y and not y.get("absent"))}
        for k, key in (("urine", "u"), ("feces", "f")):
            hs = [day0 + dt.timedelta(hours=h) for h in elim_hours(p["rows"], E[k]["row"])]
            if y and not y.get("absent"):
                hs += [yday0 + dt.timedelta(hours=h) for h in y.get(key, [])]
            hs = [h for h in hs if h <= t]
            out[k] = {"last": max(hs).isoformat(timespec="minutes") if hs else None}
        p["elim"] = out


# ---------- 변동 기록 (하단 자막) ----------
def num(text):
    m = re.search(r"-?\d+(?:\.\d+)?", re.sub(r"#\d+", "", text or ""))   # '#2 120' → 120
    return float(m.group(0)) if m else None


def vitals_map(p):
    out = {}
    for row in p.get("rows", []):
        if row["kind"] == "vital" and row["key"]:
            for h, _f, t in row["cells"]:
                if t:
                    out[(row["key"], h)] = t
    return out


def diff_events(prev, cur, t):
    ev = []
    names = {"T": "체온", "HR": "심박", "BP": "혈압", "RR": "호흡"}
    units = {"T": "℃", "HR": "", "BP": "mmHg", "RR": ""}
    pmap = {p["name"]: p for p in prev}
    for p in cur:
        old = pmap.get(p["name"])
        if old is None:
            if prev:
                ev.append({"t": t, "text": f"{p['name']} 입원 명단에 추가", "tone": "info"})
            continue
        if p.get("caution") and p.get("caution") != old.get("caution"):
            ev.append({"t": t, "text": f"{p['name']} 주의사항 변경", "tone": "warn"})
        rng = CFG["vital_ranges"].get(p.get("species"), CFG["vital_ranges"]["dog"])
        before = vitals_map(old)
        for (key, h), text in vitals_map(p).items():
            if key not in names or before.get((key, h)) == text:
                continue
            v = num(text)
            lo, hi = rng.get(key, [None, None])
            tone = "bad" if v is not None and lo is not None and (v < lo or v > hi) else "info"
            shown = f"{v:g}{units[key]}" if v is not None else text.split(" ")[0]
            arrow = " ↑" if tone == "bad" and v > hi else " ↓" if tone == "bad" else ""
            ev.append({"t": t, "text": f"{p['name']} {names[key]} {shown}{arrow} ({h}시 기록)", "tone": tone})
    curnames = {p["name"] for p in cur}
    for p in prev:
        if p["name"] not in curnames:
            ev.append({"t": t, "text": f"{p['name']} 입원 명단에서 빠짐", "tone": "info"})
    return ev


# ---------- 인계 보고서 (07·12·21시, 인계 사이트의 암호화본) ----------
# 암호 방식은 scripts\encrypt_report.ps1과 같다:
#   PBKDF2-SHA256(비밀번호, salt, iter) → 64바이트 = AES-256 키 | HMAC-SHA256 키, AES-256-CBC/PKCS7, mac = HMAC(iv || ct)
_report_cache = {}


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "inpatient-dashboard", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read()


def decrypt(enc, salt_b64, password):
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    km = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), base64.b64decode(salt_b64), int(enc["iter"]), dklen=64)
    iv, ct, mac = (base64.b64decode(enc[k]) for k in ("iv", "ct", "mac"))
    if not hmac.compare_digest(hmac.new(km[32:], iv + ct, hashlib.sha256).digest(), mac):
        raise ValueError("보고서 비밀번호가 맞지 않습니다")
    d = Cipher(algorithms.AES(km[:32]), modes.CBC(iv)).decryptor()
    pt = d.update(ct) + d.finalize()
    u = padding.PKCS7(128).unpadder()
    pt = u.update(pt) + u.finalize()
    return json.loads(pt.decode("utf-8-sig"))


def get_report(base_url, item, salt, pw):
    enc = json.loads(fetch(base_url + item["file"]))
    key = (item["file"], enc.get("mac"))
    if key not in _report_cache:
        _report_cache.clear() if len(_report_cache) > 8 else None
        _report_cache[key] = decrypt(enc, salt, pw)
    return _report_cache[key]


def norm(name):
    return re.sub(r"\s+", "", name or "")


def todos(card):
    out = []
    for t in (card or {}).get("todo") or []:
        if isinstance(t, dict):
            out.append({"t": str(t.get("t", "")), "v": str(t.get("v", ""))})
        elif t:
            out.append({"t": "", "v": str(t)})
    return out


def texts(items):
    out = []
    for x in items or []:
        if isinstance(x, dict):
            x = x.get("text") or x.get("v") or x.get("note") or ""
        if x:
            out.append(str(x))
    return out


def load_reports():
    """가장 최근 보고서(요점·근무 확인) + 최근 12시 보고서(환자별 우선도·확인사항)를 읽는다. 해석하지 않고 옮기기만 한다."""
    url = CFG.get("report_index_url")
    if not url:
        return None, {}
    if not REPORT_PW.exists():
        return {"ok": False, "error": "보고서 비밀번호 파일(report_password.txt)이 없습니다"}, {}
    pw = REPORT_PW.read_text(encoding="utf-8-sig").strip()
    idx = json.loads(fetch(url))
    base_url = url.rsplit("/", 1)[0] + "/"
    items = sorted(idx.get("reports", []), key=lambda r: (r["date"], int(r["slot"])), reverse=True)
    today = now().date()
    recent = [r for r in items if (today - dt.date.fromisoformat(r["date"])).days <= 1]
    if not recent:
        return {"ok": False, "error": "어제·오늘 보고서가 없습니다"}, {}
    latest_item = recent[0]
    noon_item = next((r for r in recent if r["slot"] == "12"), None)
    latest = get_report(base_url, latest_item, idx["salt"], pw)
    noon = latest if noon_item is latest_item else (get_report(base_url, noon_item, idx["salt"], pw) if noon_item else None)

    per = {}

    def put(name, animal_no, info):
        old = per.get(norm(name)) or {}
        merged = {**old, **{k: v for k, v in info.items() if v not in (None, "", [])}}
        per[norm(name)] = merged
        if animal_no:
            per[animal_no] = merged

    if noon:
        for p in noon.get("patients", []):
            m = re.search(r"동물번호\s*(\d{9})", p.get("meta", ""))
            card = p.get("card") or {}
            put(p.get("name"), m.group(1) if m else None, {
                "priority": p.get("priority"), "text": p.get("snapshot", ""), "todo": todos(card),
                "conditional": texts(card.get("conditional")), "src": "12", "at": noon.get("generatedAt"),
                # 혈검 표와 주요 변화(예: Creatinine 1.8→4.1) — 화면 하단 줄에서 돌아가며 표시
                "labs": card.get("labs") if isinstance(card.get("labs"), dict) and card["labs"].get("rows") else None,
                "moves": [m for m in card.get("moves") or [] if isinstance(m, dict)]})
    if latest is not noon:
        slot = latest.get("reportSlot", latest_item["slot"])
        for e in latest.get("events", []) + latest.get("newAdmissions", []):
            card = e.get("card") or {}
            put(e.get("name"), None, {
                "priority": e.get("priority"), "text": e.get("summary") or e.get("reason") or "",
                "todo": todos(card), "src": slot, "at": latest.get("generatedAt"),
                **({"conditional": texts(card.get("conditional"))} if card.get("conditional") else {})})
        for q in latest.get("quiet", []):
            put(q.get("name"), None, {"note": q.get("note", ""), "noteSrc": slot})

    checks = latest.get("morning") or latest.get("tonight") or []
    layer = {
        "ok": True, "slot": latest.get("reportSlot", latest_item["slot"]), "date": latest.get("reportDate", latest_item["date"]),
        "generatedAt": latest.get("generatedAt"), "title": latest.get("title", ""),
        "headline": texts(latest.get("headline")),
        "checksTitle": "아침 근무 확인" if latest.get("morning") else "야간 확인" if latest.get("tonight") else "",
        "checks": texts(checks),
        "noonAt": noon.get("generatedAt") if noon else None,
    }
    return layer, per


def attach_reports(patients):
    try:
        layer, per = load_reports()
    except Exception as e:  # noqa: BLE001 — 보고서가 없어도 실시간 화면은 계속 돈다
        log("보고서 불러오기 실패: " + "".join(traceback.format_exception_only(type(e), e)).strip())
        return {"ok": False, "error": f"보고서 불러오기 실패: {type(e).__name__}"}
    for p in patients:
        p["report"] = per.get(p.get("animalNo")) or per.get(norm(p["name"]))
    return layer


# ---------- 주기 실행 ----------
def client_config():
    keys = ["grace_min", "lookback_hours", "stale_vital_hours", "vital_ranges", "critical_priorities", "large_dog_kg", "elim", "screen_inset", "vital_alert", "injection"]
    return {k: CFG[k] for k in keys if k in CFG}


def inj_windows(day):
    """주사처치 시간대 (그날 날짜의 시작·끝 datetime 목록)"""
    out = []
    for a, b in (CFG.get("injection") or {}).get("windows", []):
        s = dt.datetime.combine(day, dt.time.fromisoformat(a)).astimezone()
        e = dt.datetime.combine(day, dt.time.fromisoformat(b)).astimezone()
        out.append((s, e))
    return out


def next_run_at(t):
    """다음 수집 시각: 주사처치 시간대에는 injection.interval_min분, 평소에는 interval_min분.
    다음 수집 전에 주사처치 시간이 시작되면 그 시각(+30초)에 바로 수집한다."""
    wins = inj_windows(t.date()) + inj_windows(t.date() + dt.timedelta(days=1))
    inj = any(s <= t < e for s, e in wins)
    nxt = t + dt.timedelta(minutes=(CFG.get("injection") or {}).get("interval_min", 3) if inj else CFG["interval_min"])
    for s, _ in wins:
        start = s + dt.timedelta(seconds=30)
        if t < start < nxt:
            nxt = start
    return nxt


def lag_summary(patients, t):
    """지연 기준(grace_min)을 실제 자료로 정하기 위한 기록: 예정 칸이 지났는데 미완료인 항목 수를 경과시간별로 센다."""
    nm = t.hour * 60 + t.minute
    buckets = {"0-30분": 0, "30-60분": 0, "60-90분": 0, "90-120분": 0, "2-6시간": 0}
    for p in patients:
        for r in p.get("rows", []):
            if r["kind"] != "med":
                continue
            for h, f, txt in r["cells"]:
                d = nm - h * 60
                if ("M" not in f and not txt) or "D" in f or d < 0 or d > 360:   # 메모만 있는 칸은 예정·미완료 (화면과 같은 기준)
                    continue
                k = "0-30분" if d < 30 else "30-60분" if d < 60 else "60-90분" if d < 90 else "90-120분" if d < 120 else "2-6시간"
                buckets[k] += 1
    return " ".join(f"{k} {v}" for k, v in buckets.items())


def run_cycle(page, prev_state):
    started = now()
    base = {
        "intervalMin": CFG["interval_min"],
        "config": client_config(),
    }
    try:
        patients, discharged = collect(page)
        report = attach_reports(patients)
        events = read_json(EVENTS, [])
        if prev_state.get("ok") and prev_state.get("chartDate") == f"{started:%Y-%m-%d}":
            events += diff_events(prev_state.get("patients", []), patients, f"{started:%H:%M}")
        events = events[-CFG["events_keep"]:]
        write_json(EVENTS, events)
        state = {**base, "ok": True, "loginRequired": False, "error": None,
                 "generatedAt": started.isoformat(timespec="seconds"),
                 "chartDate": f"{started:%Y-%m-%d}", "patients": patients,
                 "discharged": discharged, "events": events, "report": report}
        log(f"수집 완료 {len(patients)}마리 ({(now() - started).seconds}초) · 주사·투약 미완료 경과시간 {lag_summary(patients, started)}")
    except LoginRequired:
        log("VetSync 로그인 필요")
        state = {**prev_state, **base, "ok": False, "loginRequired": True,
                 "error": "VetSync 로그인이 풀렸습니다", "failedAt": started.isoformat(timespec="seconds")}
    except Exception as e:  # noqa: BLE001 — 수집이 실패해도 화면은 마지막 자료와 경고를 보여 준다
        log("수집 실패: " + "".join(traceback.format_exception_only(type(e), e)).strip())
        state = {**prev_state, **base, "ok": False, "loginRequired": False,
                 "error": f"수집 실패: {type(e).__name__}", "failedAt": started.isoformat(timespec="seconds")}
    nxt = next_run_at(started)
    state["nextRunAt"] = nxt.isoformat(timespec="seconds")
    state["intervalMin"] = max(1, round((nxt - started).total_seconds() / 60))
    write_json(STATE, state)
    return state


def launch(p, headless):
    return p.chromium.launch_persistent_context(
        str(PROFILE), channel=CFG["browser_channel"], headless=headless,
        viewport={"width": 1500, "height": 950}, locale="ko-KR", timezone_id="Asia/Seoul",
    )


SELF_FILES = [BASE / "collector.py", BASE / "vetsync_dash.js", BASE / "config.json"]


def _mtimes():
    return [f.stat().st_mtime if f.exists() else 0 for f in SELF_FILES]


_START_MTIMES = _mtimes()


def wait_or_updated(seconds):
    """수집 사이에 기다리면서, 프로그램 파일(collector.py 등)이 새로 덮어써졌는지 20초마다 확인한다.
    바뀌었으면 True → 수집기가 끝나고 start.ps1 감시가 새 파일로 다시 띄운다 (업데이트 = 파일 덮어쓰기만)."""
    end = time.time() + seconds
    while time.time() < end:
        time.sleep(min(20, max(0, end - time.time())))
        if _mtimes() != _START_MTIMES:
            time.sleep(5)   # 여러 파일을 덮어쓰는 중일 수 있어 잠깐 더 기다림
            return True
    return False


ROSTER_READY = ("() => !location.pathname.startsWith('/login')"
                " && /#\\d{9}/.test(document.querySelector('main')?.innerText || '')")


def login_check(p):
    """창 없이 다시 열어서 로그인이 남아 있는지 확인한다."""
    ctx = launch(p, headless=True)
    try:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(CFG["vetsync_url"], wait_until="domcontentloaded", timeout=60_000)
        for _ in range(40):
            if page.evaluate(ROSTER_READY):
                return True
            if page.evaluate("() => !!document.querySelector('input[type=password]')"):
                return False
            page.wait_for_timeout(500)
        return False
    finally:
        ctx.close()


def login_mode():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        ctx = launch(p, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(CFG["vetsync_url"])
        print("열린 Chrome 창에서 VetSync에 로그인해 주세요. 입원 목록이 뜨면 창이 저절로 닫힙니다.")
        ok = False
        for _ in range(600):                      # 최대 20분
            try:
                if page.is_closed():
                    break
                if page.evaluate(ROSTER_READY):
                    ok = True
                    page.wait_for_timeout(3000)   # 쿠키·저장소 기록 시간
                    break
            except Exception:  # noqa: BLE001 — 로그인 중 화면 전환
                pass
            time.sleep(2)
        try:
            ctx.close()
        except Exception:  # noqa: BLE001 — 사용자가 창을 닫아 이미 종료된 경우
            pass
        if not ok:
            print("입원 목록 화면을 확인하지 못했습니다. 다시 실행해 주세요.")
            log("로그인 모드: 목록 화면 확인 못 함")
            sys.exit(2)
        kept = login_check(p)
    msg = "로그인 저장 확인됨" if kept else "로그인은 됐지만 창을 닫자 풀렸습니다 — 로그인 화면의 '로그인 유지'를 켜고 다시 실행해 주세요"
    print(msg)
    log("로그인 모드: " + msg)
    sys.exit(0 if kept else 3)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--login", action="store_true")
    args = ap.parse_args()
    DATA.mkdir(exist_ok=True)
    if args.login:
        login_mode()
        return
    from playwright.sync_api import sync_playwright
    if not args.once:
        serve()
    state = read_json(STATE, {})
    with sync_playwright() as p:
        ctx = launch(p, headless=CFG["headless"])
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        while True:
            if page.is_closed():
                page = ctx.new_page()
            state = run_cycle(page, state)
            if args.once:
                break
            nxt = dt.datetime.fromisoformat(state["nextRunAt"])
            if wait_or_updated(max(30, (nxt - now()).total_seconds())):
                log("프로그램 파일이 바뀌어 수집기를 다시 시작합니다 (start.ps1 감시가 2분 안에 새로 띄움)")
                break
        ctx.close()
    sys.exit(0 if state.get("ok") else 1)


if __name__ == "__main__":
    main()
