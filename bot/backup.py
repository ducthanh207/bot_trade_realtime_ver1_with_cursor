# -*- coding: utf-8 -*-
"""
[2026-12-30] Sao lưu toàn bộ nội dung + lệnh paper / trade thật dạng CSV nén (ZIP) để lưu trữ nhẹ.

- Chỉ ĐỌC các file dữ liệu hiện có (paper_state.json, data/disk_paper.json, data/live/state.json, data/strategies/*.md),
  không đụng vào bot đang chạy, không ghi vào các file đó.
- Mỗi bản sao lưu = 1 file data/backups/backup_<ngày-giờ GMT+7>_<lý do>.zip gồm:
    CSV  : lệnh đã đóng + lệnh đang mở + tổng quan của Paper 1–5, của các pp thêm từ Chiến lược (mọi cặp), của trade thật
    chien_luoc/*.md : các đĩa chiến lược đã nạp
    raw/ : bản sao nguyên văn các file JSON (để khôi phục đầy đủ khi cần)
  KHÔNG chứa API key / token (không sao lưu live/config.json).
- Tự động: (1) mỗi lần bot khởi động (= sau mỗi lần cập nhật / deploy), (2) khi có lệnh mới / lệnh đóng / đổi chiến lược
  (kiểm tra mỗi 60 giây, cách nhau tối thiểu MIN_GAP_SEC), (3) bấm "Sao lưu ngay" trên tab Sao lưu.
- Giữ tối đa KEEP_AUTO bản tự động (bản thủ công KEEP_MANUAL).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import threading
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from config import settings

ROOT = Path(__file__).resolve().parents[1]
BACKUP_DIR = ROOT / "data" / "backups"
PAPER_STATE = ROOT / "paper_state.json"
DISK_PAPER = ROOT / "data" / "disk_paper.json"
PAPER_PAIRS = ROOT / "data" / "paper_pairs.json"  # cặp coin thêm của Paper 1–5 (lệnh đã đóng nằm trong paper_state.json, có cột symbol)
STRATEGY_DIR = ROOT / "data" / "strategies"
LIVE_STATE = None  # đặt lại khi cần (test); mặc định lấy từ live.secrets_box.DATA_DIR / state.json

CHECK_SEC = 60
MIN_GAP_SEC = 600
KEEP_AUTO = 60
KEEP_MANUAL = 200
NAME_RE = re.compile(r"^backup_\d{8}-\d{6}_[a-z0-9-]+\.zip$")
_PREFERRED = ["paper", "disk", "symbol", "side", "entry_time", "entry_price", "exit_time", "exit_price", "size", "margin",
              "profit", "fee_in", "exit_reason", "capital_before", "capital_after", "entry_rsi"]

_lock = threading.RLock()
_last = {"fp": None, "t": 0.0}


def _tz():
    return getattr(settings, "GMT7", timezone.utc)


def _live_state_path() -> Path:
    if LIVE_STATE is not None:
        return Path(LIVE_STATE)
    from live.secrets_box import DATA_DIR
    return Path(DATA_DIR) / "state.json"


def _read_json(p: Path):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _cell(v):
    if v is None:
        return ""
    if isinstance(v, (dict, list, tuple)):
        return json.dumps(v, ensure_ascii=False, default=str, separators=(",", ":"))
    if isinstance(v, float):
        return repr(round(v, 10))
    return v


def _csv_bytes(rows: list[dict], first: list[str] | None = None) -> bytes:
    cols = []
    for k in (first or []) + _PREFERRED:
        if any(k in r for r in rows) and k not in cols:
            cols.append(k)
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(cols)
    for r in rows:
        w.writerow([_cell(r.get(c)) for c in cols])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")  # BOM để Excel đọc đúng tiếng Việt


def _trade_row(tag: dict, t: dict) -> dict:
    row = dict(tag)
    row.update({k: v for k, v in (t or {}).items()})
    return row


def collect() -> dict:
    """Gom dữ liệu → {tên_file_trong_zip: bytes}. Không ghi gì ra đĩa."""
    files: dict[str, bytes] = {}
    stats = {}

    # ---- Paper 1–5
    ps = _read_json(PAPER_STATE) or {}
    closed, opened, overview = [], [], []
    for n in range(1, 6):
        k = "paper" if n == 1 else f"paper{n}"
        if f"{k}_balance" not in ps and f"{k}_trades" not in ps:
            continue
        tag = {"paper": f"Paper {n}"}
        trades = ps.get(f"{k}_trades") or []
        closed += [_trade_row(tag, t) for t in trades]
        if ps.get(f"{k}_open_trade"):
            opened.append(_trade_row(tag, ps[f"{k}_open_trade"]))
        overview.append({
            "paper": f"Paper {n}", "status": ps.get(f"{k}_status"), "initial_capital": ps.get(f"{k}_initial_capital"),
            "balance": ps.get(f"{k}_balance"), "leverage": ps.get(f"{k}_leverage"), "wallet_pct": ps.get(f"{k}_wallet_pct"),
            "started_at": ps.get(f"{k}_started_at"), "n_trades": len(trades), "n_open": 1 if ps.get(f"{k}_open_trade") else 0,
            "pnl": round(sum(float(t.get("profit") or 0) for t in trades), 6),
        })
    pp = _read_json(PAPER_PAIRS) or {}
    for sid, st in (pp.get("slots") or {}).items():  # lệnh ĐANG MỞ của các cặp thêm
        for sym, pr in (st.get("pairs") or {}).items():
            if pr.get("open_trade"):
                opened.append(_trade_row({"paper": f"Paper {sid}"}, pr["open_trade"]) | {"symbol": sym})
    if overview:
        files["paper_1_5/lenh_da_dong.csv"] = _csv_bytes(closed, ["paper"])
        files["paper_1_5/lenh_dang_mo.csv"] = _csv_bytes(opened, ["paper"])
        files["paper_1_5/tong_quan.csv"] = _csv_bytes(overview)
        stats["paper_1_5"] = len(closed)
    if PAPER_STATE.exists():
        files["raw/paper_state.json"] = PAPER_STATE.read_bytes()
    if PAPER_PAIRS.exists():
        files["raw/paper_pairs.json"] = PAPER_PAIRS.read_bytes()

    # ---- pp từ Chiến lược (cả định dạng cũ 1 cặp và mới nhiều cặp)
    dp = _read_json(DISK_PAPER)
    if dp:
        closed, opened, overview = [], [], []
        for did, s in (dp.get("slots") or {}).items():
            pairs = s.get("pairs")
            if pairs is None:  # định dạng cũ: dữ liệu phẳng, 1 cặp
                pairs = {s.get("symbol") or "?": s}
            for sym, p in pairs.items():
                tag = {"disk": did, "symbol": sym}
                tr = p.get("trades") or []
                closed += [_trade_row(tag, t) | {"symbol": sym} for t in tr]
                if p.get("open_trade"):
                    opened.append(_trade_row(tag, p["open_trade"]) | {"symbol": sym})
                overview.append({
                    "disk": did, "symbol": sym, "status": s.get("status"), "pair_status": p.get("status"),
                    "initial_capital": s.get("initial_capital"), "balance": s.get("balance"), "leverage": s.get("leverage"),
                    "wallet_pct": s.get("wallet_pct"), "in_paper": s.get("in_paper"), "n_trades": len(tr),
                    "n_open": 1 if p.get("open_trade") else 0, "pnl": round(sum(float(t.get("profit") or 0) for t in tr), 6),
                })
        files["pp_chien_luoc/lenh_da_dong.csv"] = _csv_bytes(closed, ["disk", "symbol"])
        files["pp_chien_luoc/lenh_dang_mo.csv"] = _csv_bytes(opened, ["disk", "symbol"])
        files["pp_chien_luoc/tong_quan.csv"] = _csv_bytes(overview)
        files["raw/disk_paper.json"] = DISK_PAPER.read_bytes()
        stats["pp_chien_luoc"] = len(closed)

    # ---- trade thật (chỉ state.json: lệnh + vốn; KHÔNG sao lưu config.json chứa khoá API)
    ls = _read_json(_live_state_path())
    if ls:
        closed, opened = [], []
        for bid, b in (ls.get("bots") or {}).items():
            tag = {"bot": bid}
            closed += [_trade_row(tag, t) for t in (b.get("trades") or [])]
            if b.get("open_trade"):
                opened.append(_trade_row(tag, b["open_trade"]))
        if closed or opened:
            files["trade_that/lenh_da_dong.csv"] = _csv_bytes(closed, ["bot"])
            files["trade_that/lenh_dang_mo.csv"] = _csv_bytes(opened, ["bot"])
        files["raw/live_state.json"] = _live_state_path().read_bytes()
        stats["trade_that"] = len(closed)

    # ---- đĩa chiến lược đã nạp
    if STRATEGY_DIR.is_dir():
        for p in sorted(STRATEGY_DIR.glob("*.md")):
            files[f"chien_luoc/{p.name}"] = p.read_bytes()
    return files


def fingerprint(files: dict) -> str:
    """Dấu vân tay của NỘI DUNG lệnh + chiến lược (bỏ raw/, tổng quan và lệnh mở chi tiết để số dư/trail stop đổi không tạo bản mới)."""
    h = hashlib.sha1()
    for name in sorted(files):
        if name.startswith("raw/") or name.endswith(("lenh_dang_mo.csv", "tong_quan.csv")):
            continue
        h.update(name.encode())
        h.update(files[name])
    for name in sorted(files):  # lệnh mở: chỉ chiều + giá vào + thời điểm vào
        if name.endswith("lenh_dang_mo.csv"):
            rows = list(csv.DictReader(io.StringIO(files[name].decode("utf-8-sig"))))
            h.update(name.encode())
            h.update(json.dumps([[r.get(k) for k in ("paper", "disk", "bot", "symbol", "side", "entry_time", "entry_price")] for r in rows]).encode())
    return h.hexdigest()


def _safe_reason(r: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", str(r).lower()).strip("-")[:24] or "khac"


def create(reason: str = "thu-cong", files: dict | None = None) -> Path:
    """Tạo 1 bản sao lưu ZIP. Trả về đường dẫn file."""
    with _lock:
        files = files if files is not None else collect()
        now = datetime.now(_tz())
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        base = f"backup_{now:%Y%m%d-%H%M%S}_{_safe_reason(reason)}"
        path, k = BACKUP_DIR / f"{base}.zip", 2
        while path.exists():
            path, k = BACKUP_DIR / f"{base}-{k}.zip", k + 1
        readme = (
            f"Sao lưu bot paper trade\nThời điểm: {now:%Y-%m-%d %H:%M:%S} (GMT+7)\nLý do: {reason}\n\n"
            "paper_1_5/, pp_chien_luoc/, trade_that/ : lệnh đã đóng, lệnh đang mở, tổng quan (CSV UTF-8, mở được bằng Excel).\n"
            "chien_luoc/ : các đĩa chiến lược đã nạp (.md).\nraw/ : bản sao nguyên văn file JSON để khôi phục đầy đủ.\n"
            "Không chứa API key / token.\n"
        )
        tmp = path.with_suffix(".zip.tmp")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            z.writestr("README.txt", readme)
            for name in sorted(files):
                z.writestr(name, files[name])
        tmp.replace(path)
        _last["fp"], _last["t"] = fingerprint(files), time.time()
        prune()
        return path


def prune():
    items = listing()
    for manual, keep in ((False, KEEP_AUTO), (True, KEEP_MANUAL)):
        group = [i for i in items if i["manual"] == manual]  # đã sắp mới → cũ
        for i in group[keep:]:
            try:
                (BACKUP_DIR / i["name"]).unlink()
            except OSError:
                pass


def listing() -> list[dict]:
    """Các bản sao lưu, mới nhất trước."""
    out = []
    if BACKUP_DIR.is_dir():
        for p in BACKUP_DIR.glob("backup_*.zip"):
            if not NAME_RE.match(p.name):
                continue
            st = p.stat()
            reason = p.name[:-4].split("_", 2)[2]
            out.append({"name": p.name, "size": st.st_size, "time": datetime.fromtimestamp(st.st_mtime, _tz()).isoformat(),
                        "reason": reason, "manual": reason.startswith("thu-cong")})
    out.sort(key=lambda x: x["name"], reverse=True)
    return out


def path_of(name: str) -> Path | None:
    if not NAME_RE.match(name or ""):
        return None
    p = BACKUP_DIR / name
    return p if p.is_file() else None


def delete(name: str) -> bool:
    p = path_of(name)
    if p is None:
        return False
    p.unlink()
    return True


def check_and_backup(reason: str = "co-thay-doi") -> Path | None:
    """Có thay đổi lệnh / chiến lược kể từ bản gần nhất (và đã quá MIN_GAP_SEC) thì sao lưu."""
    files = collect()
    if not files:
        return None
    fp = fingerprint(files)
    if fp == _last["fp"] or time.time() - _last["t"] < MIN_GAP_SEC:
        return None
    return create(reason, files)


def _loop():
    time.sleep(20)  # chờ bot nạp xong state
    try:
        files = collect()
        if files:
            create("khoi-dong", files)  # mỗi lần cập nhật / khởi động lại
    except Exception as e:
        print("[backup] lỗi sao lưu khi khởi động:", e)
    while True:
        time.sleep(CHECK_SEC)
        try:
            check_and_backup()
        except Exception as e:
            print("[backup] lỗi:", e)


_started = False


def start_auto():
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_loop, name="backup", daemon=True).start()
