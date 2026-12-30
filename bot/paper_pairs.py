# -*- coding: utf-8 -*-
"""
[2026-12-30] Paper 1–5 chạy NHIỀU CẶP COIN song song, chung 1 ví.

Thiết kế giữ nguyên dữ liệu cũ:
- Cặp CHÍNH (settings.SYMBOL, thường BTCUSDT) vẫn nằm hoàn toàn trong bot/state.py + paper_state.json như trước: lệnh mở, lịch
  sử, vốn, circuit breaker... KHÔNG đổi gì.
- Cặp THÊM lưu ở data/paper_pairs.json: chỉ gồm trạng thái riêng của từng cặp (lệnh đang mở, lệnh gần nhất, circuit breaker).
- Lệnh ĐÃ ĐÓNG của cặp thêm được ghi vào CHÍNH danh sách lệnh của Paper đó (kèm trường "symbol") nên bảng lệnh, biểu đồ vốn,
  xuất CSV, thống kê, kiểm toán ví của trang Paper hoạt động như cũ. Lệnh cũ không có "symbol" = cặp chính.
- Cùng vòng lặp bot/paper_loop.py, cùng bot/slot_engine.step_slot như cặp chính; ví (balance) dùng chung với Paper đó.
- Gỡ cặp KHÔNG BAO GIỜ xoá lệnh đã đóng trong lịch sử Paper (chỉ dừng cặp; cặp chưa từng có lệnh thì bỏ hẳn).
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from bot import disk_paper as _dp
from bot import state
from config import settings

ROOT = Path(__file__).resolve().parents[1]
STATE_FILE = ROOT / "data" / "paper_pairs.json"
SLOTS = (1, 2, 3, 4, 5)
MAX_PAIRS = 10  # không tính cặp chính

_lock = threading.RLock()
_prices: dict = {}  # giá gần nhất của từng cặp thêm (cập nhật mỗi vòng lặp từ nến 1m) → tính PNL_Open mà không gọi thêm API
_state: dict = {}
_loaded = False


def _sfx(slot: int) -> str:
    return "paper" if int(slot) == 1 else f"paper{int(slot)}"


def _g(slot: int, name: str):
    return getattr(state, f"{'get'}_{_sfx(slot)}_{name}")


def _s(slot: int, name: str):
    return getattr(state, f"set_{_sfx(slot)}_{name}")


def primary_symbol() -> str:
    return str(settings.SYMBOL).upper()


def _default_pair() -> dict:
    return {"status": "running", "open_trade": None, "last_trade": None, "losses": 0, "cb_light": None, "cb_heavy": None}


def _load_pair(p: dict) -> dict:
    q = _default_pair()
    q.update({k: v for k, v in (p or {}).items() if k in q})
    q["open_trade"] = _dp._fix_trade(q.get("open_trade"))
    q["last_trade"] = _dp._fix_trade(q.get("last_trade"))
    q["cb_light"] = _dp._parse_ts(q.get("cb_light"))
    q["cb_heavy"] = _dp._parse_ts(q.get("cb_heavy"))
    return q


def load():
    global _loaded
    with _lock:
        _loaded = True
        try:
            raw = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for sid, st in (raw.get("slots") or {}).items():
            _state[str(sid)] = {"pairs": {sym: _load_pair(p) for sym, p in (st.get("pairs") or {}).items()}}


def save():
    with _lock:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"version": 1, "slots": _dp._ser(_state)}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, STATE_FILE)


def _ensure():
    if not _loaded:
        load()


def pairs_of(slot: int) -> dict:
    _ensure()
    with _lock:
        return _state.setdefault(str(int(slot)), {"pairs": {}})["pairs"]


def _check_slot(slot):
    if int(slot) not in SLOTS:
        raise ValueError("Paper không hợp lệ (1–5)")


def _norm(symbol) -> str:
    sym = _dp._norm_symbol(symbol)
    if sym == primary_symbol():
        raise ValueError(f"{sym} là cặp chính của Paper, đã chạy sẵn")
    return sym


# ---------------------------------------------------------------- lịch sử theo cặp (lọc từ danh sách lệnh của Paper)
def trades_of(slot: int, symbol: str) -> list:
    """Lệnh đã đóng của 1 cặp (kèm idx = vị trí trong danh sách lệnh của Paper)."""
    prim = primary_symbol()
    out = []
    for i, t in enumerate(_g(slot, "trades")()):
        sym = (t.get("symbol") or prim).upper()
        if sym == symbol:
            out.append((i, t))
    return out


def effective_status(slot: int, p: dict) -> str:
    return _dp.effective_status({"status": _g(slot, "status")()}, p)


def active_pairs(slot: int):
    """Các cặp thêm cần chạy (Paper chưa dừng, cặp chưa dừng). Tạm dừng vẫn xét thoát lệnh."""
    _ensure()
    if _g(slot, "status")() == "stopped":
        return []
    with _lock:
        return [sym for sym, p in pairs_of(slot).items() if effective_status(slot, p) != "stopped"]


def any_active() -> bool:
    return any(active_pairs(s) for s in SLOTS)


def active_symbols() -> set:
    return {sym for s in SLOTS for sym in active_pairs(s)}


# ---------------------------------------------------------------- điều khiển
def add_pair(slot: int, symbol: str):
    _check_slot(slot)
    sym = _norm(symbol)
    with _lock:
        pairs = pairs_of(slot)
        if sym not in pairs and len(pairs) >= MAX_PAIRS:
            raise ValueError(f"Tối đa {MAX_PAIRS} cặp thêm mỗi Paper")
        pairs.setdefault(sym, _default_pair())["status"] = "running"
        save()
        return pairs[sym]


def set_pair_status(slot: int, symbol: str, status: str):
    if status not in ("running", "paused", "stopped"):
        raise ValueError("Trạng thái không hợp lệ")
    with _lock:
        p = pairs_of(slot).get(symbol)
        if p is None:
            raise ValueError(f"Paper {slot} chưa có cặp {symbol}")
        p["status"] = status
        save()
        return p


def remove_pair(slot: int, symbol: str):
    """Gỡ cặp: cần không còn lệnh mở. Có lịch sử → chỉ dừng (giữ lệnh trong lịch sử Paper); chưa có → bỏ hẳn."""
    with _lock:
        pairs = pairs_of(slot)
        p = pairs.get(symbol)
        if p is None:
            raise ValueError(f"Paper {slot} chưa có cặp {symbol}")
        if p.get("open_trade"):
            raise ValueError("Cặp đang có lệnh mở, đóng lệnh trước")
        if trades_of(slot, symbol):
            p["status"] = "stopped"
        else:
            del pairs[symbol]
        save()


def clear_slot(slot: int):
    """Gọi khi bấm "Xóa toàn bộ" của Paper: bỏ trạng thái các cặp thêm (lệnh mở, circuit breaker); giữ danh sách cặp."""
    with _lock:
        for sym, p in list(pairs_of(slot).items()):
            st = p.get("status")
            pairs_of(slot)[sym] = _default_pair()
            pairs_of(slot)[sym]["status"] = st or "running"
        save()


def close_now(slot: int, symbol: str, price: float, reason: str = "MANUAL_WEB"):
    from bot.paper_fees import linear_taker_fee_usdt
    from strategy.risk import limit_pnl_and_exit_price, max_loss_from_capital
    with _lock:
        p = pairs_of(slot).get(symbol)
        ot = p.get("open_trade") if p else None
        if not ot:
            raise ValueError("Không có lệnh mở")
        entry, size, side = float(ot["entry_price"]), float(ot["size"]), ot["side"]
        pnl_raw = (price - entry) * size if side == "LONG" else (entry - price) * size
        pnl, px_lim = limit_pnl_and_exit_price(side, entry, size, pnl_raw, max_loss_from_capital(ot))
        px = px_lim if px_lim is not None else price
        pnl -= linear_taker_fee_usdt(size, px, float(settings.TAKER_FEE))
        bal = float(_g(slot, "balance")())
        closed = {
            "entry_time": ot.get("entry_time"), "exit_time": datetime.now(timezone.utc), "entry_price": entry, "exit_price": px,
            "side": side, "size": size, "margin": ot.get("margin"), "profit": pnl, "capital_before": bal, "capital_after": bal + pnl,
            "exit_reason": reason, "entry_rsi": ot.get("entry_rsi"), "paper_slot": slot, "symbol": symbol,
        }
        p["open_trade"], p["last_trade"] = None, closed
        _g(slot, "trades")  # tồn tại
        getattr(state, f"append_{_sfx(slot)}_trade")(closed)
        _s(slot, "balance")(bal + pnl)
        save()
        _save_paper_state()
        return closed


def _save_paper_state():
    try:
        from bot.paper_persistence import save_paper_state
        save_paper_state()
    except Exception:
        pass


# ---------------------------------------------------------------- vòng lặp
def _make_api(slot: int, symbol: str, base_api: dict) -> dict:
    """API của step_slot cho 1 cặp thêm: dùng chung ví/trạng thái/đòn bẩy với Paper, lệnh mở + circuit breaker riêng cặp."""
    p = pairs_of(slot)[symbol]
    api = dict(base_api)

    def append_trade(t):
        t["symbol"] = symbol
        base_api["append_trade"](t)  # vào lịch sử chung của Paper (kèm symbol)

    def pair_trades():
        return [t for _, t in trades_of(slot, symbol)]

    api["get_status"] = lambda: effective_status(slot, p)
    api["get_open"] = lambda: p.get("open_trade")
    api["set_open"] = lambda v: p.__setitem__("open_trade", v)
    api["set_last"] = lambda v: p.__setitem__("last_trade", v)
    api["append_trade"] = append_trade
    api["cb"] = None if base_api.get("cb") is None else {
        "get_losses": lambda: int(p.get("losses") or 0),
        "set_losses": lambda v: p.__setitem__("losses", int(v)),
        "get_light": lambda: p.get("cb_light"),
        "set_light": lambda v: p.__setitem__("cb_light", v),
        "get_heavy": lambda: p.get("cb_heavy"),
        "set_heavy": lambda v: p.__setitem__("cb_heavy", v),
        "get_trades": pair_trades,
    }

    def on_opened(ot):
        if ot is not None:
            ot["symbol"] = symbol
        save()
        if base_api.get("on_opened"):
            base_api["on_opened"](ot)

    def on_closed(closed):
        save()
        if base_api.get("on_closed"):
            base_api["on_closed"](closed)

    api["on_opened"], api["on_closed"] = on_opened, on_closed
    return api


def _note_price(sym, mkt):
    try:
        _prices[sym] = float(mkt.df_1m["close"].iloc[-1])
    except Exception:
        pass


def last_price(symbol: str):
    return _prices.get(symbol)


def open_extras(slot: int) -> list:
    """Lệnh đang mở của các cặp thêm: [{symbol, trade, price, pnl}] (pnl = lãi/lỗ chưa chốt theo giá gần nhất, None nếu chưa có giá)."""
    out = []
    for sym, p in pairs_of(slot).items():
        ot = p.get("open_trade")
        if not ot:
            continue
        px = last_price(sym)
        pnl = None
        if px:
            e, z = float(ot["entry_price"]), float(ot["size"])
            pnl = (px - e) * z if str(ot.get("side")).upper() == "LONG" else (e - px) * z
        out.append({"symbol": sym, "trade": ot, "price": px, "pnl": pnl})
    return out


def step_all(configs, get_market) -> int:
    """
    configs: [(slot_id, method, api)] từ paper_loop._paper_slot_configs. get_market(symbol, need_daily) → MarketContext | None.
    Chạy các cặp thêm của từng Paper. Một cặp lỗi không làm dừng cặp khác. Trả số cặp đã chạy.
    """
    from bot.slot_engine import step_slot
    from strategy.disks import find_disk
    n = 0
    for slot_id, method, base_api in configs:
        for sym in active_pairs(slot_id):
            try:
                d = find_disk(str(method))
                mkt = get_market(sym, bool(d and d.daily))
                if mkt is None or not mkt.ok:
                    continue
                _note_price(sym, mkt)
                with _lock:
                    step_slot(slot_id, method, _make_api(slot_id, sym, base_api), mkt)
                n += 1
            except Exception as e:
                print(f"[paper_pairs] Paper {slot_id}/{sym}: {e}")
    return n


# ---------------------------------------------------------------- dữ liệu cho web
def _summary(slot: int, sym: str, p: dict | None, last_price=None) -> dict:
    tr = [t for _, t in trades_of(slot, sym)]
    ot = (p or {}).get("open_trade") if p else (_g(slot, "open_trade")())
    upnl = None
    if ot and last_price:
        e, z = float(ot["entry_price"]), float(ot["size"])
        upnl = (last_price - e) * z if ot["side"] == "LONG" else (e - last_price) * z
    wins = sum(1 for t in tr if float(t.get("profit") or 0) > 0)
    st = effective_status(slot, p) if p else _g(slot, "status")()
    return {
        "symbol": sym, "is_primary": p is None, "status": (p or {}).get("status", st), "effective_status": st,
        "n_trades": len(tr), "wins": wins, "pnl": sum(float(t.get("profit") or 0) for t in tr),
        "open_trade": {k: ot.get(k) for k in ("side", "entry_time", "entry_price", "size", "margin", "trail_stop", "atr")} if ot else None,
        "unrealized_pnl": upnl,
    }


def public(slot: int) -> dict:
    _check_slot(slot)
    pairs = [_summary(slot, primary_symbol(), None)] + [_summary(slot, s, p) for s, p in pairs_of(slot).items()]
    bal, init = _g(slot, "balance")(), _g(slot, "initial_capital")()
    return _dp._ser({
        "id": str(slot), "status": _g(slot, "status")(), "in_paper": True, "initial_capital": init, "balance": bal,
        "leverage": _g(slot, "leverage")(), "wallet_pct": _g(slot, "wallet_pct")(),
        "pairs": pairs, "symbols": [x["symbol"] for x in pairs], "primary": primary_symbol(),
        "n_trades": sum(x["n_trades"] for x in pairs), "wins": sum(x["wins"] for x in pairs),
        "n_open": sum(1 for x in pairs if x["open_trade"]),
        "started_at": _g(slot, "started_at")(),
    })


def public_pair(slot: int, symbol: str, last_price=None) -> dict:
    _check_slot(slot)
    p = None if symbol == primary_symbol() else pairs_of(slot).get(symbol)
    if p is None and symbol != primary_symbol():
        raise ValueError(f"Paper {slot} chưa có cặp {symbol}")
    out = _summary(slot, symbol, p, last_price)
    items = trades_of(slot, symbol)
    vis = [t for _, t in items]
    peak = dd = cum = 0.0
    for t in vis:
        cum += float(t.get("profit") or 0)
        peak = max(peak, cum)
        dd = max(dd, peak - cum)
    trades = []
    for i, t in reversed(items[-300:]):
        t = dict(t)
        t["idx"] = i
        trades.append(t)
    out.update({
        "id": str(slot), "initial_capital": _g(slot, "initial_capital")(), "balance": _g(slot, "balance")(),
        "leverage": _g(slot, "leverage")(), "wallet_pct": _g(slot, "wallet_pct")(), "started_at": _g(slot, "started_at")(),
        "max_drawdown": dd, "total_fee": sum(float(t.get("fee_in") or 0) for t in vis), "trades": trades,
    })
    return _dp._ser(out)
