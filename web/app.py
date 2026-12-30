# -*- coding: utf-8 -*-
"""Flask: trang Paper trade (giống GUI backtest) + API status / paper start-pause-stop."""

import sys
from pathlib import Path

_root = Path(__file__).resolve().parents[1]
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

import copy
import csv
import gzip
import io
import threading
import time
from flask import Flask, jsonify, request, render_template, Response, redirect, url_for

from bot.paper_fees import closed_trade_fee_entry_exit_usdt, linear_taker_fee_usdt
from bot.paper_rescale import apply_new_initial_with_volumetric_rescale
from bot.paper_ledger_audit import (
    infer_initial_capital as _infer_initial_capital,
    paper_ledger_meta as _paper_ledger_meta,
    reconcile_trades as _reconcile_trades,
    trade_key_closed as _trade_key_closed,
)
from datetime import datetime, timezone
try:
    from config import settings as _app_settings
    _tz_app = getattr(_app_settings, "GMT7", timezone.utc)
except Exception:
    _tz_app = timezone.utc

_web_dir = Path(__file__).resolve().parent
app = Flask(
    __name__,
    template_folder=str(_web_dir / "templates"),
    static_folder=str(_web_dir / "static"),
    static_url_path="/static",
)

# Nén gzip JSON/HTML/JS/CSS (danh sách lệnh có thể vài trăm KB) — tải nhanh hơn nhiều qua mạng chậm.
_GZIP_TYPES = ("application/json", "text/html", "text/css", "application/javascript", "text/javascript")


@app.before_request
def _invalidate_status_cache_on_write():
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        _STATUS_CACHE["t"] = 0.0


@app.after_request
def _gzip_response(resp):
    try:
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            _STATUS_CACHE["t"] = 0.0
        if (
            resp.direct_passthrough
            or resp.status_code != 200
            or "gzip" not in (request.headers.get("Accept-Encoding") or "").lower()
            or resp.headers.get("Content-Encoding")
            or resp.mimetype not in _GZIP_TYPES
        ):
            return resp
        data = resp.get_data()
        if len(data) < 1024:
            return resp
        resp.set_data(gzip.compress(data, compresslevel=5))
        resp.headers["Content-Encoding"] = "gzip"
        resp.headers.add("Vary", "Accept-Encoding")
    except Exception:
        pass
    return resp


# Trang trade thật /live (đăng nhập bằng LIVE_ADMIN_PASSWORD). Lỗi ở đây không được làm hỏng web paper.
_LIVE_WEB_OK = False
try:
    from web.live_routes import init_app as _init_live_web
    _init_live_web(app)
    _LIVE_WEB_OK = True
except Exception as _live_err:
    print("[LIVE] Không bật được trang /live:", _live_err)

# [2026-11-21] Trang Chiến lược (kho đĩa) + trang Backtest riêng
from web.disk_routes import bp as _disk_bp
app.register_blueprint(_disk_bp)
from web.backup_routes import bp as _backup_bp  # [2026-12-30] tab Sao lưu
app.register_blueprint(_backup_bp)
from web.paper_pair_routes import bp as _pair_bp  # [2026-12-30] nhiều cặp cho Paper 1–5
app.register_blueprint(_pair_bp)


@app.context_processor
def _inject_paper_menu():
    """[2026-12-30] Menu dropdown Paper: các pp thêm từ Chiến lược (đã in_paper) + trạng thái."""
    try:
        from bot import disk_paper
        from strategy import disks
        items = []
        for did in disk_paper.in_paper_ids():
            d = disks.find_disk(did)
            if d is not None:
                items.append({"id": did, "short": d.to_public().get("short"), "name": d.name, "status": disk_paper.slot(did).get("status")})
        from flask import session
        from web.live_routes import _logged_in
        adm = bool(_logged_in())
        from config import settings as _st
        return {"paper_disk_menu": items, "pp_admin": adm, "pp_csrf": session.get("csrf", "") if adm else "",
                "pp_primary": str(_st.SYMBOL).upper()}
    except Exception:
        return {"paper_disk_menu": [], "pp_admin": False, "pp_csrf": "", "pp_primary": "BTCUSDT"}


def _serialize(obj):
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {k: _serialize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_serialize(x) for x in obj]
    return obj


def _float_or_none_api(v):
    try:
        x = float(v)
        if x != x:
            return None
        return x
    except (TypeError, ValueError):
        return None


def _hidden_trade_keys_from_request():
    """Đọc JSON body cho API lưu danh sách lệnh ẩn (trade_key). Trả (list|None, error_str|None)."""
    data = request.get_json(force=True, silent=True) or {}
    raw = data.get("trade_keys")
    if raw is None:
        raw = data.get("keys")
    if raw is None:
        return None, "Thiếu trade_keys (mảng các trade_key cần ẩn)"
    if not isinstance(raw, list):
        return None, "trade_keys phải là mảng"
    return raw, None


def _pct_change_bands_to_json(bands):
    """Chuẩn hóa kết quả build_pct_change_avg_bands cho JSON (giống idea_for_update/api_demo)."""
    trades = []
    for t in bands.get("trades", []) or []:
        trades.append(
            {
                "side": t.get("side"),
                "entry_time": _serialize(t.get("entry_time")),
                "exit_time": _serialize(t.get("exit_time")),
                "entry_open": _float_or_none_api(t.get("entry_open")),
                "exit_close": _float_or_none_api(t.get("exit_close")),
                "pct_change": _float_or_none_api(t.get("pct_change")),
            }
        )

    def _line_to_json(line):
        out = []
        for x in line or []:
            out.append(
                {
                    "time": _serialize(x.get("time")),
                    "value": _float_or_none_api(x.get("value")),
                }
            )
        return out

    lines = bands.get("lines") or {}
    return {
        "trade_count": int(bands.get("trade_count", 0)),
        "avg_signed_pct": _float_or_none_api(bands.get("avg_signed_pct")),
        "avg_abs_pct": _float_or_none_api(bands.get("avg_abs_pct")),
        "band_half_width_pct": _float_or_none_api(bands.get("band_half_width_pct")),
        "band_half_width_usdt": _float_or_none_api(bands.get("band_half_width_usdt")),
        "current_close": _float_or_none_api(bands.get("current_close")),
        "upper": _float_or_none_api(bands.get("upper")),
        "mid": _float_or_none_api(bands.get("mid")),
        "lower": _float_or_none_api(bands.get("lower")),
        "lines": {
            "upper": _line_to_json(lines.get("upper", [])),
            "mid": _line_to_json(lines.get("mid", [])),
            "lower": _line_to_json(lines.get("lower", [])),
        },
        "trades": trades,
    }


_STATUS_CACHE = {"t": 0.0, "d": None}
_STATUS_LOCK = threading.Lock()
_STATUS_TTL = 1.0


def get_status():
    """Trạng thái paper; tính lại tối đa 1 lần/giây (nhiều tab + /api/orders mỗi giây dùng chung)."""
    with _STATUS_LOCK:
        now = time.monotonic()
        if _STATUS_CACHE["d"] is None or now - _STATUS_CACHE["t"] >= _STATUS_TTL:
            _STATUS_CACHE["d"] = _compute_status()
            _STATUS_CACHE["t"] = 0.0 if _STATUS_CACHE["d"].get("error") else now
        return copy.copy(_STATUS_CACHE["d"])


def _compute_status():
    try:
        from bot import state
        d = state.to_status_dict()
        d["bot_started_at"] = str(d["bot_started_at"]) if d.get("bot_started_at") else None
        d["paper_started_at"] = str(d["paper_started_at"]) if d.get("paper_started_at") else None
        if d.get("paper_last_trade"):
            d["paper_last_trade"] = _serialize(d["paper_last_trade"])
        if d.get("paper_open_trade"):
            d["paper_open_trade"] = _serialize(d["paper_open_trade"])
        d["paper_trades"] = _serialize(d.get("paper_trades", []))
        d["paper2_started_at"] = str(d["paper2_started_at"]) if d.get("paper2_started_at") else None
        if d.get("paper2_last_trade"):
            d["paper2_last_trade"] = _serialize(d["paper2_last_trade"])
        if d.get("paper2_open_trade"):
            d["paper2_open_trade"] = _serialize(d["paper2_open_trade"])
        d["paper2_trades"] = _serialize(d.get("paper2_trades", []))
        for _p in ("paper3", "paper4", "paper5"):
            d[_p + "_started_at"] = str(d[_p + "_started_at"]) if d.get(_p + "_started_at") else None
            if d.get(_p + "_last_trade"):
                d[_p + "_last_trade"] = _serialize(d[_p + "_last_trade"])
            if d.get(_p + "_open_trade"):
                d[_p + "_open_trade"] = _serialize(d[_p + "_open_trade"])
            d[_p + "_trades"] = _serialize(d.get(_p + "_trades", []))
        if d.get("last_trade"):
            d["last_trade"] = _serialize(d["last_trade"])
        return d
    except Exception as e:
        return {"error": str(e)}


def _html_no_cache(template, **kwargs):
    """HTML không cache để sau deploy, F5 luôn lấy bản mới."""
    resp = app.make_response(render_template(template, **kwargs))
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp


@app.route("/")
def index():
    return redirect(url_for("page_paper"))


@app.route("/paper")
def page_paper():
    return _html_no_cache("paper.html", nav_active="paper")


@app.route("/paper2")
def page_paper2():
    return _html_no_cache("paper2.html", nav_active="paper2")


@app.route("/chart")
def page_chart():
    return _html_no_cache("chart.html", nav_active="chart")


@app.route("/real")
def page_real():
    if _LIVE_WEB_OK:
        return redirect(url_for("live.page"))
    return _html_no_cache("real.html", nav_active="real")

@app.route("/paper3")
def page_paper3():
    return _html_no_cache("paper3.html", nav_active="paper3")


@app.route("/paper4")
def page_paper4():
    return _html_no_cache("paper4.html", nav_active="paper4")


@app.route("/paper5")
def page_paper5():
    return _html_no_cache("paper5.html", nav_active="paper5")


@app.route("/backtest7")
def page_backtest7():
    """[2026-11-20] PP7 chỉ có backtest (không có paper/live): trang riêng chỉ gồm khung backtest."""
    from config import settings as _cfg
    return _html_no_cache("backtest7.html", nav_active="backtest7", risk_pct=float(_cfg.M7_RISK_PCT),
                          atr_mult=float(_cfg.M7_ATR4H_MULT))


def _save_paper_state_silent():
    try:
        from bot.paper_persistence import save_paper_state
        save_paper_state()
    except Exception:
        pass


@app.route("/api/paper3/hidden-trade-keys", methods=["POST"])
def api_paper3_hidden_trade_keys():
    try:
        raw, err = _hidden_trade_keys_from_request()
        if err:
            return jsonify({"ok": False, "error": err}), 400
        from bot import state as _st
        _st.set_paper3_hidden_trade_keys(raw)
        _save_paper_state_silent()
        return jsonify({"ok": True, "paper3_hidden_trade_keys": _st.get_paper3_hidden_trade_keys()})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/paper4/hidden-trade-keys", methods=["POST"])
def api_paper4_hidden_trade_keys():
    try:
        raw, err = _hidden_trade_keys_from_request()
        if err:
            return jsonify({"ok": False, "error": err}), 400
        from bot import state as _st
        _st.set_paper4_hidden_trade_keys(raw)
        _save_paper_state_silent()
        return jsonify({"ok": True, "paper4_hidden_trade_keys": _st.get_paper4_hidden_trade_keys()})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/paper4/start", methods=["POST"])
def api_paper4_start():
    data = request.get_json(silent=True) or {}
    try:
        capital = float(data.get("initial_capital", 0))
    except (ValueError, TypeError):
        return jsonify({"error": "Vốn không hợp lệ"}), 400
    if capital <= 0:
        return jsonify({"error": "Vốn phải > 0"}), 400
    import bot.state as state
    state.paper4_start(capital)
    _save_paper_state_silent()
    return jsonify({"ok": True, "paper4_status": state.get_paper4_status(), "paper4_balance": state.get_paper4_balance()})


@app.route("/api/paper4/set-initial-capital", methods=["POST"])
def api_paper4_set_initial_capital():
    data = request.get_json(silent=True) or {}
    try:
        capital = float(data.get("initial_capital", 0))
    except (ValueError, TypeError):
        return jsonify({"error": "Vốn không hợp lệ"}), 400
    if capital <= 0:
        return jsonify({"error": "Vốn phải > 0"}), 400
    import bot.state as state
    state.set_paper4_initial_capital(capital)
    state.set_paper4_balance(capital)
    _save_paper_state_silent()
    return jsonify({"ok": True, "paper4_initial_capital": capital, "paper4_balance": state.get_paper4_balance()})


@app.route("/api/paper4/clear-history", methods=["POST"])
def api_paper4_clear_history():
    import bot.state as state
    state.paper4_clear_history()
    _save_paper_state_silent()
    return jsonify({"ok": True})


@app.route("/api/paper4/pause", methods=["POST"])
def api_paper4_pause():
    import bot.state as state
    state.paper4_pause()
    _save_paper_state_silent()
    return jsonify({"ok": True, "paper4_status": state.get_paper4_status()})


@app.route("/api/paper4/stop", methods=["POST"])
def api_paper4_stop():
    import bot.state as state
    state.paper4_stop()
    _save_paper_state_silent()
    return jsonify({"ok": True, "paper4_status": state.get_paper4_status()})


@app.route("/api/paper4/capital-rules", methods=["POST"])
def api_paper4_capital_rules():
    import bot.state as state
    data = request.get_json(silent=True) or {}
    leverage = data.get("leverage")
    wallet_pct = data.get("wallet_pct")
    errors = []
    if leverage is not None:
        try:
            lv = float(leverage)
            if lv < 1 or lv > 125:
                errors.append("Đòn bẩy phải 1–125")
            else:
                state.set_paper4_leverage(lv)
        except (ValueError, TypeError):
            errors.append("Đòn bẩy không hợp lệ")
    if wallet_pct is not None:
        try:
            wp = float(wallet_pct)
            if wp <= 0 or wp > 100:
                errors.append("% vốn phải 1–100")
            else:
                state.set_paper4_wallet_pct(wp / 100.0 if wp > 1 else wp)
        except (ValueError, TypeError):
            errors.append("% vốn không hợp lệ")
    if errors:
        return jsonify({"error": "; ".join(errors)}), 400
    _save_paper_state_silent()
    return jsonify({"ok": True, "paper4_leverage": state.get_paper4_leverage(), "paper4_wallet_pct": state.get_paper4_wallet_pct()})


@app.route("/api/paper4/close", methods=["POST"])
def api_paper4_close():
    import bot.state as state
    data = request.get_json(silent=True) or {}
    trade_id = data.get("trade_id")
    open_trade = state.get_paper4_open_trade()
    if open_trade is None:
        return jsonify({"error": "Không có lệnh mở"}), 400
    if trade_id and str(open_trade.get("id")) != str(trade_id):
        return jsonify({"error": "ID lệnh không khớp"}), 400
    # Đóng thủ công theo giá thị trường hiện tại (fallback giá vào nếu không lấy được giá)
    entry = float(open_trade.get("entry_price") or 0)
    size = float(open_trade.get("size") or 0)
    side = str(open_trade.get("side", "")).upper()
    exit_px = entry
    try:
        from config import settings as _cfg
        client = _get_client()
        df = client.get_klines(_cfg.SYMBOL, "1m", 1)
        if not df.empty:
            exit_px = float(df["close"].iloc[-1])
    except Exception:
        pass
    pnl_raw = (exit_px - entry) * size if side == "LONG" else (entry - exit_px) * size
    try:
        from config import settings as _cfg2
        fee_out = linear_taker_fee_usdt(size, exit_px, float(getattr(_cfg2, "TAKER_FEE", 0.0004)))
    except Exception:
        fee_out = 0.0
    profit = pnl_raw - fee_out
    balance = state.get_paper4_balance()
    open_trade["exit_time"] = datetime.now(_tz_app)
    open_trade["exit_price"] = exit_px
    open_trade["exit_reason"] = "manual_close"
    open_trade["profit"] = profit
    open_trade["capital_before"] = balance
    open_trade["capital_after"] = balance + profit
    state.append_paper4_trade(open_trade)
    state.set_paper4_last_trade(open_trade)
    state.set_paper4_open_trade(None)
    state.set_paper4_balance(balance + profit)
    _save_paper_state_silent()
    return jsonify({"ok": True, "profit": round(profit, 2), "exit_price": exit_px})


# ---------- [2026-11-07] Paper trade 5 (PP5 = PP4 + chu kỳ nến ngày): API giống Paper 4 ----------
@app.route("/api/paper5/hidden-trade-keys", methods=["POST"])
def api_paper5_hidden_trade_keys():
    try:
        raw, err = _hidden_trade_keys_from_request()
        if err:
            return jsonify({"ok": False, "error": err}), 400
        from bot import state as _st
        _st.set_paper5_hidden_trade_keys(raw)
        _save_paper_state_silent()
        return jsonify({"ok": True, "paper5_hidden_trade_keys": _st.get_paper5_hidden_trade_keys()})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/paper5/start", methods=["POST"])
def api_paper5_start():
    data = request.get_json(silent=True) or {}
    try:
        capital = float(data.get("initial_capital", 0))
    except (ValueError, TypeError):
        return jsonify({"error": "Vốn không hợp lệ"}), 400
    if capital <= 0:
        return jsonify({"error": "Vốn phải > 0"}), 400
    import bot.state as state
    state.paper5_start(capital)
    _save_paper_state_silent()
    return jsonify({"ok": True, "paper5_status": state.get_paper5_status(), "paper5_balance": state.get_paper5_balance()})


@app.route("/api/paper5/set-initial-capital", methods=["POST"])
def api_paper5_set_initial_capital():
    data = request.get_json(silent=True) or {}
    try:
        capital = float(data.get("initial_capital", 0))
    except (ValueError, TypeError):
        return jsonify({"error": "Vốn không hợp lệ"}), 400
    if capital <= 0:
        return jsonify({"error": "Vốn phải > 0"}), 400
    import bot.state as state
    state.set_paper5_initial_capital(capital)
    state.set_paper5_balance(capital)
    _save_paper_state_silent()
    return jsonify({"ok": True, "paper5_initial_capital": capital, "paper5_balance": state.get_paper5_balance()})


@app.route("/api/paper5/clear-history", methods=["POST"])
def api_paper5_clear_history():
    import bot.state as state
    state.paper5_clear_history()
    _save_paper_state_silent()
    return jsonify({"ok": True})


@app.route("/api/paper5/pause", methods=["POST"])
def api_paper5_pause():
    import bot.state as state
    state.paper5_pause()
    _save_paper_state_silent()
    return jsonify({"ok": True, "paper5_status": state.get_paper5_status()})


@app.route("/api/paper5/stop", methods=["POST"])
def api_paper5_stop():
    import bot.state as state
    state.paper5_stop()
    _save_paper_state_silent()
    return jsonify({"ok": True, "paper5_status": state.get_paper5_status()})


@app.route("/api/paper5/capital-rules", methods=["POST"])
def api_paper5_capital_rules():
    import bot.state as state
    data = request.get_json(silent=True) or {}
    leverage = data.get("leverage")
    wallet_pct = data.get("wallet_pct")
    errors = []
    if leverage is not None:
        try:
            lv = float(leverage)
            if lv < 1 or lv > 125:
                errors.append("Đòn bẩy phải 1–125")
            else:
                state.set_paper5_leverage(lv)
        except (ValueError, TypeError):
            errors.append("Đòn bẩy không hợp lệ")
    if wallet_pct is not None:
        try:
            wp = float(wallet_pct)
            if wp <= 0 or wp > 100:
                errors.append("% vốn phải 1–100")
            else:
                state.set_paper5_wallet_pct(wp / 100.0 if wp > 1 else wp)
        except (ValueError, TypeError):
            errors.append("% vốn không hợp lệ")
    if errors:
        return jsonify({"error": "; ".join(errors)}), 400
    _save_paper_state_silent()
    return jsonify({"ok": True, "paper5_leverage": state.get_paper5_leverage(), "paper5_wallet_pct": state.get_paper5_wallet_pct()})


@app.route("/api/paper5/close", methods=["POST"])
def api_paper5_close():
    import bot.state as state
    data = request.get_json(silent=True) or {}
    trade_id = data.get("trade_id")
    open_trade = state.get_paper5_open_trade()
    if open_trade is None:
        return jsonify({"error": "Không có lệnh mở"}), 400
    if trade_id and str(open_trade.get("id")) != str(trade_id):
        return jsonify({"error": "ID lệnh không khớp"}), 400
    # Đóng thủ công theo giá thị trường hiện tại (fallback giá vào nếu không lấy được giá)
    entry = float(open_trade.get("entry_price") or 0)
    size = float(open_trade.get("size") or 0)
    side = str(open_trade.get("side", "")).upper()
    exit_px = entry
    try:
        from config import settings as _cfg
        client = _get_client()
        df = client.get_klines(_cfg.SYMBOL, "1m", 1)
        if not df.empty:
            exit_px = float(df["close"].iloc[-1])
    except Exception:
        pass
    pnl_raw = (exit_px - entry) * size if side == "LONG" else (entry - exit_px) * size
    try:
        from config import settings as _cfg2
        fee_out = linear_taker_fee_usdt(size, exit_px, float(getattr(_cfg2, "TAKER_FEE", 0.0004)))
    except Exception:
        fee_out = 0.0
    profit = pnl_raw - fee_out
    balance = state.get_paper5_balance()
    open_trade["exit_time"] = datetime.now(_tz_app)
    open_trade["exit_price"] = exit_px
    open_trade["exit_reason"] = "manual_close"
    open_trade["profit"] = profit
    open_trade["capital_before"] = balance
    open_trade["capital_after"] = balance + profit
    state.append_paper5_trade(open_trade)
    state.set_paper5_last_trade(open_trade)
    state.set_paper5_open_trade(None)
    state.set_paper5_balance(balance + profit)
    _save_paper_state_silent()
    return jsonify({"ok": True, "profit": round(profit, 2), "exit_price": exit_px})



@app.route("/api/paper3/start", methods=["POST"])
def api_paper3_start():
    from flask import request, jsonify
    data = request.get_json(silent=True) or {}
    try:
        capital = float(data.get("initial_capital", 0))
    except (ValueError, TypeError):
        return jsonify({"error": "Vốn không hợp lệ"}), 400
    if capital <= 0:
        return jsonify({"error": "Vốn phải > 0"}), 400
    import bot.state as state
    state.paper3_start(capital)
    _save_paper_state_silent()
    return jsonify({"ok": True, "paper3_status": state.get_paper3_status(), "paper3_balance": state.get_paper3_balance()})

@app.route("/api/paper3/set-initial-capital", methods=["POST"])
def api_paper3_set_initial_capital():
    from flask import request, jsonify
    data = request.get_json(silent=True) or {}
    try:
        capital = float(data.get("initial_capital", 0))
    except (ValueError, TypeError):
        return jsonify({"error": "Vốn không hợp lệ"}), 400
    if capital <= 0:
        return jsonify({"error": "Vốn phải > 0"}), 400
    import bot.state as state
    state.set_paper3_initial_capital(capital)
    state.set_paper3_balance(capital)
    _save_paper_state_silent()
    return jsonify({"ok": True, "paper3_initial_capital": capital, "paper3_balance": state.get_paper3_balance()})

@app.route("/api/paper3/clear-history", methods=["POST"])
def api_paper3_clear_history():
    import bot.state as state
    state.paper3_clear_history()
    _save_paper_state_silent()
    return jsonify({"ok": True})

@app.route("/api/paper3/pause", methods=["POST"])
def api_paper3_pause():
    import bot.state as state
    state.paper3_pause()
    _save_paper_state_silent()
    return jsonify({"ok": True, "paper3_status": state.get_paper3_status()})

@app.route("/api/paper3/stop", methods=["POST"])
def api_paper3_stop():
    import bot.state as state
    state.paper3_stop()
    _save_paper_state_silent()
    return jsonify({"ok": True, "paper3_status": state.get_paper3_status()})

@app.route("/api/paper3/capital-rules", methods=["POST"])
def api_paper3_capital_rules():
    from flask import request, jsonify
    import bot.state as state
    data = request.get_json(silent=True) or {}
    leverage = data.get("leverage")
    wallet_pct = data.get("wallet_pct")
    errors = []
    if leverage is not None:
        try:
            lv = float(leverage)
            if lv < 1 or lv > 125:
                errors.append("Đòn bẩy phải 1–125")
            else:
                state.set_paper3_leverage(lv)
        except (ValueError, TypeError):
            errors.append("Đòn bẩy không hợp lệ")
    if wallet_pct is not None:
        try:
            wp = float(wallet_pct)
            if wp <= 0 or wp > 100:
                errors.append("% vốn phải 1–100")
            else:
                state.set_paper3_wallet_pct(wp / 100.0 if wp > 1 else wp)
        except (ValueError, TypeError):
            errors.append("% vốn không hợp lệ")
    if errors:
        return jsonify({"error": "; ".join(errors)}), 400
    _save_paper_state_silent()
    return jsonify({"ok": True, "paper3_leverage": state.get_paper3_leverage(), "paper3_wallet_pct": state.get_paper3_wallet_pct()})

@app.route("/api/paper3/close", methods=["POST"])
def api_paper3_close():
    from flask import request, jsonify
    import bot.state as state
    data = request.get_json(silent=True) or {}
    trade_id = data.get("trade_id")
    open_trade = state.get_paper3_open_trade()
    if open_trade is None:
        return jsonify({"error": "Không có lệnh mở"}), 400
    if trade_id and str(open_trade.get("id")) != str(trade_id):
        return jsonify({"error": "ID lệnh không khớp"}), 400
    # Đóng thủ công theo giá thị trường hiện tại (fallback giá vào nếu không lấy được giá)
    entry = float(open_trade.get("entry_price") or 0)
    size = float(open_trade.get("size") or 0)
    side = str(open_trade.get("side", "")).upper()
    exit_px = entry
    try:
        from config import settings as _cfg
        client = _get_client()
        df = client.get_klines(_cfg.SYMBOL, "1m", 1)
        if not df.empty:
            exit_px = float(df["close"].iloc[-1])
    except Exception:
        pass
    pnl_raw = (exit_px - entry) * size if side == "LONG" else (entry - exit_px) * size
    try:
        from config import settings as _cfg2
        fee_out = linear_taker_fee_usdt(size, exit_px, float(getattr(_cfg2, "TAKER_FEE", 0.0004)))
    except Exception:
        fee_out = 0.0
    profit = pnl_raw - fee_out
    balance = state.get_paper3_balance()
    open_trade["exit_time"] = datetime.now(_tz_app)
    open_trade["exit_price"] = exit_px
    open_trade["exit_reason"] = "manual_close"
    open_trade["profit"] = profit
    open_trade["capital_before"] = balance
    open_trade["capital_after"] = balance + profit
    state.append_paper3_trade(open_trade)
    state.set_paper3_last_trade(open_trade)
    state.set_paper3_open_trade(None)
    state.set_paper3_balance(balance + profit)
    _save_paper_state_silent()
    return jsonify({"ok": True, "profit": round(profit, 2), "exit_price": exit_px})


def _add_extra_pairs_open(d: dict):
    """[2026-12-30] PNL_Open / Capital_Open / Lệnh_Open tính cả lệnh đang mở của các cặp thêm (Paper nhiều cặp)."""
    try:
        from bot import paper_pairs as _pp
        for slot in _pp.SLOTS:
            pre = "paper" if slot == 1 else f"paper{slot}"
            ex = _pp.open_extras(slot)
            if not ex:
                continue
            pnl = float(d.get(pre + "_pnl_open") or 0) + sum(float(e["pnl"] or 0) for e in ex)
            d[pre + "_pnl_open"] = round(pnl, 2)
            d[pre + "_capital_open"] = round(float(d.get(pre + "_balance") or 0) + pnl, 2)
            d[pre + "_orders_open_count"] = int(d.get(pre + "_orders_open_count") or 0) + len(ex)
    except Exception:
        pass
    return d


@app.route("/api/status")
def api_status():
    d = get_status()
    # PNL_Open, Capital_Open, Lệnh_Open (real-time khi có lệnh mở)
    open_trade = d.get("paper_open_trade")
    if open_trade:
        current_price = _current_price()
        if current_price is not None:
            entry = float(open_trade.get("entry_price") or 0)
            size = float(open_trade.get("size") or 0)
            side = str(open_trade.get("side", "")).upper()
            if side == "LONG":
                pnl_open = (current_price - entry) * size
            else:
                pnl_open = (entry - current_price) * size
            balance = float(d.get("paper_balance") or 0)
            d["paper_pnl_open"] = round(pnl_open, 2)
            d["paper_capital_open"] = round(balance + pnl_open, 2)
        else:
            d["paper_pnl_open"] = 0.0
            d["paper_capital_open"] = float(d.get("paper_balance") or 0)
        d["paper_orders_open_count"] = 1
    else:
        d["paper_pnl_open"] = 0.0
        d["paper_capital_open"] = float(d.get("paper_balance") or 0)
        d["paper_orders_open_count"] = 0
    # Giá trị hiển thị cho quy tắc vốn (đã khóa hoặc mặc định từ config)
    try:
        from config import settings as _cfg
        d["paper_leverage_display"] = d.get("paper_leverage") if d.get("paper_leverage") is not None else _cfg.LEVERAGE
        d["paper_wallet_pct_display"] = d.get("paper_wallet_pct") if d.get("paper_wallet_pct") is not None else _cfg.WALLET_PCT
    except Exception:
        d["paper_leverage_display"] = d.get("paper_leverage") or 20.0
        d["paper_wallet_pct_display"] = d.get("paper_wallet_pct") or 0.30

    open2 = d.get("paper2_open_trade")
    if open2:
        current_price = _current_price()
        if current_price is not None:
            entry = float(open2.get("entry_price") or 0)
            size = float(open2.get("size") or 0)
            side = str(open2.get("side", "")).upper()
            if side == "LONG":
                pnl_open2 = (current_price - entry) * size
            else:
                pnl_open2 = (entry - current_price) * size
            balance2 = float(d.get("paper2_balance") or 0)
            d["paper2_pnl_open"] = round(pnl_open2, 2)
            d["paper2_capital_open"] = round(balance2 + pnl_open2, 2)
        else:
            d["paper2_pnl_open"] = 0.0
            d["paper2_capital_open"] = float(d.get("paper2_balance") or 0)
        d["paper2_orders_open_count"] = 1
    else:
        d["paper2_pnl_open"] = 0.0
        d["paper2_capital_open"] = float(d.get("paper2_balance") or 0)
        d["paper2_orders_open_count"] = 0
    try:
        from config import settings as _cfg
        d["paper2_leverage_display"] = d.get("paper2_leverage") if d.get("paper2_leverage") is not None else _cfg.LEVERAGE
        d["paper2_wallet_pct_display"] = d.get("paper2_wallet_pct") if d.get("paper2_wallet_pct") is not None else _cfg.WALLET_PCT
    except Exception:
        d["paper2_leverage_display"] = d.get("paper2_leverage") or 20.0
        d["paper2_wallet_pct_display"] = d.get("paper2_wallet_pct") or 0.30
    try:
        from config import settings as _cfg
        _lb = d.get("paper2_lookback_trades")
        if _lb is not None:
            d["paper2_lookback_display"] = int(_lb)
        else:
            d["paper2_lookback_display"] = int(getattr(_cfg, "LOOKBACK_TRADES", 15))
    except Exception:
        d["paper2_lookback_display"] = 15
    try:
        from config import settings as _cfg2
        d["taker_fee"] = float(getattr(_cfg2, "TAKER_FEE", 0.0004))
    except Exception:
        d["taker_fee"] = 0.0004
    try:
        from config import settings as _ctf
        _tfee = float(getattr(_ctf, "TAKER_FEE", 0.0004))
        _lt1 = list(d.get("paper_trades") or [])
        _lt2 = list(d.get("paper2_trades") or [])
        d["paper_replay_initial"] = _infer_initial_capital(
            _lt1, float(d.get("paper_initial_capital") or 0), _tfee
        )
        d["paper2_replay_initial"] = _infer_initial_capital(
            _lt2, float(d.get("paper2_initial_capital") or 0), _tfee
        )
    except Exception:
        d["paper_replay_initial"] = float(d.get("paper_initial_capital") or 0)
        d["paper2_replay_initial"] = float(d.get("paper2_initial_capital") or 0)

    # Paper 3 + 4: PNL_Open / Capital_Open / display rules / replay initial
    _px_cache = None
    for _p in ("paper3", "paper4", "paper5"):
        _ot = d.get(_p + "_open_trade")
        if _ot:
            if _px_cache is None:
                _px_cache = _current_price()
            if _px_cache is not None:
                _entry = float(_ot.get("entry_price") or 0)
                _size = float(_ot.get("size") or 0)
                _side = str(_ot.get("side", "")).upper()
                _pnl = (_px_cache - _entry) * _size if _side == "LONG" else (_entry - _px_cache) * _size
                _bal = float(d.get(_p + "_balance") or 0)
                d[_p + "_pnl_open"] = round(_pnl, 2)
                d[_p + "_capital_open"] = round(_bal + _pnl, 2)
            else:
                d[_p + "_pnl_open"] = 0.0
                d[_p + "_capital_open"] = float(d.get(_p + "_balance") or 0)
            d[_p + "_orders_open_count"] = 1
        else:
            d[_p + "_pnl_open"] = 0.0
            d[_p + "_capital_open"] = float(d.get(_p + "_balance") or 0)
            d[_p + "_orders_open_count"] = 0
        try:
            from config import settings as _cfg34b
            d[_p + "_leverage_display"] = d.get(_p + "_leverage") if d.get(_p + "_leverage") is not None else _cfg34b.LEVERAGE
            d[_p + "_wallet_pct_display"] = d.get(_p + "_wallet_pct") if d.get(_p + "_wallet_pct") is not None else _cfg34b.WALLET_PCT
        except Exception:
            d[_p + "_leverage_display"] = d.get(_p + "_leverage") or 20.0
            d[_p + "_wallet_pct_display"] = d.get(_p + "_wallet_pct") or 0.30
        try:
            _lt = list(d.get(_p + "_trades") or [])
            d[_p + "_replay_initial"] = _infer_initial_capital(
                _lt, float(d.get(_p + "_initial_capital") or 0), d.get("taker_fee", 0.0004)
            )
        except Exception:
            d[_p + "_replay_initial"] = float(d.get(_p + "_initial_capital") or 0)
    _add_extra_pairs_open(d)
    return jsonify(d)


@app.route("/api/paper/start", methods=["POST"])
def api_paper_start():
    try:
        data = request.get_json(force=True, silent=True) or {}
        capital = float(data.get("initial_capital", 0))
        if capital <= 0:
            return jsonify({"ok": False, "error": "initial_capital phải > 0"}), 400
        from bot import state
        state.paper_start(capital)
        try:
            from bot.paper_persistence import save_paper_state
            save_paper_state()
        except Exception:
            pass
        return jsonify({"ok": True, "message": "Đã kích hoạt paper trade."})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/paper/set-initial-capital", methods=["POST"])
def api_paper_set_initial_capital():
    """
    Lưu vốn mốc Paper 1: scale size/margin/notional/proportional với profit theo tỷ lệ vốn mới/cũ,
    tính lại capital_before/after và balance (như backtest lại sizing).
    """
    try:
        data = request.get_json(force=True, silent=True) or {}
        capital = float(data.get("initial_capital", 0))
        if capital <= 0:
            return jsonify({"ok": False, "error": "initial_capital phải > 0"}), 400
        from bot import state

        info = apply_new_initial_with_volumetric_rescale(1, capital)
        try:
            from bot.paper_persistence import save_paper_state
            save_paper_state()
        except Exception:
            pass
        return jsonify({
            "ok": True,
            "message": "Đã lưu mốc vốn Paper 1: rescale toàn bộ lệnh (size, margin, profit) theo tỷ lệ vốn mới/cũ và đồng bộ ví.",
            "paper_initial_capital": capital,
            "paper_balance": state.get_paper_balance(),
            "rescale_ratio": info.get("ratio"),
        })
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/paper/clear-history", methods=["POST"])
def api_paper_clear_history():
    """Xóa toàn bộ lịch sử lệnh (UI + state), reset về trạng thái ban đầu. Dữ liệu đã xuất CSV vẫn giữ ở file đã tải."""
    try:
        from bot import state
        state.paper_clear_history()
        try:
            from bot.paper_persistence import save_paper_state
            save_paper_state()
        except Exception:
            pass
        return jsonify({"ok": True, "message": "Đã xóa toàn bộ lịch sử lệnh."})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/paper/pause", methods=["POST"])
def api_paper_pause():
    try:
        from bot import state
        state.paper_pause()
        return jsonify({"ok": True, "message": "Đã tạm dừng."})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/paper/stop", methods=["POST"])
def api_paper_stop():
    try:
        from bot import state
        state.paper_stop()
        return jsonify({"ok": True, "message": "Đã dừng paper trade."})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/paper/capital-rules", methods=["POST"])
def api_paper_capital_rules():
    """Cập nhật và khóa quy tắc vốn: đòn bẩy, % vốn vào lệnh. Các lệnh sau áp dụng theo."""
    try:
        data = request.get_json(force=True, silent=True) or {}
        leverage = data.get("leverage")
        wallet_pct = data.get("wallet_pct")
        if leverage is not None:
            leverage = float(leverage)
            if leverage < 1 or leverage > 125:
                return jsonify({"ok": False, "error": "Đòn bẩy phải từ 1 đến 125"}), 400
        if wallet_pct is not None:
            wallet_pct = float(wallet_pct)
            if wallet_pct < 0.01 or wallet_pct > 1.0:
                return jsonify({"ok": False, "error": "% vốn vào lệnh phải từ 1% đến 100%"}), 400
        from bot import state
        if leverage is not None:
            state.set_paper_leverage(leverage)
        if wallet_pct is not None:
            state.set_paper_wallet_pct(wallet_pct)
        try:
            from bot.paper_persistence import save_paper_state
            save_paper_state()
        except Exception:
            pass
        return jsonify({
            "ok": True,
            "message": "Đã cập nhật quy tắc vốn.",
            "paper_leverage": state.get_paper_leverage(),
            "paper_wallet_pct": state.get_paper_wallet_pct(),
        })
    except (TypeError, ValueError) as e:
        return jsonify({"ok": False, "error": "Giá trị không hợp lệ: " + str(e)}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/paper/hidden-trade-keys", methods=["POST"])
def api_paper_hidden_trade_keys():
    """Lưu danh sách trade_key lệnh đóng đang ẩn — đồng bộ mọi thiết bị (điện thoại / trình duyệt khác)."""
    try:
        raw, err = _hidden_trade_keys_from_request()
        if err:
            return jsonify({"ok": False, "error": err}), 400
        from bot import state

        state.set_paper_hidden_trade_keys(raw)
        try:
            from bot.paper_persistence import save_paper_state

            save_paper_state()
        except Exception:
            pass
        return jsonify(
            {
                "ok": True,
                "message": "Đã lưu danh sách ẩn lệnh (máy chủ).",
                "paper_hidden_trade_keys": state.get_paper_hidden_trade_keys(),
            }
        )
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/paper2/start", methods=["POST"])
def api_paper2_start():
    try:
        data = request.get_json(force=True, silent=True) or {}
        capital = float(data.get("initial_capital", 0))
        if capital <= 0:
            return jsonify({"ok": False, "error": "initial_capital phải > 0"}), 400
        from bot import state
        state.paper2_start(capital)
        try:
            from bot.paper_persistence import save_paper_state
            save_paper_state()
        except Exception:
            pass
        return jsonify({"ok": True, "message": "Đã kích hoạt Paper trade 2 (phương pháp 2)."})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/paper2/set-initial-capital", methods=["POST"])
def api_paper2_set_initial_capital():
    """Lưu vốn mốc Paper 2 + rescale toàn bộ lệnh theo tỷ lệ vốn mới/cũ."""
    try:
        data = request.get_json(force=True, silent=True) or {}
        capital = float(data.get("initial_capital", 0))
        if capital <= 0:
            return jsonify({"ok": False, "error": "initial_capital phải > 0"}), 400
        from bot import state

        info = apply_new_initial_with_volumetric_rescale(2, capital)
        try:
            from bot.paper_persistence import save_paper_state
            save_paper_state()
        except Exception:
            pass
        return jsonify({
            "ok": True,
            "message": "Đã lưu mốc vốn Paper 2: rescale toàn bộ lệnh theo tỷ lệ vốn mới/cũ và đồng bộ ví.",
            "paper2_initial_capital": capital,
            "paper2_balance": state.get_paper2_balance(),
            "rescale_ratio": info.get("ratio"),
        })
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/paper2/clear-history", methods=["POST"])
def api_paper2_clear_history():
    try:
        from bot import state
        state.paper2_clear_history()
        try:
            from bot.paper_persistence import save_paper_state
            save_paper_state()
        except Exception:
            pass
        return jsonify({"ok": True, "message": "Đã xóa toàn bộ lịch sử Paper 2."})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/paper2/pause", methods=["POST"])
def api_paper2_pause():
    try:
        from bot import state
        state.paper2_pause()
        return jsonify({"ok": True, "message": "Đã tạm dừng Paper 2."})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/paper2/stop", methods=["POST"])
def api_paper2_stop():
    try:
        from bot import state
        state.paper2_stop()
        return jsonify({"ok": True, "message": "Đã dừng Paper 2."})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/paper2/capital-rules", methods=["POST"])
def api_paper2_capital_rules():
    try:
        data = request.get_json(force=True, silent=True) or {}
        leverage = data.get("leverage")
        wallet_pct = data.get("wallet_pct")
        if leverage is not None:
            leverage = float(leverage)
            if leverage < 1 or leverage > 125:
                return jsonify({"ok": False, "error": "Đòn bẩy phải từ 1 đến 125"}), 400
        if wallet_pct is not None:
            wallet_pct = float(wallet_pct)
            if wallet_pct < 0.01 or wallet_pct > 1.0:
                return jsonify({"ok": False, "error": "% vốn vào lệnh phải từ 1% đến 100%"}), 400
        from bot import state
        if leverage is not None:
            state.set_paper2_leverage(leverage)
        if wallet_pct is not None:
            state.set_paper2_wallet_pct(wallet_pct)
        try:
            from bot.paper_persistence import save_paper_state
            save_paper_state()
        except Exception:
            pass
        return jsonify({
            "ok": True,
            "message": "Đã cập nhật quy tắc vốn Paper 2.",
            "paper2_leverage": state.get_paper2_leverage(),
            "paper2_wallet_pct": state.get_paper2_wallet_pct(),
        })
    except (TypeError, ValueError) as e:
        return jsonify({"ok": False, "error": "Giá trị không hợp lệ: " + str(e)}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/paper2/hidden-trade-keys", methods=["POST"])
def api_paper2_hidden_trade_keys():
    try:
        raw, err = _hidden_trade_keys_from_request()
        if err:
            return jsonify({"ok": False, "error": err}), 400
        from bot import state

        state.set_paper2_hidden_trade_keys(raw)
        try:
            from bot.paper_persistence import save_paper_state

            save_paper_state()
        except Exception:
            pass
        return jsonify(
            {
                "ok": True,
                "message": "Đã lưu danh sách ẩn lệnh Paper 2 (máy chủ).",
                "paper2_hidden_trade_keys": state.get_paper2_hidden_trade_keys(),
            }
        )
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/paper2/strategy", methods=["POST"])
def api_paper2_strategy():
    """Lưu lookback %change (số lệnh đã đóng trong cửa sổ — không phải số nến)."""
    try:
        data = request.get_json(force=True, silent=True) or {}
        lb = data.get("lookback_trades")
        if lb is None:
            return jsonify({"ok": False, "error": "Thiếu lookback_trades"}), 400
        lb = int(lb)
        lb = min(max(lb, 1), 200)
        from bot import state
        state.set_paper2_lookback_trades(lb)
        try:
            from bot.paper_persistence import save_paper_state
            save_paper_state()
        except Exception:
            pass
        return jsonify({
            "ok": True,
            "message": "Đã lưu chiến lược Paper 2 (lookback %change).",
            "paper2_lookback_trades": lb,
        })
    except (TypeError, ValueError) as e:
        return jsonify({"ok": False, "error": "lookback_trades phải là số từ 1 đến 200: " + str(e)}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


# [2026-11-01] Backtest trên web cho cả 4 phương pháp, dùng chung engine với backtest/live_replay.py
# (phát lại từng phút đúng logic bot live, không nhìn trước). Chạy nền: POST tạo job → GET /api/backtest/job/<id>.
# KHÔNG ghi gì vào paper trade thật.
def _start_web_backtest(slot: int):
    import bot.state as state
    from config import settings as _cfg
    from backtest import web_backtest

    data = request.get_json(silent=True) or {}
    getters = {
        1: (state.get_paper_leverage, state.get_paper_wallet_pct),
        2: (state.get_paper2_leverage, state.get_paper2_wallet_pct),
        3: (state.get_paper3_leverage, state.get_paper3_wallet_pct),
        4: (state.get_paper4_leverage, state.get_paper4_wallet_pct),
        5: (state.get_paper5_leverage, state.get_paper5_wallet_pct),
        7: (state.get_paper4_leverage, state.get_paper4_wallet_pct),  # PP7 không có paper riêng → dùng quy tắc vốn Paper 4
    }
    get_lev, get_wct = getters[slot]
    start_str = str(data.get("start_date") or "")
    end_str = str(data.get("end_date") or "") or None
    try:
        datetime.strptime(start_str, "%Y-%m-%d")
        if end_str:
            datetime.strptime(end_str, "%Y-%m-%d")
    except ValueError:
        return jsonify({"error": "Ngày không hợp lệ (dùng YYYY-MM-DD)"}), 400
    initial_capital = float(data.get("initial_capital") or 1000)
    leverage = float(data.get("leverage") or get_lev() or _cfg.LEVERAGE)
    wallet_pct = float(data.get("wallet_pct") or get_wct() or _cfg.WALLET_PCT)
    wallet_pct = wallet_pct / 100.0 if wallet_pct > 1 else wallet_pct
    symbol = str(data.get("symbol") or getattr(_cfg, "SYMBOL", "BTCUSDT")).upper()
    # [2026-11-08] PP5: thử lệnh ngược chu kỳ ngay trên web (chỉ trong job backtest, không đổi .env)
    overrides = {}
    if slot == 5:
        overrides = {
            "long05": {"M5_COUNTER_LONG_SIZE": 0.5},
            "long1": {"M5_COUNTER_LONG_SIZE": 1.0},
            "both05": {"M5_COUNTER_LONG_SIZE": 0.5, "M5_COUNTER_SHORT_SIZE": 0.5},
        }.get(str(data.get("counter") or ""), {})
    job_id = web_backtest.submit(
        method=str(slot), symbol=symbol, start=start_str, end=end_str,
        initial_capital=initial_capital, leverage=leverage, wallet_pct=wallet_pct,
        lookback_trades=int(getattr(_cfg, "LOOKBACK_TRADES", 15)), overrides=overrides,
    )
    return jsonify({"ok": True, "job_id": job_id, "symbol": symbol, "leverage": leverage, "wallet_pct": wallet_pct})


@app.route("/api/paper/backtest", methods=["POST"])
def api_paper1_backtest():
    return _start_web_backtest(1)


@app.route("/api/paper2/backtest", methods=["POST"])
def api_paper2_backtest():
    return _start_web_backtest(2)


@app.route("/api/paper3/backtest", methods=["POST"])
def api_paper3_backtest():
    return _start_web_backtest(3)


@app.route("/api/paper4/backtest", methods=["POST"])
def api_paper4_backtest():
    return _start_web_backtest(4)


@app.route("/api/paper5/backtest", methods=["POST"])
def api_paper5_backtest():
    return _start_web_backtest(5)


@app.route("/api/pp7/backtest", methods=["POST"])
def api_pp7_backtest():
    return _start_web_backtest(7)


@app.route("/api/backtest/job/<job_id>")
def api_backtest_job(job_id):
    from backtest import web_backtest
    return jsonify(web_backtest.status(job_id))


@app.route("/api/backtest/job/<job_id>/xlsx")
def api_backtest_job_xlsx(job_id):
    """[2026-11-07] Tải file Excel (thống kê + chi tiết lệnh) của một job backtest đã xong."""
    from backtest import results_store, web_backtest
    from backtest.xlsx_export import backtest_filename, backtest_result_xlsx

    d = web_backtest.status(job_id)
    if d.get("state") != "done" or d.get("error"):
        return jsonify({"error": d.get("error") or "Backtest chưa xong"}), 404
    # [2026-11-22] cùng quy tắc tên + sheet Tổng quan / Biểu đồ PnL như khi tải ZIP
    meta = results_store.meta(job_id) or {"saved_at": time.time()}
    data = backtest_result_xlsx(d, meta, job_id)
    name = backtest_filename(d, meta, job_id)
    resp = app.response_class(data, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp.headers["Content-Disposition"] = f'attachment; filename="{name}"'
    return resp


@app.route("/api/paper2/close", methods=["POST"])
def api_paper2_close():
    try:
        result = _close_paper_slot(2)
        ok, msg, extra, closed = result[0], result[1], result[2], result[3] if len(result) > 3 else None
        if not ok:
            return jsonify({"ok": False, "error": msg}), 400
        try:
            from bot.paper_persistence import save_paper_state
            save_paper_state()
        except Exception:
            pass
        if closed:
            try:
                from telegram.notifier import notify_trade_closed
                notify_trade_closed(closed, source="web", paper_slot=2)
            except Exception as e:
                try:
                    from telegram.notifier import send_message
                    send_message(f"[PAPER2] 🔴 Đóng lệnh từ Web\nPnL: {extra.get('pnl', 0):+.2f} USDT")
                except Exception:
                    pass
        return jsonify({"ok": True, "message": msg, **(extra or {})})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/paper/close", methods=["POST"])
def api_paper_close():
    """Chốt lệnh paper đang mở từ web. Luôn gửi Telegram thông báo đóng lệnh."""
    try:
        result = _close_paper_position()
        ok, msg, extra, closed = result[0], result[1], result[2], result[3] if len(result) > 3 else None
        if not ok:
            return jsonify({"ok": False, "error": msg}), 400
        try:
            from bot.paper_persistence import save_paper_state
            save_paper_state()
        except Exception:
            pass
        # Luôn gửi Telegram khi chốt lệnh từ web
        if closed:
            try:
                from telegram.notifier import notify_trade_closed
                notify_trade_closed(closed, source="web", paper_slot=1)
            except Exception as e:
                try:
                    from telegram.notifier import send_message
                    send_message(
                        f"[PAPER] 🔴 Đóng lệnh từ Web\n"
                        f"PnL: {extra.get('pnl', 0):+.2f} USDT | Vốn sau: {extra.get('capital_after', 0):.2f} USDT"
                    )
                except Exception:
                    pass
        return jsonify({"ok": True, "message": msg, **(extra or {})})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/restore-pending")
def api_restore_pending():
    """Sau khi pull/deploy, nếu đã load state có lệnh mở thì frontend hiện popup hỏi giữ/đóng."""
    try:
        from bot.paper_persistence import get_restore_pending, get_restore_pending_paper2
        return jsonify({
            "pending": get_restore_pending(),
            "pending_paper2": get_restore_pending_paper2(),
        })
    except Exception:
        return jsonify({"pending": False, "pending_paper2": False})


def _close_paper_slot(slot: int):
    """Đóng lệnh paper slot 1 hoặc 2. Trả (ok, msg, extra, closed|None)."""
    from bot import state
    from config import settings
    from datetime import datetime
    if int(slot) == 2:
        open_trade = state.get_paper2_open_trade()
        get_balance = state.get_paper2_balance
        set_open = state.set_paper2_open_trade
        set_last = state.set_paper2_last_trade
        append_trade = state.append_paper2_trade
        set_balance = state.set_paper2_balance
    else:
        open_trade = state.get_paper_open_trade()
        get_balance = state.get_paper_balance
        set_open = state.set_paper_open_trade
        set_last = state.set_paper_last_trade
        append_trade = state.append_paper_trade
        set_balance = state.set_paper_balance
    if not open_trade:
        return False, "Không có lệnh nào đang mở.", None, None
    balance = get_balance()
    entry = float(open_trade["entry_price"])
    side = str(open_trade["side"]).upper()
    size = float(open_trade["size"])
    try:
        client = _get_client()
        df = client.get_klines(settings.SYMBOL, "1m", 1)
        exit_px = float(df["close"].iloc[-1]) if not df.empty else entry
    except Exception:
        exit_px = entry
    if side == "LONG":
        pnl = (exit_px - entry) * size
    else:
        pnl = (entry - exit_px) * size
    fee_out = linear_taker_fee_usdt(size, exit_px, float(getattr(settings, "TAKER_FEE", 0.0004)))
    pnl_net = pnl - fee_out
    capital_after = balance + pnl_net
    exit_rsi = exit_ema_rsi = exit_wma_rsi = None
    try:
        from strategy.indicators import add_indicators
        df_4h = _get_client().get_klines(settings.SYMBOL, "4h", 5)
        if not df_4h.empty:
            df_4h = add_indicators(df_4h)
            r = df_4h.iloc[-1]
            def _f(v):
                try:
                    x = float(v)
                    return x if (x == x) else None
                except (TypeError, ValueError):
                    return None
            exit_rsi, exit_ema_rsi, exit_wma_rsi = _f(r.get("RSI")), _f(r.get("EMA_RSI")), _f(r.get("WMA_RSI"))
    except Exception:
        pass
    closed = {
        "entry_time": open_trade.get("entry_time"),
        "exit_time": datetime.now(_tz_app),
        "entry_price": entry,
        "exit_price": exit_px,
        "side": side,
        "size": open_trade.get("size"),
        "margin": open_trade.get("margin"),
        "profit": pnl_net,
        "capital_before": balance,
        "capital_after": capital_after,
        "exit_reason": "MANUAL_WEB",
        "entry_rsi": open_trade.get("entry_rsi"),
        "entry_ema_rsi": open_trade.get("entry_ema_rsi"),
        "entry_wma_rsi": open_trade.get("entry_wma_rsi"),
        "exit_rsi": exit_rsi,
        "exit_ema_rsi": exit_ema_rsi,
        "exit_wma_rsi": exit_wma_rsi,
        "paper_slot": int(slot),
    }
    set_open(None)
    set_last(closed)
    append_trade(closed)
    set_balance(capital_after)
    extra = {"pnl": round(pnl_net, 2), "capital_after": round(capital_after, 2)}
    return True, "Đã chốt lệnh.", extra, closed


def _close_paper_position():
    """Đóng paper slot 1 (tương thích tên cũ)."""
    return _close_paper_slot(1)


@app.route("/api/restore-choice", methods=["POST"])
def api_restore_choice():
    """User chọn: giữ vị thế cũ (keep=true) hoặc đóng lệnh (keep=false). slot=1 paper, slot=2 paper2."""
    try:
        from bot.paper_persistence import (
            get_restore_pending,
            get_restore_pending_paper2,
            clear_restore_pending_paper,
            clear_restore_pending_paper2,
        )
        data = request.get_json(force=True, silent=True) or {}
        keep = data.get("keep", True)
        slot = int(data.get("slot", 1))
        if slot == 2:
            if not get_restore_pending_paper2():
                return jsonify({"ok": True, "message": "Không có lựa chọn đang chờ."})
            if keep:
                clear_restore_pending_paper2()
                return jsonify({"ok": True, "message": "Đã giữ vị thế paper trade 2."})
            result = _close_paper_slot(2)
            ok, msg, extra = result[0], result[1], result[2]
            clear_restore_pending_paper2()
            if ok:
                try:
                    from bot.paper_persistence import save_paper_state
                    save_paper_state()
                except Exception:
                    pass
                closed = result[3] if len(result) > 3 else None
                if closed:
                    try:
                        from telegram.notifier import notify_trade_closed
                        notify_trade_closed(closed, source="web", paper_slot=2)
                    except Exception:
                        pass
                return jsonify({"ok": True, "message": msg, **(extra or {})})
            return jsonify({"ok": False, "error": msg}), 400
        if not get_restore_pending():
            return jsonify({"ok": True, "message": "Không có lựa chọn đang chờ."})
        if keep:
            clear_restore_pending_paper()
            return jsonify({"ok": True, "message": "Đã giữ vị thế paper trade."})
        result = _close_paper_position()
        ok, msg, extra = result[0], result[1], result[2]
        clear_restore_pending_paper()
        if ok:
            try:
                from bot.paper_persistence import save_paper_state
                save_paper_state()
            except Exception:
                pass
            closed = result[3] if len(result) > 3 else None
            if closed:
                try:
                    from telegram.notifier import notify_trade_closed
                    notify_trade_closed(closed, source="web", paper_slot=1)
                except Exception:
                    pass
            return jsonify({"ok": True, "message": msg, **(extra or {})})
        return jsonify({"ok": False, "error": msg}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


_CLIENT = None
_CLIENT_LOCK = threading.Lock()


def _get_client():
    """Dùng chung 1 client (tạo mới mỗi request rất chậm: python-binance ping sàn mỗi lần khởi tạo)."""
    global _CLIENT
    with _CLIENT_LOCK:
        if _CLIENT is None:
            from exchange.binance_client import BinanceClient
            _CLIENT = BinanceClient()
        return _CLIENT


_PRICE_CACHE = {"t": 0.0, "px": None}
_PRICE_LOCK = threading.Lock()


def _current_price(max_age: float = 2.0):
    """Giá đóng cửa nến 1m mới nhất, cache ngắn để mọi tab/endpoint dùng chung 1 lần gọi Binance."""
    from config import settings
    with _PRICE_LOCK:
        now = time.monotonic()
        if _PRICE_CACHE["px"] is not None and now - _PRICE_CACHE["t"] < max_age:
            return _PRICE_CACHE["px"]
        px = None
        try:
            df = _get_client().get_klines(settings.SYMBOL, "1m", 1)
            if not df.empty:
                px = float(df["close"].iloc[-1])
        except Exception:
            px = None
        if px is not None:
            _PRICE_CACHE["px"] = px
            _PRICE_CACHE["t"] = now
            return px
        # Lỗi mạng: dùng giá cũ nếu còn mới (< 60s) thay vì báo 0.
        if _PRICE_CACHE["px"] is not None and now - _PRICE_CACHE["t"] < 60:
            return _PRICE_CACHE["px"]
        return None


@app.route("/api/price")
def api_price():
    """Giá đóng cửa mới nhất (để tính unrealized PnL)."""
    try:
        from config import settings
        price = _current_price()
        if price is None:
            return jsonify({"price": 0.0})
        return jsonify({"price": price, "symbol": settings.SYMBOL})
    except Exception as e:
        return jsonify({"price": 0.0, "error": str(e)})


_KLINES_CACHE = {}
_KLINES_TTL = 3.0


@app.route("/api/klines")
def api_klines():
    """Klines + indicators theo interval. interval: 1m, 5m, 15m, 1h, 4h, 1d, 3d. Thêm pct_change (%change)."""
    try:
        from config import settings
        from strategy.indicators import add_indicators
        from strategy.pct_change_avg import build_pct_change_avg_bands

        interval = request.args.get("interval", "5m").strip().lower()
        limit = min(int(request.args.get("limit", 500)), 1000)
        if interval not in ("1m", "5m", "15m", "1h", "4h", "1d", "3d"):
            interval = "5m"
        try:
            lookback_trades = int(request.args.get("lookback_trades", 15))
        except (TypeError, ValueError):
            lookback_trades = 15
        lookback_trades = min(max(lookback_trades, 1), 200)

        def _int_param(name, default, lo, hi):
            try:
                v = int(request.args.get(name, default))
                return max(lo, min(hi, v))
            except (TypeError, ValueError):
                return default
        ind_params = {
            "rsi_period": _int_param("rsi_period", 14, 2, 200),
            "ema_period": _int_param("ema_period", 20, 2, 500),
            "ema_rsi_period": _int_param("ema_rsi_period", 9, 2, 200),
            "wma_rsi_period": _int_param("wma_rsi_period", 45, 2, 200),
            "atr_period": _int_param("atr_period", 14, 2, 200),
        }
        cache_key = (interval, limit, lookback_trades, tuple(sorted(ind_params.items())))
        cached = _KLINES_CACHE.get(cache_key)
        if cached and time.monotonic() - cached[0] < _KLINES_TTL:
            return jsonify(cached[1])
        client = _get_client()
        df = client.get_klines(settings.SYMBOL, interval, limit)
        if df.empty:
            return jsonify(
                {
                    "ohlc": [],
                    "indicators": {},
                    "interval": interval,
                    "symbol": settings.SYMBOL,
                    "lookback_trades": lookback_trades,
                    "pct_change": _pct_change_bands_to_json({}),
                }
            )
        df = add_indicators(df, **ind_params)
        times = [ts.isoformat() if hasattr(ts, "isoformat") else str(ts) for ts in df.index]

        def _col(name, nd):
            return [round(float(v), nd) for v in df[name].tolist()]

        vol = _col("volume", 0) if "volume" in df.columns else [0.0] * len(df)
        ohlc = [
            {"time": t, "open": o, "high": h, "low": lo_, "close": c, "volume": v}
            for t, o, h, lo_, c, v in zip(
                times, _col("open", 4), _col("high", 4), _col("low", 4), _col("close", 4), vol
            )
        ]
        indicators = {
            "RSI": _col("RSI", 2),
            "EMA_RSI": _col("EMA_RSI", 2),
            "WMA_RSI": _col("WMA_RSI", 2),
            "ATR": _col("ATR", 4),
            "EMA": _col("EMA", 4),
            "WMA": _col("WMA", 4),
            "times": times,
        }
        bands = build_pct_change_avg_bands(
            df[["open", "high", "low", "close", "volume"]],
            lookback_trades=lookback_trades,
        )
        pct_json = _pct_change_bands_to_json(bands)
        payload = {
            "ohlc": ohlc,
            "indicators": indicators,
            "interval": interval,
            "symbol": settings.SYMBOL,
            "lookback_trades": lookback_trades,
            "pct_change": pct_json,
        }
        if len(_KLINES_CACHE) > 32:
            _KLINES_CACHE.clear()
        _KLINES_CACHE[cache_key] = (time.monotonic(), payload)
        return jsonify(payload)
    except Exception as e:
        sym = ""
        try:
            from config import settings as _s

            sym = _s.SYMBOL
        except Exception:
            pass
        return jsonify(
            {
                "ohlc": [],
                "indicators": {},
                "symbol": sym,
                "error": str(e),
                "pct_change": _pct_change_bands_to_json({}),
            }
        )


def _pct_pnl(profit: float, margin: float) -> float:
    """% PnL = profit / vốn vào lệnh (margin) * 100. VD: 40u lời, 300u margin → 13.33%."""
    return round((profit / margin * 100), 2) if margin and margin != 0 else 0.0


def _pct_pnl_capital(profit: float, capital_before: float) -> float:
    """% PnL vốn = profit / capital_before * 100 (theo tổng vốn tài khoản lúc vào lệnh)."""
    return round((profit / capital_before * 100), 2) if capital_before and capital_before != 0 else 0.0


def _effective_margin(entry: float, size: float, leverage: float, stored_margin=None, capital_before=None):
    """Vốn vào lệnh (margin) = notional/leverage. Nếu stored sai (vd > capital) thì dùng margin_calc."""
    margin_calc = (entry * size) / float(leverage) if (entry and size and leverage) else None
    margin = stored_margin
    if margin is None or margin <= 0:
        margin = margin_calc
    if capital_before and margin and margin > capital_before:
        margin = margin_calc
    return margin


def _capital_after_closed_trade(t: dict, replay_cap_after) -> float | None:
    """
    Cap After hiển thị/CSV: ưu tiên replay theo paper*_initial_capital (đổi mốc = tính lại đồng bộ).
    Fallback capital_after lưu trong trade nếu thiếu meta.
    """
    if replay_cap_after is not None:
        try:
            return round(float(replay_cap_after), 2)
        except (TypeError, ValueError):
            pass
    raw = t.get("capital_after")
    if raw is not None:
        try:
            x = float(raw)
            if x == x:
                return round(x, 2)
        except (TypeError, ValueError):
            pass
    return None


def _orders_json_for_slot(slot: int):
    """Danh sách lệnh JSON cho paper (1) hoặc paper2 (2)."""
    from bot import state
    from config import settings
    status = get_status()
    if status.get("error"):
        return None, status["error"]
    slot = int(slot)
    if slot == 5:
        open_trade = status.get("paper5_open_trade")
        trades = list(status.get("paper5_trades") or [])
        leverage = state.get_paper5_leverage() or getattr(settings, "LEVERAGE", 20.0)
    elif slot == 4:
        open_trade = status.get("paper4_open_trade")
        trades = list(status.get("paper4_trades") or [])
        leverage = state.get_paper4_leverage() or getattr(settings, "LEVERAGE", 20.0)
    elif slot == 3:
        open_trade = status.get("paper3_open_trade")
        trades = list(status.get("paper3_trades") or [])
        leverage = state.get_paper3_leverage() or getattr(settings, "LEVERAGE", 20.0)
    elif slot == 2:
        open_trade = status.get("paper2_open_trade")
        trades = list(status.get("paper2_trades") or [])
        leverage = state.get_paper2_leverage() or getattr(settings, "LEVERAGE", 20.0)
    else:
        open_trade = status.get("paper_open_trade")
        trades = list(status.get("paper_trades") or [])
        leverage = state.get_paper_leverage() or getattr(settings, "LEVERAGE", 20.0)
    chronological = list(trades)
    taker_fee = float(getattr(settings, "TAKER_FEE", 0.0004))
    if slot == 5:
        init_cap = float(status.get("paper5_initial_capital") or 0)
    elif slot == 4:
        init_cap = float(status.get("paper4_initial_capital") or 0)
    elif slot == 3:
        init_cap = float(status.get("paper3_initial_capital") or 0)
    elif slot == 2:
        init_cap = float(status.get("paper2_initial_capital") or 0)
    else:
        init_cap = float(status.get("paper_initial_capital") or 0)
    initial = _infer_initial_capital(chronological, init_cap, taker_fee)
    meta = _paper_ledger_meta(chronological, initial, taker_fee)

    current_price = None
    if open_trade:
        current_price = _current_price()
    orders = []
    if open_trade:
        entry = float(open_trade.get("entry_price") or 0)
        side = str(open_trade.get("side", "")).upper()
        size = float(open_trade.get("size") or 0)
        cap_before_open = float(open_trade.get("capital_before") or 0)
        margin_open = _effective_margin(entry, size, leverage, open_trade.get("margin"), cap_before_open)
        if current_price and entry and size:
            if side == "LONG":
                pnl = (current_price - entry) * size
            else:
                pnl = (entry - current_price) * size
        else:
            pnl = 0.0
        pct_pnl_open = _pct_pnl(pnl, margin_open) if margin_open else 0.0
        pct_pnl_capital_open = _pct_pnl_capital(pnl, cap_before_open)
        fee_open_in = linear_taker_fee_usdt(size, entry, taker_fee)
        orders.append({
            "id": "open",
            "side": side,
            "entry_time": open_trade.get("entry_time"),
            "entry_price": entry,
            "exit_time": None,
            "exit_price": None,
            "pnl": round(pnl, 2),
            "entry_fee": round(fee_open_in, 6),
            "fee_exit": None,
            "fee": round(fee_open_in, 4),
            "wallet_change": None,
            "pct_pnl": pct_pnl_open,
            "pct_pnl_capital": pct_pnl_capital_open,
            "capital_after": None,
            "is_open": True,
            "symbol": settings.SYMBOL,
            "exit_reason": None,
            "trade_key": "open",
            "replay_index": -1,
            "size": size,
        })
    try:  # [2026-12-30] lệnh đang mở của các cặp thêm (Paper nhiều cặp) hiện chung bảng lệnh
        from bot import paper_pairs as _pp
        for ex in _pp.open_extras(slot):
            ot = ex["trade"]
            entry, size = float(ot.get("entry_price") or 0), float(ot.get("size") or 0)
            capb = float(ot.get("capital_before") or 0)
            mg = _effective_margin(entry, size, leverage, ot.get("margin"), capb)
            pnl = float(ex["pnl"] or 0)
            fee_in = linear_taker_fee_usdt(size, entry, taker_fee)
            orders.append({
                "id": "open", "side": str(ot.get("side", "")).upper(), "entry_time": ot.get("entry_time"), "entry_price": entry,
                "exit_time": None, "exit_price": None, "pnl": round(pnl, 2), "entry_fee": round(fee_in, 6), "fee_exit": None,
                "fee": round(fee_in, 4), "wallet_change": None, "pct_pnl": _pct_pnl(pnl, mg) if mg else 0.0,
                "pct_pnl_capital": _pct_pnl_capital(pnl, capb), "capital_after": None, "is_open": True, "symbol": ex["symbol"],
                "exit_reason": None, "trade_key": "open:" + ex["symbol"], "replay_index": -1, "size": size,
            })
    except Exception:
        pass
    n = len(trades)
    for i, t in enumerate(reversed(trades)):
        idx = n - 1 - i
        lm = meta[idx] if idx < len(meta) else {}
        profit = float(t.get("profit", 0))
        cap_before_stored = float(t.get("capital_before") or 0)
        replay_ca = lm.get("capital_after_close")
        cap_after = _capital_after_closed_trade(t, replay_ca)
        entry_px = float(t.get("entry_price") or 0)
        size = float(t.get("size") or 0)
        fee_in = linear_taker_fee_usdt(size, entry_px, taker_fee)
        fe_entry, fe_exit, fee_sum = closed_trade_fee_entry_exit_usdt(t, taker_fee)
        wallet_change = round(profit - fee_in, 2)
        margin_t = _effective_margin(entry_px, size, leverage, t.get("margin"), cap_before_stored)
        pct_pnl = _pct_pnl(profit, margin_t) if margin_t else None
        cap_eq = float(lm.get("capital_equity_before_open") or 0)
        pct_pnl_capital = _pct_pnl_capital(profit, cap_eq) if cap_eq else None
        orders.append({
            "id": len(orders) + 1,
            "side": str(t.get("side", "")).upper(),
            "entry_time": t.get("entry_time"),
            "entry_price": t.get("entry_price"),
            "exit_time": t.get("exit_time"),
            "exit_price": t.get("exit_price"),
            "pnl": round(profit, 2),
            "entry_fee": round(fe_entry, 6),
            "fee_exit": round(fe_exit, 6),
            "fee": round(fee_sum, 4),
            "wallet_change": wallet_change,
            "pct_pnl": pct_pnl,
            "pct_pnl_capital": pct_pnl_capital,
            "capital_after": cap_after,
            "is_open": False,
            "symbol": t.get("symbol") or settings.SYMBOL,  # [2026-12-30] cặp thêm có symbol riêng
            "exit_reason": t.get("exit_reason"),
            "trade_key": lm.get("trade_key") or _trade_key_closed(t),
            "replay_index": int(lm.get("replay_index", idx)),
            "size": size,
        })
    return orders, None


@app.route("/api/orders")
def api_orders():
    """Danh sách lệnh (mở + đã đóng), mới nhất lên đầu; slot=1 paper, slot=2 paper2."""
    try:
        slot = int(request.args.get("slot", "1") or "1")
        orders, err = _orders_json_for_slot(slot)
        if err:
            return jsonify({"orders": [], "error": err})
        return jsonify({"orders": orders})
    except Exception as e:
        return jsonify({"orders": [], "error": str(e)})


def _orders_for_csv(slot: int = 1):
    """Danh sách lệnh đầy đủ (kể cả 3 đường lúc vào/thoát) để xuất CSV."""
    from bot import state
    from config import settings
    status = get_status()
    if status.get("error"):
        return [], None
    slot = int(slot)
    if slot == 2:
        open_trade = status.get("paper2_open_trade")
        trades = list(status.get("paper2_trades") or [])
        leverage = state.get_paper2_leverage() or getattr(settings, "LEVERAGE", 20.0)
    else:
        open_trade = status.get("paper_open_trade")
        trades = list(status.get("paper_trades") or [])
        leverage = state.get_paper_leverage() or getattr(settings, "LEVERAGE", 20.0)
    symbol = getattr(settings, "SYMBOL", "BTCUSDT")
    chronological = list(trades)
    taker_fee = float(getattr(settings, "TAKER_FEE", 0.0004))
    if slot == 2:
        init_cap = float(status.get("paper2_initial_capital") or 0)
    else:
        init_cap = float(status.get("paper_initial_capital") or 0)
    initial = _infer_initial_capital(chronological, init_cap, taker_fee)
    meta = _paper_ledger_meta(chronological, initial, taker_fee)
    n_csv = len(trades)

    def _ts(v):
        if v is None:
            return ""
        if hasattr(v, "isoformat"):
            return v.isoformat()
        return str(v)

    def _n(v):
        if v is None or (isinstance(v, float) and v != v):
            return ""
        return v

    rows = []
    if open_trade:
        entry = float(open_trade.get("entry_price") or 0)
        side = str(open_trade.get("side", "")).upper()
        size_o = float(open_trade.get("size") or 0)
        fee_o_in = linear_taker_fee_usdt(size_o, entry, taker_fee)
        rows.append({
            "id": "open",
            "symbol": symbol,
            "side": side,
            "entry_time": _ts(open_trade.get("entry_time")),
            "entry_price": entry,
            "exit_time": "",
            "exit_price": "",
            "profit": "",
            "entry_fee": round(fee_o_in, 6) if fee_o_in else "",
            "fee_exit": "",
            "fee": round(fee_o_in, 4) if fee_o_in else "",
            "wallet_change": "",
            "pct_pnl": "",
            "pct_pnl_capital": "",
            "capital_after": "",
            "exit_reason": "",
            "entry_rsi": _n(open_trade.get("entry_rsi")),
            "entry_ema_rsi": _n(open_trade.get("entry_ema_rsi")),
            "entry_wma_rsi": _n(open_trade.get("entry_wma_rsi")),
            "exit_rsi": "",
            "exit_ema_rsi": "",
            "exit_wma_rsi": "",
        })
    for i, t in enumerate(reversed(trades)):
        idx = n_csv - 1 - i
        lm = meta[idx] if idx < len(meta) else {}
        profit = float(t.get("profit", 0))
        cap_before = float(t.get("capital_before") or 0)
        replay_ca = lm.get("capital_after_close")
        cap_after = _capital_after_closed_trade(t, replay_ca)
        entry_px = float(t.get("entry_price") or 0)
        size = float(t.get("size") or 0)
        fee_in = linear_taker_fee_usdt(size, entry_px, taker_fee)
        fe_x, fe_out, fee_tot = closed_trade_fee_entry_exit_usdt(t, taker_fee)
        wallet_change = round(profit - fee_in, 2)
        margin_t = _effective_margin(entry_px, size, leverage, t.get("margin"), cap_before)
        pct_pnl = _pct_pnl(profit, margin_t) if margin_t else ""
        cap_eq = float(lm.get("capital_equity_before_open") or 0)
        pct_pnl_capital = _pct_pnl_capital(profit, cap_eq) if cap_eq else ""
        rows.append({
            "id": len(rows) + 1,
            "symbol": symbol,
            "side": str(t.get("side", "")).upper(),
            "entry_time": _ts(t.get("entry_time")),
            "entry_price": t.get("entry_price"),
            "exit_time": _ts(t.get("exit_time")),
            "exit_price": t.get("exit_price"),
            "profit": round(profit, 2),
            "entry_fee": round(fe_x, 6),
            "fee_exit": round(fe_out, 6),
            "fee": round(fee_tot, 4),
            "wallet_change": wallet_change,
            "pct_pnl": pct_pnl,
            "pct_pnl_capital": pct_pnl_capital,
            "capital_after": cap_after if cap_after is not None else "",
            "exit_reason": t.get("exit_reason") or "",
            "entry_rsi": _n(t.get("entry_rsi")),
            "entry_ema_rsi": _n(t.get("entry_ema_rsi")),
            "entry_wma_rsi": _n(t.get("entry_wma_rsi")),
            "exit_rsi": _n(t.get("exit_rsi")),
            "exit_ema_rsi": _n(t.get("exit_ema_rsi")),
            "exit_wma_rsi": _n(t.get("exit_wma_rsi")),
        })
    return rows, symbol


@app.route("/api/paper/reconcile")
def api_paper_reconcile():
    """
    Double-check vốn / PnL so với CSV và state.
    slot=1: Paper trade; slot=2: Paper trade 2 (khác ví với slot=1).
    """
    try:
        from config import settings

        slot = int(request.args.get("slot", "1") or "1")
        status = get_status()
        if status.get("error"):
            return jsonify({"error": status["error"]})
        taker = float(getattr(settings, "TAKER_FEE", 0.0004))
        if slot == 2:
            trades = list(status.get("paper2_trades") or [])
            init_cap = float(status.get("paper2_initial_capital") or 0)
            bal = status.get("paper2_balance")
            has_open = bool(status.get("paper2_open_trade"))
        else:
            trades = list(status.get("paper_trades") or [])
            init_cap = float(status.get("paper_initial_capital") or 0)
            bal = status.get("paper_balance")
            has_open = bool(status.get("paper_open_trade"))
        rep = _reconcile_trades(
            trades,
            init_cap,
            taker,
            float(bal) if bal is not None else None,
            has_open,
        )
        rep["slot"] = slot
        return jsonify(rep)
    except Exception as e:
        return jsonify({"error": str(e)})


@app.route("/api/export/csv")
def api_export_csv():
    """Xuất CSV: capital_after = số bot đã ghi; entry_fee + wallet_change để cộng dồn ví (≠ chỉ SUM profit)."""
    try:
        slot = int(request.args.get("slot", "1") or "1")
        rows, symbol = _orders_for_csv(slot)
        buf = io.StringIO()
        if not rows:
            buf.write(
                "id,symbol,side,entry_time,entry_price,exit_time,exit_price,profit,entry_fee,fee_exit,fee,"
                "wallet_change,pct_pnl,pct_pnl_capital,capital_after,exit_reason,entry_rsi,entry_ema_rsi,"
                "entry_wma_rsi,exit_rsi,exit_ema_rsi,exit_wma_rsi\n"
            )
        else:
            cols = list(rows[0].keys())
            w = csv.DictWriter(buf, fieldnames=cols, lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        now = datetime.now(_tz_app)
        suffix = f"_p{slot}" if slot == 2 else ""
        filename = f"orders_{symbol}{suffix}_{now.strftime('%Y%m%d_%H%M')}.csv"
        return Response(
            buf.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    except Exception as e:
        return Response(f"Lỗi: {e}", status=500, mimetype="text/plain")


def run_web(host=None, port=None):
    from config import settings
    app.run(host=host or settings.WEB_HOST, port=port or settings.WEB_PORT, threaded=True, use_reloader=False)
