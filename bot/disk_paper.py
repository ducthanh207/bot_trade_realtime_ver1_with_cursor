# -*- coding: utf-8 -*-
"""
[2026-11-21] Paper trade chung cho mọi đĩa chiến lược không có trang Paper riêng
(PP6, PP6.1, PP7 và mọi đĩa nạp từ web). Paper 1–5 giữ nguyên trang + state cũ.

- Mỗi đĩa có một "ví" paper riêng (vốn, đòn bẩy, % vốn) và chạy SONG SONG nhiều cặp coin ("pairs"); mỗi cặp có lệnh
  đang mở, lịch sử, circuit breaker riêng nhưng DÙNG CHUNG ví của đĩa.
- [2026-12-30] "in_paper": đĩa đã được thêm vào tab Paper realtime (nút Thêm / Xóa ở trang Chiến lược).
- File cũ (1 cặp / đĩa, không có "pairs") được tự chuyển sang định dạng mới khi nạp; file gốc được sao lưu 1 lần
  ở data/disk_paper.json.v1.bak. Không mất lệnh / lịch sử.
- Mặc định DỪNG. Chỉ admin (đăng nhập như /live) bật được trên trang Chiến lược.
- Chạy cùng vòng lặp bot/paper_loop.py, cùng hàm bot/slot_engine.step_slot như Paper 1–5 → cùng logic vào/ra lệnh.
- Không bao giờ đặt lệnh thật. Lên live vẫn là thao tác riêng ở /live.
- Lưu ra data/disk_paper.json (giữ qua restart / git pull).
"""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from config import settings

ROOT = Path(__file__).resolve().parents[1]
STATE_FILE = ROOT / "data" / "disk_paper.json"
OWN_PAGE_IDS = ("1", "2", "3", "4", "5")  # đã có trang Paper riêng (/paper .. /paper5)
MAX_TRADES = 1000
_SYMBOL_RE = re.compile(r"^[A-Z0-9]{2,20}USDT$")
_DT_KEYS = ("entry_time", "exit_time", "last_sl_check", "cvd_last_h", "cvd_tight_at", "entry_4h_ts")

_lock = threading.RLock()
_state: dict = {}
_loaded = False


def _now():
    return datetime.now(timezone.utc)


def _ser(v):
    if hasattr(v, "isoformat"):
        return v.isoformat()
    if isinstance(v, dict):
        return {k: _ser(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_ser(x) for x in v]
    try:
        import numpy as np
        if isinstance(v, np.generic):
            return v.item()
    except Exception:
        pass
    return v


def _parse_ts(v):
    if v is None or hasattr(v, "isoformat"):
        return v
    try:
        return pd.Timestamp(str(v)).to_pydatetime()
    except Exception:
        return None


def _fix_trade(t: dict | None):
    if not t:
        return t
    t = dict(t)
    for k in _DT_KEYS:
        if t.get(k) is not None:
            v = _parse_ts(t[k])
            t[k] = pd.Timestamp(v) if k in ("entry_4h_ts", "cvd_last_h", "cvd_tight_at") and v is not None else v
    return t


_PAIR_KEYS = ("open_trade", "last_trade", "trades", "losses", "cb_light", "cb_heavy")
MAX_PAIRS = 10


def _default_pair() -> dict:
    return {"status": "running", "open_trade": None, "last_trade": None, "trades": [],
            "losses": 0, "cb_light": None, "cb_heavy": None}


def _default(disk_id: str) -> dict:
    cap = float(getattr(settings, "CAPITAL_START", 50.0))
    return {
        "id": disk_id, "status": "stopped", "in_paper": False,
        "initial_capital": cap, "balance": cap,
        "leverage": float(settings.LEVERAGE), "wallet_pct": float(settings.WALLET_PCT),
        "started_at": None, "pairs": {},
    }


def _norm_symbol(symbol) -> str:
    sym = str(symbol or "").strip().upper()
    if sym and not sym.endswith("USDT") and sym.isalnum():
        sym += "USDT"
    if not _SYMBOL_RE.match(sym):
        raise ValueError("Cặp coin không hợp lệ (vd BTCUSDT)")
    return sym


def _load_pair(p: dict) -> dict:
    q = _default_pair()
    q.update({k: v for k, v in p.items() if k in q})
    q["open_trade"] = _fix_trade(q.get("open_trade"))
    q["last_trade"] = _fix_trade(q.get("last_trade"))
    q["trades"] = [_fix_trade(t) for t in (q.get("trades") or [])]
    q["cb_light"] = _parse_ts(q.get("cb_light"))
    q["cb_heavy"] = _parse_ts(q.get("cb_heavy"))
    return q


def _migrate_v1(did: str, st: dict) -> dict:
    """Khe cũ (1 cặp, dữ liệu nằm phẳng) → ví + 1 cặp. Giữ nguyên lệnh / lịch sử / vốn."""
    s = _default(did)
    for k in ("status", "initial_capital", "balance", "leverage", "wallet_pct", "started_at"):
        if k in st:
            s[k] = st[k]
    sym = _norm_symbol(st.get("symbol") or settings.SYMBOL)
    pair = _load_pair({k: st.get(k) for k in _PAIR_KEYS if k in st})
    pair["status"] = "running"
    s["pairs"] = {sym: pair}
    s["in_paper"] = bool(st.get("trades") or st.get("open_trade") or st.get("status") in ("running", "paused"))
    return s


def load():
    global _loaded
    with _lock:
        _loaded = True
        try:
            raw = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        slots = raw.get("slots") or {}
        migrated = False
        for did, st in slots.items():
            if "pairs" not in st:  # định dạng cũ
                migrated = True
                _state[did] = _migrate_v1(did, st)
                continue
            s = _default(did)
            s.update({k: v for k, v in st.items() if k in s and k != "pairs"})
            s["pairs"] = {sym: _load_pair(p) for sym, p in (st.get("pairs") or {}).items()}
            _state[did] = s
        if migrated:
            bak = STATE_FILE.with_name(STATE_FILE.name + ".v1.bak")
            try:
                if not bak.exists():
                    bak.write_text(STATE_FILE.read_text(encoding="utf-8"), encoding="utf-8")
            except OSError:
                pass
            try:
                save()
            except OSError:
                pass


def save():
    with _lock:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"version": 2, "slots": _ser(_state)}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, STATE_FILE)


def _ensure_loaded():
    if not _loaded:
        load()


def slot(disk_id: str) -> dict:
    """Ví của đĩa (tạo mặc định nếu chưa có; không đánh dấu in_paper)."""
    _ensure_loaded()
    with _lock:
        s = _state.get(disk_id)
        if s is None:
            s = _state[disk_id] = _default(disk_id)
        return s


def pair(disk_id: str, symbol: str) -> dict:
    s = slot(disk_id)
    p = s["pairs"].get(symbol)
    if p is None:
        raise ValueError(f"Đĩa {disk_id} chưa có cặp {symbol}")
    return p


def has_open_trade(disk_id: str) -> bool:
    return any(p.get("open_trade") for p in slot(disk_id)["pairs"].values())


def effective_status(s: dict, p: dict) -> str:
    """stopped nếu ví hoặc cặp dừng; paused nếu một trong hai tạm dừng; ngược lại running."""
    a, b = s.get("status", "stopped"), p.get("status", "running")
    if "stopped" in (a, b):
        return "stopped"
    return "paused" if "paused" in (a, b) else "running"


def paper_disks():
    from strategy.disks import sorted_disks
    return [d for d in sorted_disks() if d.id not in OWN_PAGE_IDS]


def in_paper_ids():
    """Đĩa đã thêm vào tab Paper (đúng thứ tự kho đĩa)."""
    _ensure_loaded()
    with _lock:
        return [d.id for d in paper_disks() if (_state.get(d.id) or {}).get("in_paper")]


def active_pairs():
    """[(disk_id, symbol)] đang chạy / tạm dừng (tạm dừng vẫn xét thoát lệnh) của các đĩa còn tồn tại."""
    _ensure_loaded()
    ids = {d.id for d in paper_disks()}
    out = []
    with _lock:
        for did, s in _state.items():
            if did not in ids or s.get("status") not in ("running", "paused"):
                continue
            for sym, p in s["pairs"].items():
                if effective_status(s, p) != "stopped":
                    out.append((did, sym))
    return out


def active_ids():
    return sorted({d for d, _ in active_pairs()})


# ---------------------------------------------------------------- điều khiển (web, admin)
def _check_disk(disk_id: str):
    from strategy.disks import find_disk
    if disk_id in OWN_PAGE_IDS or find_disk(disk_id) is None:
        raise ValueError("Không có đĩa này (Paper 1–5 dùng trang riêng)")


def _parse_symbols(symbols) -> list:
    if isinstance(symbols, str):
        symbols = re.split(r"[\s,;]+", symbols)
    out = []
    for x in symbols or []:
        if str(x).strip():
            sym = _norm_symbol(x)
            if sym not in out:
                out.append(sym)
    return out


def _apply_params(s: dict, capital=None, leverage=None, wallet_pct=None):
    if leverage not in (None, ""):
        lev = float(leverage)
        if not 1 <= lev <= 125:
            raise ValueError("Đòn bẩy 1–125")
        s["leverage"] = lev
    if wallet_pct not in (None, ""):
        w = float(wallet_pct)
        w = w / 100.0 if w > 1 else w
        if not 0 < w <= 1:
            raise ValueError("% vốn mỗi lệnh 1–100")
        s["wallet_pct"] = w
    has_hist = any(p.get("trades") or p.get("open_trade") for p in s["pairs"].values())
    if capital not in (None, "") and not has_hist:
        c = float(capital)
        if not 1 <= c <= 1e9:
            raise ValueError("Vốn không hợp lệ")
        s["initial_capital"] = s["balance"] = c


def add_to_paper(disk_id: str, symbols=None, capital=None, leverage=None, wallet_pct=None, start=False):
    """Thêm đĩa vào tab Paper realtime (mặc định DỪNG). Nếu đã có dữ liệu cũ thì giữ lại và dùng tiếp."""
    _check_disk(disk_id)
    syms = _parse_symbols(symbols) or ([next(iter(slot(disk_id)["pairs"]))] if slot(disk_id)["pairs"] else [settings.SYMBOL])
    with _lock:
        s = slot(disk_id)
        if len(set(syms) | set(s["pairs"])) > MAX_PAIRS:
            raise ValueError(f"Tối đa {MAX_PAIRS} cặp mỗi pp")
        _apply_params(s, capital, leverage, wallet_pct)
        for sym in syms:
            if sym not in s["pairs"]:
                s["pairs"][sym] = _default_pair()
        s["in_paper"] = True
        if start:
            s["status"] = "running"
            s["started_at"] = s.get("started_at") or _now().isoformat()
        save()
        return s


def remove_from_paper(disk_id: str, delete_history: bool = False):
    """Gỡ đĩa khỏi tab Paper. Cần không còn lệnh mở. Mặc định GIỮ lịch sử (thêm lại sẽ thấy tiếp)."""
    with _lock:
        s = slot(disk_id)
        if has_open_trade(disk_id):
            raise ValueError("Đang có lệnh mở, đóng lệnh trước")
        if delete_history:
            _state.pop(disk_id, None)
        else:
            s["status"] = "stopped"
            s["in_paper"] = False
        save()


def start(disk_id: str, capital=None, leverage=None, wallet_pct=None, symbol=None, symbols=None):
    """Bật paper cho cả đĩa (mọi cặp đang bật). symbol / symbols: thêm cặp (nếu chưa có)."""
    syms = _parse_symbols(symbols if symbols else symbol)
    return add_to_paper(disk_id, syms or None, capital, leverage, wallet_pct, start=True)


def set_status(disk_id: str, status: str):
    if status not in ("running", "paused", "stopped"):
        raise ValueError("Trạng thái không hợp lệ")
    with _lock:
        s = slot(disk_id)
        s["status"] = status
        save()
        return s


def set_pair_status(disk_id: str, symbol: str, status: str):
    if status not in ("running", "paused", "stopped"):
        raise ValueError("Trạng thái không hợp lệ")
    with _lock:
        p = pair(disk_id, symbol)
        p["status"] = status
        save()
        return p


def add_pair(disk_id: str, symbol: str):
    _check_disk(disk_id)
    sym = _norm_symbol(symbol)
    with _lock:
        s = slot(disk_id)
        if sym not in s["pairs"] and len(s["pairs"]) >= MAX_PAIRS:
            raise ValueError(f"Tối đa {MAX_PAIRS} cặp mỗi pp")
        s["pairs"].setdefault(sym, _default_pair())["status"] = "running"
        s["in_paper"] = True
        save()
        return s["pairs"][sym]


def remove_pair(disk_id: str, symbol: str, delete_history: bool = False):
    """Gỡ cặp khỏi pp. Có lệnh mở → từ chối. Giữ lịch sử: cặp chuyển 'stopped' (ẩn khỏi vòng chạy); xóa: bỏ hẳn."""
    with _lock:
        s = slot(disk_id)
        p = pair(disk_id, symbol)
        if p.get("open_trade"):
            raise ValueError("Cặp đang có lệnh mở, đóng lệnh trước")
        if delete_history or not p.get("trades"):
            del s["pairs"][symbol]
        else:
            p["status"] = "stopped"
        save()


def reset(disk_id: str, capital=None, symbol=None):
    """Xoá lịch sử + đặt lại vốn (cả ví, hoặc chỉ 1 cặp nếu có symbol: lịch sử cặp bị xoá, vốn ví giữ nguyên)."""
    with _lock:
        s = slot(disk_id)
        if symbol:
            p = pair(disk_id, symbol)
            if p.get("open_trade"):
                raise ValueError("Đang có lệnh mở, đóng lệnh trước")
            st = p.get("status")
            p.clear()
            p.update(_default_pair())
            p["status"] = st or "running"
            save()
            return p
        if has_open_trade(disk_id):
            raise ValueError("Đang có lệnh mở, đóng lệnh trước")
        cap = float(capital) if capital not in (None, "") else float(s["initial_capital"])
        if not 1 <= cap <= 1e9:
            raise ValueError("Vốn không hợp lệ")
        for sym in list(s["pairs"]):
            st = s["pairs"][sym].get("status")
            s["pairs"][sym] = _default_pair()
            s["pairs"][sym]["status"] = st or "running"
        s["initial_capital"] = s["balance"] = cap
        save()
        return s


def close_now(disk_id: str, price: float, reason: str = "MANUAL", symbol: str | None = None):
    """Đóng lệnh paper đang mở của 1 cặp theo giá thị trường (phí taker như bot)."""
    from bot.paper_fees import linear_taker_fee_usdt
    from strategy.risk import limit_pnl_and_exit_price, max_loss_from_capital
    with _lock:
        s = slot(disk_id)
        if symbol is None:
            symbol = next(iter(s["pairs"]), None)
        p = pair(disk_id, symbol) if symbol else None
        ot = p.get("open_trade") if p else None
        if not ot:
            raise ValueError("Không có lệnh mở")
        entry, size, side = float(ot["entry_price"]), float(ot["size"]), ot["side"]
        pnl_raw = (price - entry) * size if side == "LONG" else (entry - price) * size
        pnl, px_lim = limit_pnl_and_exit_price(side, entry, size, pnl_raw, max_loss_from_capital(ot))
        px = px_lim if px_lim is not None else price
        pnl -= linear_taker_fee_usdt(size, px, float(settings.TAKER_FEE))
        bal = float(s["balance"])
        closed = {
            "entry_time": ot.get("entry_time"), "exit_time": _now(), "entry_price": entry, "exit_price": px,
            "side": side, "size": size, "margin": ot.get("margin"), "profit": pnl,
            "capital_before": bal, "capital_after": bal + pnl, "exit_reason": reason,
            "entry_rsi": ot.get("entry_rsi"), "paper_slot": f"disk:{disk_id}", "symbol": symbol,
        }
        p["open_trade"] = None
        p["last_trade"] = closed
        p["trades"].append(closed)
        del p["trades"][:-MAX_TRADES]
        s["balance"] = bal + pnl
        save()
        return closed


def toggle_hidden(disk_id: str, symbol: str, idx: int, hidden: bool):
    """Ẩn / hiện 1 lệnh trong lịch sử cặp (chỉ ảnh hưởng hiển thị, không đổi vốn)."""
    with _lock:
        p = pair(disk_id, symbol)
        if not 0 <= idx < len(p["trades"]):
            raise ValueError("Không có lệnh này")
        p["trades"][idx]["hidden"] = bool(hidden)
        save()


# ---------------------------------------------------------------- API cho step_slot
def make_api(disk_id: str, symbol: str) -> dict:
    s = slot(disk_id)
    p = pair(disk_id, symbol)
    tag = f"disk:{disk_id}"

    def set_open(v):
        p["open_trade"] = v

    def append_trade(t):
        t["symbol"] = symbol
        p["trades"].append(t)
        del p["trades"][:-MAX_TRADES]

    def on_opened(ot):
        if ot is not None:
            ot["symbol"] = symbol
        save()
        try:
            from telegram.notifier import notify_trade_opened
            if ot:
                notify_trade_opened(ot, source="loop", paper_slot=tag)
        except Exception:
            pass

    def on_closed(closed):
        save()
        try:
            from telegram.notifier import notify_trade_closed
            notify_trade_closed(closed, source="loop", paper_slot=tag)
        except Exception:
            pass

    cb = {
        "get_losses": lambda: int(p.get("losses") or 0),
        "set_losses": lambda v: p.__setitem__("losses", int(v)),
        "get_light": lambda: p.get("cb_light"),
        "set_light": lambda v: p.__setitem__("cb_light", v),
        "get_heavy": lambda: p.get("cb_heavy"),
        "set_heavy": lambda v: p.__setitem__("cb_heavy", v),
        "get_trades": lambda: p["trades"],
    }
    return {
        "get_status": lambda: effective_status(s, p),
        "get_balance": lambda: float(s["balance"]),
        "set_balance": lambda v: s.__setitem__("balance", float(v)),
        "get_open": lambda: p.get("open_trade"),
        "set_open": set_open,
        "append_trade": append_trade,
        "set_last": lambda v: p.__setitem__("last_trade", v),
        "get_lev": lambda: float(s["leverage"]),
        "get_wct": lambda: float(s["wallet_pct"]),
        "lookback": lambda: min(max(int(getattr(settings, "LOOKBACK_TRADES", 15)), 1), 200),
        "cb": cb,
        "on_opened": on_opened,
        "on_closed": on_closed,
    }


def step_all(get_market):
    """
    Gọi mỗi vòng paper_loop. get_market(symbol, need_daily) → MarketContext (None nếu thiếu dữ liệu).
    Chạy lần lượt từng (đĩa, cặp); các cặp của 1 đĩa dùng chung ví. Trả số cặp đã chạy.
    """
    from bot.slot_engine import step_slot
    from strategy.disks import find_disk
    n = 0
    for did, sym in active_pairs():
        d = find_disk(did)
        if d is None:
            continue
        try:
            mkt = get_market(sym, d.daily)
            if mkt is None or not mkt.ok:
                continue
            with _lock:
                step_slot(f"disk:{did}", did, make_api(did, sym), mkt)
            n += 1
        except Exception as e:  # một cặp lỗi không làm dừng các cặp khác
            print(f"[disk_paper] {did}/{sym}: {e}")
    return n


def _pair_summary(s: dict, sym: str, p: dict, last_price: float | None = None) -> dict:
    ot = p.get("open_trade")
    upnl = None
    if ot and last_price:
        e, z = float(ot["entry_price"]), float(ot["size"])
        upnl = (last_price - e) * z if ot["side"] == "LONG" else (e - last_price) * z
    trades = [t for t in (p.get("trades") or []) if not t.get("hidden")]
    wins = sum(1 for t in trades if float(t.get("profit") or 0) > 0)
    pnl = sum(float(t.get("profit") or 0) for t in trades)
    return {
        "symbol": sym, "status": p.get("status"), "effective_status": effective_status(s, p),
        "n_trades": len(trades), "wins": wins, "pnl": pnl,
        "open_trade": {k: ot.get(k) for k in ("side", "entry_time", "entry_price", "size", "margin", "trail_stop", "atr")} if ot else None,
        "unrealized_pnl": upnl, "cb_heavy": p.get("cb_heavy"), "cb_light": p.get("cb_light"),
    }


def public(disk_id: str, last_price: float | None = None) -> dict:
    """Tóm tắt ví + từng cặp (không kèm danh sách lệnh)."""
    s = slot(disk_id)
    pairs = [_pair_summary(s, sym, p) for sym, p in s["pairs"].items()]
    n = sum(x["n_trades"] for x in pairs)
    first_open = next((x["open_trade"] for x in pairs if x["open_trade"]), None)
    first = pairs[0]["symbol"] if pairs else None
    return _ser({
        "id": disk_id, "status": s.get("status"), "in_paper": bool(s.get("in_paper")),
        "initial_capital": s.get("initial_capital"), "balance": s.get("balance"),
        "leverage": s.get("leverage"), "wallet_pct": s.get("wallet_pct"),
        "pairs": pairs, "symbol": first, "symbols": [x["symbol"] for x in pairs],
        "n_trades": n, "wins": sum(x["wins"] for x in pairs), "open_trade": first_open,
        "n_open": sum(1 for x in pairs if x["open_trade"]),
        "unrealized_pnl": sum(x["unrealized_pnl"] or 0 for x in pairs) if any(x["unrealized_pnl"] is not None for x in pairs) else None,
        "started_at": s.get("started_at"),
    })


def public_pair(disk_id: str, symbol: str, last_price: float | None = None) -> dict:
    """Chi tiết 1 cặp: tóm tắt + toàn bộ lệnh (kèm chỉ số 'idx' để ẩn / hiện)."""
    s = slot(disk_id)
    p = pair(disk_id, symbol)
    out = _pair_summary(s, symbol, p, last_price)
    all_t = p.get("trades") or []
    trades = []
    for i, t in enumerate(all_t):
        t = dict(t)
        t["idx"] = i
        trades.append(t)
    vis = [t for t in trades if not t.get("hidden")]
    peak, dd, cum = 0.0, 0.0, 0.0
    for t in vis:
        cum += float(t.get("profit") or 0)
        peak = max(peak, cum)
        dd = max(dd, peak - cum)
    out.update({
        "id": disk_id, "initial_capital": s.get("initial_capital"), "balance": s.get("balance"),
        "leverage": s.get("leverage"), "wallet_pct": s.get("wallet_pct"), "started_at": s.get("started_at"),
        "max_drawdown": dd, "total_fee": sum(float(t.get("fee_in") or 0) for t in vis),
        "trades": list(reversed(trades[-300:])),
    })
    return _ser(out)


def all_trades(disk_id: str, limit: int = 300) -> list:
    """Lệnh của mọi cặp gộp lại (mới nhất trên cùng), kèm symbol + idx (để ẩn/hiện) + lệnh đang mở."""
    s = slot(disk_id)
    rows = []
    for sym, p in s["pairs"].items():
        for i, t in enumerate(p.get("trades") or []):
            t = dict(t)
            t["symbol"], t["idx"] = sym, i
            rows.append(t)
    rows.sort(key=lambda t: str(_ser(t.get("exit_time") or t.get("entry_time")) or ""), reverse=True)
    opens = []
    for sym, p in s["pairs"].items():
        ot = p.get("open_trade")
        if ot:
            o = {k: ot.get(k) for k in ("side", "entry_time", "entry_price", "size", "margin", "trail_stop")}
            o["symbol"], o["open"] = sym, True
            opens.append(o)
    return _ser(opens + rows[:limit])
