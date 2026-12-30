# -*- coding: utf-8 -*-
"""Trạng thái bot: real (sau này) + paper trade (vốn ảo, từ ngày kích hoạt)."""

from datetime import datetime, timezone

try:
    from config import settings
    _tz_app = getattr(settings, "GMT7", timezone.utc)
except Exception:
    _tz_app = timezone.utc

# ---------- Real trade (giữ cho sau) ----------
_balance = 0.0
_position = None
_open_trade = None
_last_trade = None
_trades_today = []
_bot_started_at = None
_stop_requested = False

# ---------- Paper trade ----------
_paper_initial_capital = 0.0
_paper_balance = 0.0
_paper_started_at = None  # datetime khi bấm Kích hoạt
_paper_status = "stopped"  # "stopped" | "running" | "paused"
_paper_open_trade = None   # dict giống open_trade (entry_price, size, side, atr, ...)
_paper_trades = []        # list các lệnh đã đóng
_paper_last_trade = None   # lệnh gần nhất đóng
# Quy tắc vốn (khóa từ web): None = dùng config
_paper_leverage = None
_paper_wallet_pct = None
# trade_key lệnh đóng đang ẩn trên web — lưu server để đồng bộ đa thiết bị.
# None = chưa từng Lưu từ web (client chỉ dùng localStorage, không ghi đè).
# [] hoặc list = nguồn đồng bộ từ server.
_paper_hidden_trade_keys = None

# ---------- Paper trade 2 (phương pháp 2 — tách biệt với paper slot 1) ----------
_paper2_initial_capital = 0.0
_paper2_balance = 0.0
_paper2_started_at = None
_paper2_status = "stopped"
_paper2_open_trade = None
_paper2_trades = []
_paper2_last_trade = None
_paper2_leverage = None
_paper2_wallet_pct = None
# Lookback %change (số lệnh đã đóng trong cửa sổ tính trung bình) — None = dùng config LOOKBACK_TRADES
_paper2_lookback_trades = None
_paper2_hidden_trade_keys = None


def set_balance(value: float):
    global _balance
    _balance = value


def get_balance() -> float:
    return _balance


def set_position(pos: dict or None):
    global _position
    _position = pos


def get_position():
    return _position


def set_open_trade(trade: dict or None):
    global _open_trade
    _open_trade = trade


def get_open_trade():
    return _open_trade


def set_last_trade(trade: dict or None):
    global _last_trade
    _last_trade = trade


def get_last_trade():
    return _last_trade


def append_trade_today(trade: dict):
    global _trades_today
    _trades_today.append(trade)


def get_trades_today():
    return list(_trades_today)


def reset_trades_today():
    global _trades_today
    _trades_today = []


def set_bot_started_at(dt: datetime = None):
    global _bot_started_at
    _bot_started_at = dt or datetime.now(_tz_app)


def get_bot_started_at():
    return _bot_started_at


def set_stop_requested(value: bool = True):
    global _stop_requested
    _stop_requested = value


def is_stop_requested() -> bool:
    return _stop_requested


# ---------- Paper trade ----------
def set_paper_initial_capital(value: float):
    global _paper_initial_capital
    _paper_initial_capital = value


def get_paper_initial_capital() -> float:
    return _paper_initial_capital


def set_paper_balance(value: float):
    global _paper_balance
    _paper_balance = value


def get_paper_balance() -> float:
    return _paper_balance


def set_paper_started_at(dt: datetime or None):
    global _paper_started_at
    _paper_started_at = dt


def get_paper_started_at():
    return _paper_started_at


def set_paper_status(value: str):
    global _paper_status
    if value in ("stopped", "running", "paused"):
        _paper_status = value


def get_paper_status() -> str:
    return _paper_status


def set_paper_open_trade(trade: dict or None):
    global _paper_open_trade
    _paper_open_trade = trade


def get_paper_open_trade():
    return _paper_open_trade


def append_paper_trade(trade: dict):
    global _paper_trades
    _paper_trades.append(trade)


def get_paper_trades():
    return list(_paper_trades)


def restore_paper_trades(trades: list):
    """Khôi phục danh sách lệnh đã đóng (sau khi load từ file)."""
    global _paper_trades
    _paper_trades = list(trades) if trades else []


def set_paper_last_trade(trade: dict or None):
    global _paper_last_trade
    _paper_last_trade = trade


def get_paper_last_trade():
    return _paper_last_trade


def get_paper_leverage():
    return _paper_leverage


def set_paper_leverage(value: float or None):
    global _paper_leverage
    _paper_leverage = float(value) if value is not None else None


def get_paper_wallet_pct():
    return _paper_wallet_pct


def set_paper_wallet_pct(value: float or None):
    global _paper_wallet_pct
    _paper_wallet_pct = float(value) if value is not None else None


def get_paper_hidden_trade_keys():
    """None = chưa đồng bộ server; list = danh sách trade_key ẩn."""
    if _paper_hidden_trade_keys is None:
        return None
    return list(_paper_hidden_trade_keys)


def set_paper_hidden_trade_keys(keys):
    """keys=None → legacy (không ép client). keys=list → thay toàn bộ danh sách ẩn."""
    global _paper_hidden_trade_keys
    if keys is None:
        _paper_hidden_trade_keys = None
        return
    _paper_hidden_trade_keys = _normalize_hidden_trade_keys_list(keys)


def get_paper2_hidden_trade_keys():
    if _paper2_hidden_trade_keys is None:
        return None
    return list(_paper2_hidden_trade_keys)


def set_paper2_hidden_trade_keys(keys):
    global _paper2_hidden_trade_keys
    if keys is None:
        _paper2_hidden_trade_keys = None
        return
    _paper2_hidden_trade_keys = _normalize_hidden_trade_keys_list(keys)


def _normalize_hidden_trade_keys_list(keys) -> list:
    if not keys:
        return []
    out = []
    seen = set()
    for x in keys:
        s = str(x).strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def paper_start(initial_capital: float):
    """Gọi khi bấm Kích hoạt: chỉ start/resume bot, không xóa lịch sử lệnh."""
    global _paper_initial_capital, _paper_balance, _paper_started_at, _paper_status
    global _paper_open_trade
    _paper_open_trade = None
    _paper_status = "running"
    if _paper_started_at is None:
        _paper_initial_capital = float(initial_capital)
        _paper_balance = float(initial_capital)
        _paper_started_at = datetime.now(_tz_app)
    else:
        _paper_initial_capital = float(initial_capital) if initial_capital and initial_capital > 0 else _paper_initial_capital


def _clear_extra_pairs(slot: int):
    """[2026-12-30] Xóa toàn bộ lịch sử Paper → các cặp thêm (bot/paper_pairs.py) cũng bỏ lệnh mở + circuit breaker."""
    try:
        from bot import paper_pairs
        paper_pairs.clear_slot(slot)
    except Exception:
        pass


def paper_clear_history():
    """Gọi khi bấm Xóa toàn bộ: xóa toàn bộ lịch sử lệnh, reset về trạng thái ban đầu."""
    _clear_extra_pairs(1)
    global _paper_trades, _paper_last_trade, _paper_open_trade
    global _paper_initial_capital, _paper_balance, _paper_started_at, _paper_status
    global _paper_hidden_trade_keys
    _paper_trades = []
    _paper_last_trade = None
    _paper_open_trade = None
    _paper_started_at = None
    _paper_status = "stopped"
    _paper_balance = _paper_initial_capital if _paper_initial_capital else 0
    _paper_hidden_trade_keys = []


def paper_pause():
    global _paper_status
    _paper_status = "paused"


def paper_stop():
    global _paper_status
    _paper_status = "stopped"


# ---------- Paper trade 2 ----------
def set_paper2_initial_capital(value: float):
    global _paper2_initial_capital
    _paper2_initial_capital = value


def get_paper2_initial_capital() -> float:
    return _paper2_initial_capital


def set_paper2_balance(value: float):
    global _paper2_balance
    _paper2_balance = value


def get_paper2_balance() -> float:
    return _paper2_balance


def set_paper2_started_at(dt: datetime or None):
    global _paper2_started_at
    _paper2_started_at = dt


def get_paper2_started_at():
    return _paper2_started_at


def set_paper2_status(value: str):
    global _paper2_status
    if value in ("stopped", "running", "paused"):
        _paper2_status = value


def get_paper2_status() -> str:
    return _paper2_status


def set_paper2_open_trade(trade: dict or None):
    global _paper2_open_trade
    _paper2_open_trade = trade


def get_paper2_open_trade():
    return _paper2_open_trade


def append_paper2_trade(trade: dict):
    global _paper2_trades
    _paper2_trades.append(trade)


def get_paper2_trades():
    return list(_paper2_trades)


def restore_paper2_trades(trades: list):
    global _paper2_trades
    _paper2_trades = list(trades) if trades else []


def set_paper2_last_trade(trade: dict or None):
    global _paper2_last_trade
    _paper2_last_trade = trade


def get_paper2_last_trade():
    return _paper2_last_trade


def get_paper2_leverage():
    return _paper2_leverage


def set_paper2_leverage(value: float or None):
    global _paper2_leverage
    _paper2_leverage = float(value) if value is not None else None


def get_paper2_wallet_pct():
    return _paper2_wallet_pct


def set_paper2_wallet_pct(value: float or None):
    global _paper2_wallet_pct
    _paper2_wallet_pct = float(value) if value is not None else None


def get_paper2_lookback_trades():
    """None → bot dùng settings.LOOKBACK_TRADES. Đơn vị: số lệnh (lookback), không phải số nến."""
    return _paper2_lookback_trades


def set_paper2_lookback_trades(value):
    global _paper2_lookback_trades
    if value is None:
        _paper2_lookback_trades = None
    else:
        _paper2_lookback_trades = int(value)


def paper2_start(initial_capital: float):
    global _paper2_initial_capital, _paper2_balance, _paper2_started_at, _paper2_status
    global _paper2_open_trade
    _paper2_open_trade = None
    _paper2_status = "running"
    if _paper2_started_at is None:
        _paper2_initial_capital = float(initial_capital)
        _paper2_balance = float(initial_capital)
        _paper2_started_at = datetime.now(_tz_app)
    else:
        _paper2_initial_capital = float(initial_capital) if initial_capital and initial_capital > 0 else _paper2_initial_capital


def paper2_clear_history():
    _clear_extra_pairs(2)
    global _paper2_trades, _paper2_last_trade, _paper2_open_trade
    global _paper2_initial_capital, _paper2_balance, _paper2_started_at, _paper2_status
    global _paper2_hidden_trade_keys
    _paper2_trades = []
    _paper2_last_trade = None
    _paper2_open_trade = None
    _paper2_started_at = None
    _paper2_status = "stopped"
    _paper2_balance = _paper2_initial_capital if _paper2_initial_capital else 0
    _paper2_hidden_trade_keys = []


def paper2_pause():
    global _paper2_status
    _paper2_status = "paused"


def paper2_stop():
    global _paper2_status
    _paper2_status = "stopped"


def _cycle_json(info):
    """Chu kỳ ngày PP5 → dict JSON được (ngày dạng ISO)."""
    if not info:
        return None
    out = dict(info)
    d = out.get("day")
    if d is not None and hasattr(d, "isoformat"):
        out["day"] = d.isoformat()
    return out


def to_status_dict():
    """Dict cho web/Telegram. Ưu tiên paper trade."""
    pos = get_position()
    started = get_bot_started_at()
    # Paper
    paper_started = get_paper_started_at()
    paper_trades = get_paper_trades()
    n = len(paper_trades)
    wins = sum(1 for t in paper_trades if float(t.get("profit", 0)) > 0)
    long_ct = sum(1 for t in paper_trades if str(t.get("side", "")).upper() == "LONG")
    short_ct = n - long_ct
    winrate = (wins / n * 100.0) if n else 0.0

    paper2_trades = get_paper2_trades()
    n2 = len(paper2_trades)
    wins2 = sum(1 for t in paper2_trades if float(t.get("profit", 0)) > 0)
    long_ct2 = sum(1 for t in paper2_trades if str(t.get("side", "")).upper() == "LONG")
    short_ct2 = n2 - long_ct2
    winrate2 = (wins2 / n2 * 100.0) if n2 else 0.0
    paper2_started = get_paper2_started_at()

    paper3_trades = get_paper3_trades()
    n3 = len(paper3_trades)
    wins3 = sum(1 for t in paper3_trades if float(t.get("profit", 0)) > 0)
    long_ct3 = sum(1 for t in paper3_trades if str(t.get("side", "")).upper() == "LONG")
    short_ct3 = n3 - long_ct3
    winrate3 = (wins3 / n3 * 100.0) if n3 else 0.0
    paper3_started = get_paper3_started_at()

    paper4_trades = get_paper4_trades()
    n4 = len(paper4_trades)
    wins4 = sum(1 for t in paper4_trades if float(t.get("profit", 0)) > 0)
    long_ct4 = sum(1 for t in paper4_trades if str(t.get("side", "")).upper() == "LONG")
    short_ct4 = n4 - long_ct4
    winrate4 = (wins4 / n4 * 100.0) if n4 else 0.0
    paper4_started = get_paper4_started_at()

    paper5_trades = get_paper5_trades()
    n5 = len(paper5_trades)
    wins5 = sum(1 for t in paper5_trades if float(t.get("profit", 0)) > 0)
    long_ct5 = sum(1 for t in paper5_trades if str(t.get("side", "")).upper() == "LONG")
    short_ct5 = n5 - long_ct5
    winrate5 = (wins5 / n5 * 100.0) if n5 else 0.0
    paper5_started = get_paper5_started_at()

    try:
        from config import settings as _fee_cfg
        from bot.paper_fees import slot_total_fees_usdt, linear_taker_fee_usdt

        _tf = float(getattr(_fee_cfg, "TAKER_FEE", 0.0004))
        _paper_total_fees = slot_total_fees_usdt(paper_trades, get_paper_open_trade(), _tf)
        _paper2_total_fees = slot_total_fees_usdt(paper2_trades, get_paper2_open_trade(), _tf)
        _paper3_total_fees = slot_total_fees_usdt(paper3_trades, get_paper3_open_trade(), _tf)
        _paper4_total_fees = slot_total_fees_usdt(paper4_trades, get_paper4_open_trade(), _tf)
        _paper5_total_fees = slot_total_fees_usdt(paper5_trades, get_paper5_open_trade(), _tf)

        # True net PNL = profit (raw - exit_fee) - entry_fee per trade
        def _net_pnl(trades, tf):
            return sum(
                float(t.get("profit", 0)) - linear_taker_fee_usdt(
                    float(t.get("size", 0)), float(t.get("entry_price", 0)), tf
                )
                for t in trades
            )
        total_pnl = _net_pnl(paper_trades, _tf)
        total_pnl2 = _net_pnl(paper2_trades, _tf)
        total_pnl3 = _net_pnl(paper3_trades, _tf)
        total_pnl4 = _net_pnl(paper4_trades, _tf)
        total_pnl5 = _net_pnl(paper5_trades, _tf)
    except Exception:
        _paper_total_fees = 0.0
        _paper2_total_fees = 0.0
        _paper3_total_fees = 0.0
        _paper4_total_fees = 0.0
        _paper5_total_fees = 0.0
        total_pnl = sum(float(t.get("profit", 0)) for t in paper_trades)
        total_pnl2 = sum(float(t.get("profit", 0)) for t in paper2_trades)
        total_pnl3 = sum(float(t.get("profit", 0)) for t in paper3_trades)
        total_pnl4 = sum(float(t.get("profit", 0)) for t in paper4_trades)
        total_pnl5 = sum(float(t.get("profit", 0)) for t in paper5_trades)

    return {
        "balance": get_balance(),
        "position": pos,
        "last_trade": get_last_trade(),
        "trades_today_count": len(get_trades_today()),
        "bot_started_at": started.isoformat() if started else None,
        "stop_requested": is_stop_requested(),
        # Paper (phương pháp 1)
        "paper_initial_capital": get_paper_initial_capital(),
        "paper_balance": get_paper_balance(),
        "paper_started_at": paper_started.isoformat() if paper_started else None,
        "paper_status": get_paper_status(),
        "paper_open_trade": get_paper_open_trade(),
        "paper_trades": paper_trades,
        "paper_last_trade": get_paper_last_trade(),
        "paper_trades_count": n,
        "paper_winrate": round(winrate, 2),
        "paper_total_pnl": round(total_pnl, 2),
        "paper_total_fees": _paper_total_fees,
        "paper_long_count": long_ct,
        "paper_short_count": short_ct,
        "paper_leverage": _paper_leverage,
        "paper_wallet_pct": _paper_wallet_pct,
        "paper_hidden_trade_keys": get_paper_hidden_trade_keys(),
        # Paper 2 (phương pháp 2)
        "paper2_initial_capital": get_paper2_initial_capital(),
        "paper2_balance": get_paper2_balance(),
        "paper2_started_at": paper2_started.isoformat() if paper2_started else None,
        "paper2_status": get_paper2_status(),
        "paper2_open_trade": get_paper2_open_trade(),
        "paper2_trades": paper2_trades,
        "paper2_last_trade": get_paper2_last_trade(),
        "paper2_trades_count": n2,
        "paper2_winrate": round(winrate2, 2),
        "paper2_total_pnl": round(total_pnl2, 2),
        "paper2_total_fees": _paper2_total_fees,
        "paper2_long_count": long_ct2,
        "paper2_short_count": short_ct2,
        "paper2_leverage": _paper2_leverage,
        "paper2_wallet_pct": _paper2_wallet_pct,
        "paper2_lookback_trades": _paper2_lookback_trades,
        "paper2_hidden_trade_keys": get_paper2_hidden_trade_keys(),
        # Paper trade 3
        "paper3_initial_capital": _paper3_initial_capital,
        "paper3_balance": _paper3_balance,
        "paper3_started_at": _paper3_started_at.isoformat() if _paper3_started_at else None,
        "paper3_status": _paper3_status,
        "paper3_open_trade": _paper3_open_trade,
        "paper3_trades": list(_paper3_trades),
        "paper3_last_trade": _paper3_last_trade,
        "paper3_trades_count": n3,
        "paper3_winrate": round(winrate3, 2),
        "paper3_total_pnl": round(total_pnl3, 2),
        "paper3_total_fees": _paper3_total_fees,
        "paper3_long_count": long_ct3,
        "paper3_short_count": short_ct3,
        "paper3_leverage": _paper3_leverage,
        "paper3_wallet_pct": _paper3_wallet_pct,
        "paper3_consecutive_losses": _paper3_consecutive_losses,
        "paper3_cb_light_until": str(_paper3_cb_light_until) if _paper3_cb_light_until else None,
        "paper3_cb_heavy_until": str(_paper3_cb_heavy_until) if _paper3_cb_heavy_until else None,
        "paper3_hidden_trade_keys": get_paper3_hidden_trade_keys(),
        # Paper trade 4
        "paper4_initial_capital": _paper4_initial_capital,
        "paper4_balance": _paper4_balance,
        "paper4_started_at": paper4_started.isoformat() if paper4_started else None,
        "paper4_status": _paper4_status,
        "paper4_open_trade": _paper4_open_trade,
        "paper4_trades": list(_paper4_trades),
        "paper4_last_trade": _paper4_last_trade,
        "paper4_trades_count": n4,
        "paper4_winrate": round(winrate4, 2),
        "paper4_total_pnl": round(total_pnl4, 2),
        "paper4_total_fees": _paper4_total_fees,
        "paper4_long_count": long_ct4,
        "paper4_short_count": short_ct4,
        "paper4_leverage": _paper4_leverage,
        "paper4_wallet_pct": _paper4_wallet_pct,
        "paper4_consecutive_losses": _paper4_consecutive_losses,
        "paper4_cb_light_until": str(_paper4_cb_light_until) if _paper4_cb_light_until else None,
        "paper4_cb_heavy_until": str(_paper4_cb_heavy_until) if _paper4_cb_heavy_until else None,
        "paper4_hidden_trade_keys": get_paper4_hidden_trade_keys(),
        # Paper trade 5 (PP5)
        "paper5_initial_capital": _paper5_initial_capital,
        "paper5_balance": _paper5_balance,
        "paper5_started_at": paper5_started.isoformat() if paper5_started else None,
        "paper5_status": _paper5_status,
        "paper5_open_trade": _paper5_open_trade,
        "paper5_trades": list(_paper5_trades),
        "paper5_last_trade": _paper5_last_trade,
        "paper5_trades_count": n5,
        "paper5_winrate": round(winrate5, 2),
        "paper5_total_pnl": round(total_pnl5, 2),
        "paper5_total_fees": _paper5_total_fees,
        "paper5_long_count": long_ct5,
        "paper5_short_count": short_ct5,
        "paper5_leverage": _paper5_leverage,
        "paper5_wallet_pct": _paper5_wallet_pct,
        "paper5_consecutive_losses": _paper5_consecutive_losses,
        "paper5_cb_light_until": str(_paper5_cb_light_until) if _paper5_cb_light_until else None,
        "paper5_cb_heavy_until": str(_paper5_cb_heavy_until) if _paper5_cb_heavy_until else None,
        "paper5_hidden_trade_keys": get_paper5_hidden_trade_keys(),
        "paper5_daily_cycle": _cycle_json(get_paper5_daily_cycle()),
    }


# ---------- Paper trade 3 ----------
_paper3_initial_capital = 0.0
_paper3_balance = 0.0
_paper3_started_at = None
_paper3_status = "stopped"
_paper3_open_trade = None
_paper3_trades = []
_paper3_last_trade = None
_paper3_leverage = None
_paper3_wallet_pct = None
_paper3_consecutive_losses = 0
_paper3_cb_light_until = None
_paper3_cb_heavy_until = None
_paper3_hidden_trade_keys = None


def get_paper3_hidden_trade_keys():
    return list(_paper3_hidden_trade_keys) if _paper3_hidden_trade_keys else []

def set_paper3_hidden_trade_keys(keys):
    global _paper3_hidden_trade_keys
    _paper3_hidden_trade_keys = list(keys) if keys else []


def set_paper3_initial_capital(value):
    global _paper3_initial_capital
    _paper3_initial_capital = float(value)

def get_paper3_initial_capital():
    return _paper3_initial_capital

def set_paper3_balance(value):
    global _paper3_balance
    _paper3_balance = float(value)

def get_paper3_balance():
    return _paper3_balance

def set_paper3_started_at(dt):
    global _paper3_started_at
    _paper3_started_at = dt

def get_paper3_started_at():
    return _paper3_started_at

def set_paper3_status(value):
    global _paper3_status
    if value in ("stopped", "running", "paused"):
        _paper3_status = value

def get_paper3_status():
    return _paper3_status

def set_paper3_open_trade(trade):
    global _paper3_open_trade
    _paper3_open_trade = trade

def get_paper3_open_trade():
    return _paper3_open_trade

def append_paper3_trade(trade):
    global _paper3_trades
    _paper3_trades.append(trade)

def get_paper3_trades():
    return list(_paper3_trades)

def restore_paper3_trades(trades):
    global _paper3_trades
    _paper3_trades = list(trades) if trades else []

def set_paper3_last_trade(trade):
    global _paper3_last_trade
    _paper3_last_trade = trade

def get_paper3_last_trade():
    return _paper3_last_trade

def get_paper3_leverage():
    return _paper3_leverage

def set_paper3_leverage(value):
    global _paper3_leverage
    _paper3_leverage = float(value) if value is not None else None

def get_paper3_wallet_pct():
    return _paper3_wallet_pct

def set_paper3_wallet_pct(value):
    global _paper3_wallet_pct
    _paper3_wallet_pct = float(value) if value is not None else None

def get_paper3_consecutive_losses():
    return _paper3_consecutive_losses

def set_paper3_consecutive_losses(v):
    global _paper3_consecutive_losses
    _paper3_consecutive_losses = int(v)

def get_paper3_cb_light_until():
    return _paper3_cb_light_until

def set_paper3_cb_light_until(dt):
    global _paper3_cb_light_until
    _paper3_cb_light_until = dt

def get_paper3_cb_heavy_until():
    return _paper3_cb_heavy_until

def set_paper3_cb_heavy_until(dt):
    global _paper3_cb_heavy_until
    _paper3_cb_heavy_until = dt

def paper3_start(initial_capital):
    global _paper3_initial_capital, _paper3_balance, _paper3_started_at, _paper3_status, _paper3_open_trade
    from datetime import datetime
    _paper3_open_trade = None
    _paper3_status = "running"
    if _paper3_started_at is None:
        _paper3_initial_capital = float(initial_capital)
        _paper3_balance = float(initial_capital)
        _paper3_started_at = datetime.now(_tz_app)
    else:
        if initial_capital and initial_capital > 0:
            _paper3_initial_capital = float(initial_capital)

def paper3_clear_history():
    _clear_extra_pairs(3)
    global _paper3_trades, _paper3_last_trade, _paper3_open_trade
    global _paper3_initial_capital, _paper3_balance, _paper3_started_at, _paper3_status
    global _paper3_consecutive_losses, _paper3_cb_light_until, _paper3_cb_heavy_until
    _paper3_trades = []
    _paper3_last_trade = None
    _paper3_open_trade = None
    _paper3_started_at = None
    _paper3_status = "stopped"
    _paper3_balance = _paper3_initial_capital if _paper3_initial_capital else 0
    _paper3_consecutive_losses = 0
    _paper3_cb_light_until = None
    _paper3_cb_heavy_until = None

def paper3_pause():
    global _paper3_status
    _paper3_status = "paused"

def paper3_stop():
    global _paper3_status
    _paper3_status = "stopped"


# ---------- Paper trade 4 (Method 4 — nâng cấp PP3) ----------
_paper4_initial_capital = 0.0
_paper4_balance = 0.0
_paper4_started_at = None
_paper4_status = "stopped"
_paper4_open_trade = None
_paper4_trades = []
_paper4_last_trade = None
_paper4_leverage = None
_paper4_wallet_pct = None
_paper4_consecutive_losses = 0
_paper4_cb_light_until = None
_paper4_cb_heavy_until = None
_paper4_hidden_trade_keys = None


def get_paper4_hidden_trade_keys():
    return list(_paper4_hidden_trade_keys) if _paper4_hidden_trade_keys else []

def set_paper4_hidden_trade_keys(keys):
    global _paper4_hidden_trade_keys
    _paper4_hidden_trade_keys = list(keys) if keys else []


def set_paper4_initial_capital(value):
    global _paper4_initial_capital
    _paper4_initial_capital = float(value)

def get_paper4_initial_capital():
    return _paper4_initial_capital

def set_paper4_balance(value):
    global _paper4_balance
    _paper4_balance = float(value)

def get_paper4_balance():
    return _paper4_balance

def set_paper4_started_at(dt):
    global _paper4_started_at
    _paper4_started_at = dt

def get_paper4_started_at():
    return _paper4_started_at

def set_paper4_status(value):
    global _paper4_status
    if value in ("stopped", "running", "paused"):
        _paper4_status = value

def get_paper4_status():
    return _paper4_status

def set_paper4_open_trade(trade):
    global _paper4_open_trade
    _paper4_open_trade = trade

def get_paper4_open_trade():
    return _paper4_open_trade

def append_paper4_trade(trade):
    global _paper4_trades
    _paper4_trades.append(trade)

def get_paper4_trades():
    return list(_paper4_trades)

def restore_paper4_trades(trades):
    global _paper4_trades
    _paper4_trades = list(trades) if trades else []

def set_paper4_last_trade(trade):
    global _paper4_last_trade
    _paper4_last_trade = trade

def get_paper4_last_trade():
    return _paper4_last_trade

def get_paper4_leverage():
    return _paper4_leverage

def set_paper4_leverage(value):
    global _paper4_leverage
    _paper4_leverage = float(value) if value is not None else None

def get_paper4_wallet_pct():
    return _paper4_wallet_pct

def set_paper4_wallet_pct(value):
    global _paper4_wallet_pct
    _paper4_wallet_pct = float(value) if value is not None else None

def get_paper4_consecutive_losses():
    return _paper4_consecutive_losses

def set_paper4_consecutive_losses(v):
    global _paper4_consecutive_losses
    _paper4_consecutive_losses = int(v)

def get_paper4_cb_light_until():
    return _paper4_cb_light_until

def set_paper4_cb_light_until(dt):
    global _paper4_cb_light_until
    _paper4_cb_light_until = dt

def get_paper4_cb_heavy_until():
    return _paper4_cb_heavy_until

def set_paper4_cb_heavy_until(dt):
    global _paper4_cb_heavy_until
    _paper4_cb_heavy_until = dt

def paper4_start(initial_capital):
    global _paper4_initial_capital, _paper4_balance, _paper4_started_at, _paper4_status, _paper4_open_trade
    from datetime import datetime
    _paper4_open_trade = None
    _paper4_status = "running"
    if _paper4_started_at is None:
        _paper4_initial_capital = float(initial_capital)
        _paper4_balance = float(initial_capital)
        _paper4_started_at = datetime.now(_tz_app)
    else:
        if initial_capital and initial_capital > 0:
            _paper4_initial_capital = float(initial_capital)

def paper4_clear_history():
    _clear_extra_pairs(4)
    global _paper4_trades, _paper4_last_trade, _paper4_open_trade
    global _paper4_initial_capital, _paper4_balance, _paper4_started_at, _paper4_status
    global _paper4_consecutive_losses, _paper4_cb_light_until, _paper4_cb_heavy_until
    _paper4_trades = []
    _paper4_last_trade = None
    _paper4_open_trade = None
    _paper4_started_at = None
    _paper4_status = "stopped"
    _paper4_balance = _paper4_initial_capital if _paper4_initial_capital else 0
    _paper4_consecutive_losses = 0
    _paper4_cb_light_until = None
    _paper4_cb_heavy_until = None

def paper4_pause():
    global _paper4_status
    _paper4_status = "paused"

def paper4_stop():
    global _paper4_status
    _paper4_status = "stopped"


# ---------- [2026-11-07] Paper trade 5 (Method 5 — PP4 + chu kỳ nến ngày) ----------
_paper5_initial_capital = 0.0
_paper5_balance = 0.0
_paper5_started_at = None
_paper5_status = "stopped"
_paper5_open_trade = None
_paper5_trades = []
_paper5_last_trade = None
_paper5_leverage = None
_paper5_wallet_pct = None
_paper5_consecutive_losses = 0
_paper5_cb_light_until = None
_paper5_cb_heavy_until = None
_paper5_hidden_trade_keys = None


def get_paper5_hidden_trade_keys():
    return list(_paper5_hidden_trade_keys) if _paper5_hidden_trade_keys else []

def set_paper5_hidden_trade_keys(keys):
    global _paper5_hidden_trade_keys
    _paper5_hidden_trade_keys = list(keys) if keys else []


def set_paper5_initial_capital(value):
    global _paper5_initial_capital
    _paper5_initial_capital = float(value)

def get_paper5_initial_capital():
    return _paper5_initial_capital

def set_paper5_balance(value):
    global _paper5_balance
    _paper5_balance = float(value)

def get_paper5_balance():
    return _paper5_balance

def set_paper5_started_at(dt):
    global _paper5_started_at
    _paper5_started_at = dt

def get_paper5_started_at():
    return _paper5_started_at

def set_paper5_status(value):
    global _paper5_status
    if value in ("stopped", "running", "paused"):
        _paper5_status = value

def get_paper5_status():
    return _paper5_status

def set_paper5_open_trade(trade):
    global _paper5_open_trade
    _paper5_open_trade = trade

def get_paper5_open_trade():
    return _paper5_open_trade

def append_paper5_trade(trade):
    global _paper5_trades
    _paper5_trades.append(trade)

def get_paper5_trades():
    return list(_paper5_trades)

def restore_paper5_trades(trades):
    global _paper5_trades
    _paper5_trades = list(trades) if trades else []

def set_paper5_last_trade(trade):
    global _paper5_last_trade
    _paper5_last_trade = trade

def get_paper5_last_trade():
    return _paper5_last_trade

def get_paper5_leverage():
    return _paper5_leverage

def set_paper5_leverage(value):
    global _paper5_leverage
    _paper5_leverage = float(value) if value is not None else None

def get_paper5_wallet_pct():
    return _paper5_wallet_pct

def set_paper5_wallet_pct(value):
    global _paper5_wallet_pct
    _paper5_wallet_pct = float(value) if value is not None else None

def get_paper5_consecutive_losses():
    return _paper5_consecutive_losses

def set_paper5_consecutive_losses(v):
    global _paper5_consecutive_losses
    _paper5_consecutive_losses = int(v)

def get_paper5_cb_light_until():
    return _paper5_cb_light_until

def set_paper5_cb_light_until(dt):
    global _paper5_cb_light_until
    _paper5_cb_light_until = dt

def get_paper5_cb_heavy_until():
    return _paper5_cb_heavy_until

def set_paper5_cb_heavy_until(dt):
    global _paper5_cb_heavy_until
    _paper5_cb_heavy_until = dt

def paper5_start(initial_capital):
    global _paper5_initial_capital, _paper5_balance, _paper5_started_at, _paper5_status, _paper5_open_trade
    from datetime import datetime
    _paper5_open_trade = None
    _paper5_status = "running"
    if _paper5_started_at is None:
        _paper5_initial_capital = float(initial_capital)
        _paper5_balance = float(initial_capital)
        _paper5_started_at = datetime.now(_tz_app)
    else:
        if initial_capital and initial_capital > 0:
            _paper5_initial_capital = float(initial_capital)

def paper5_clear_history():
    _clear_extra_pairs(5)
    global _paper5_trades, _paper5_last_trade, _paper5_open_trade
    global _paper5_initial_capital, _paper5_balance, _paper5_started_at, _paper5_status
    global _paper5_consecutive_losses, _paper5_cb_light_until, _paper5_cb_heavy_until
    _paper5_trades = []
    _paper5_last_trade = None
    _paper5_open_trade = None
    _paper5_started_at = None
    _paper5_status = "stopped"
    _paper5_balance = _paper5_initial_capital if _paper5_initial_capital else 0
    _paper5_consecutive_losses = 0
    _paper5_cb_light_until = None
    _paper5_cb_heavy_until = None

def paper5_pause():
    global _paper5_status
    _paper5_status = "paused"

def paper5_stop():
    global _paper5_status
    _paper5_status = "stopped"


# Chu kỳ nến ngày PP5 gần nhất (vòng lặp paper ghi vào, web/Telegram hiển thị; không lưu file)
_paper5_daily_cycle = None

def set_paper5_daily_cycle(info):
    global _paper5_daily_cycle
    _paper5_daily_cycle = dict(info) if info else None

def get_paper5_daily_cycle():
    return dict(_paper5_daily_cycle) if _paper5_daily_cycle else None
