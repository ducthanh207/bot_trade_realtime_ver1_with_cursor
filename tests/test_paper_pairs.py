# -*- coding: utf-8 -*-
import pytest

from bot import paper_pairs as PP
from bot import state
from config import settings


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(PP, "STATE_FILE", tmp_path / "paper_pairs.json")
    monkeypatch.setattr(PP, "_state", {})
    monkeypatch.setattr(PP, "_loaded", True)
    state.set_paper4_initial_capital(1000.0)
    state.set_paper4_balance(1000.0)
    state.set_paper4_leverage(10.0)
    state.set_paper4_wallet_pct(0.2)
    state.set_paper4_status("running")
    state.restore_paper4_trades([{"side": "LONG", "profit": 5.0, "entry_price": 1, "exit_price": 2, "entry_time": "2026-01-01T00:00:00+00:00"}])
    yield
    state.paper4_clear_history()
    state.set_paper4_status("stopped")


def _open():
    import pandas as pd
    return {"side": "LONG", "entry_price": 100.0, "size": 1.0, "margin": 10.0, "notional": 100.0, "capital_before": 1000.0,
            "entry_time": pd.Timestamp("2026-01-01", tz="UTC"), "max_stop_capital_pct": 0.05}


def test_add_validate_and_primary(env):
    with pytest.raises(ValueError):
        PP.add_pair(4, settings.SYMBOL)          # cặp chính đã chạy sẵn
    with pytest.raises(ValueError):
        PP.add_pair(4, "BAD$")
    with pytest.raises(ValueError):
        PP.add_pair(9, "ETHUSDT")
    PP.add_pair(4, "ethusdt")
    assert list(PP.pairs_of(4)) == ["ETHUSDT"] and PP.active_pairs(4) == ["ETHUSDT"] and PP.any_active()
    state.set_paper4_status("stopped")
    assert PP.active_pairs(4) == []                  # Paper dừng → cặp thêm dừng theo
    state.set_paper4_status("running")
    PP.set_pair_status(4, "ETHUSDT", "paused")
    assert PP.effective_status(4, PP.pairs_of(4)["ETHUSDT"]) == "paused" and PP.active_pairs(4) == ["ETHUSDT"]


def test_shared_wallet_history_and_remove_keeps_trades(env):
    PP.add_pair(4, "ETHUSDT")
    PP.pairs_of(4)["ETHUSDT"]["open_trade"] = _open()
    with pytest.raises(ValueError):
        PP.remove_pair(4, "ETHUSDT")                 # còn lệnh mở
    c = PP.close_now(4, "ETHUSDT", 110.0)
    fee = 110 * settings.TAKER_FEE
    assert c["symbol"] == "ETHUSDT" and c["profit"] == pytest.approx(10 - fee)
    assert state.get_paper4_balance() == pytest.approx(1000 + 10 - fee)      # chung ví
    all_t = state.get_paper4_trades()
    assert len(all_t) == 2 and all_t[-1]["symbol"] == "ETHUSDT"              # lệnh vào lịch sử chung của Paper
    d = PP.public_pair(4, "ETHUSDT")
    assert d["n_trades"] == 1 and d["trades"][0]["idx"] == 1
    prim = PP.public_pair(4, settings.SYMBOL)                                # lệnh cũ không có symbol = cặp chính
    assert prim["n_trades"] == 1 and prim["is_primary"]
    pub = PP.public(4)
    assert [p["symbol"] for p in pub["pairs"]] == [settings.SYMBOL, "ETHUSDT"] and pub["n_trades"] == 2
    PP.remove_pair(4, "ETHUSDT")                                             # có lịch sử → chỉ dừng, lệnh vẫn còn
    assert PP.pairs_of(4)["ETHUSDT"]["status"] == "stopped" and len(state.get_paper4_trades()) == 2
    assert PP.active_pairs(4) == []
    PP.add_pair(4, "SOLUSDT")
    PP.remove_pair(4, "SOLUSDT")                                             # chưa có lệnh → bỏ hẳn
    assert "SOLUSDT" not in PP.pairs_of(4)


def test_make_api_isolated_open_and_cb(env):
    PP.add_pair(4, "ETHUSDT")
    base = {"get_status": state.get_paper4_status, "get_balance": state.get_paper4_balance, "set_balance": state.set_paper4_balance,
            "get_open": state.get_paper4_open_trade, "set_open": state.set_paper4_open_trade,
            "append_trade": state.append_paper4_trade, "set_last": state.set_paper4_last_trade,
            "get_lev": state.get_paper4_leverage, "get_wct": state.get_paper4_wallet_pct, "lookback": lambda: 15,
            "cb": {"get_losses": lambda: 0}, "on_opened": lambda ot: None, "on_closed": lambda c: None}
    api = PP._make_api(4, "ETHUSDT", base)
    assert api["get_open"]() is None
    api["set_open"](_open())
    assert state.get_paper4_open_trade() is None and PP.pairs_of(4)["ETHUSDT"]["open_trade"] is not None   # không đụng cặp chính
    api["cb"]["set_losses"](3)
    assert api["cb"]["get_losses"]() == 3 and state.get_paper4_consecutive_losses() == 0
    api["append_trade"]({"side": "LONG", "profit": 1.0})
    assert state.get_paper4_trades()[-1]["symbol"] == "ETHUSDT"
    assert api["get_lev"]() == 10.0 and api["get_balance"]() == 1000.0
    assert PP._make_api(4, "ETHUSDT", {**base, "cb": None})["cb"] is None   # Paper 1–2 không có circuit breaker


def test_step_all_runs_each_active_pair(env, monkeypatch):
    import bot.slot_engine as SE
    PP.add_pair(4, "ETHUSDT")
    PP.add_pair(4, "SOLUSDT")
    PP.set_pair_status(4, "SOLUSDT", "stopped")
    calls = []
    monkeypatch.setattr(SE, "step_slot", lambda slot, method, api, mkt: calls.append((slot, api["get_status"]())))

    class M:
        ok = True
    asked = []

    def get_market(sym, need_daily):
        asked.append(sym)
        return M()
    n = PP.step_all([(4, "4", {"get_status": state.get_paper4_status})], get_market)
    assert n == 1 and asked == ["ETHUSDT"] and calls == [(4, "running")]
    # một cặp lỗi không làm dừng cặp khác
    PP.set_pair_status(4, "SOLUSDT", "running")
    monkeypatch.setattr(SE, "step_slot", lambda *a: (_ for _ in ()).throw(RuntimeError("x")) if a[3] is None else None)
    assert PP.step_all([(4, "4", {"get_status": state.get_paper4_status})], lambda s, d: None if s == "ETHUSDT" else M()) == 1


def test_clear_history_resets_extra_pairs(env):
    PP.add_pair(4, "ETHUSDT")
    PP.pairs_of(4)["ETHUSDT"]["open_trade"] = _open()
    PP.pairs_of(4)["ETHUSDT"]["losses"] = 2
    state.paper4_clear_history()
    p = PP.pairs_of(4)["ETHUSDT"]
    assert p["open_trade"] is None and p["losses"] == 0 and p["status"] == "running"   # cặp vẫn còn trong danh sách


def test_persist_roundtrip(env, monkeypatch):
    PP.add_pair(4, "ETHUSDT")
    PP.pairs_of(4)["ETHUSDT"]["open_trade"] = _open()
    PP.save()
    monkeypatch.setattr(PP, "_state", {})
    PP.load()
    assert PP.pairs_of(4)["ETHUSDT"]["open_trade"]["entry_time"].year == 2026


def test_web(env):
    from web import app as A
    c = A.app.test_client()
    assert c.get("/api/paper_pairs/4").status_code == 200 and c.get("/api/paper_pairs/9").status_code == 404
    assert c.get(f"/api/paper_pairs/4/pair/{settings.SYMBOL}").status_code == 200
    assert c.get("/api/paper_pairs/4/pair/NOPEUSDT").status_code == 404
    assert c.post("/api/paper_pairs/4/pair/add", json={"symbol": "ETHUSDT"}).status_code == 401
    for u in ("/paper", "/paper2", "/paper3", "/paper4", "/paper5"):
        html = c.get(u).get_data(as_text=True)
        assert "Cặp coin chạy song song" in html and "paper_disk.js" in html, u


def test_orders_and_status_include_extra_pairs(env):
    from web import app as A
    PP.add_pair(4, "ETHUSDT")
    PP.pairs_of(4)["ETHUSDT"]["open_trade"] = _open()
    PP._prices["ETHUSDT"] = 90.0                       # LONG @100, giá 90, size 1 → -10
    c = A.app.test_client()
    orders = c.get("/api/orders?slot=4").get_json()["orders"]
    op = [o for o in orders if o["is_open"]]
    assert len(op) == 1 and op[0]["symbol"] == "ETHUSDT" and op[0]["pnl"] == -10.0 and op[0]["trade_key"] == "open:ETHUSDT"
    d = c.get("/api/status").get_json()
    assert d["paper4_orders_open_count"] == 1 and d["paper4_pnl_open"] == -10.0
    assert d["paper4_capital_open"] == pytest.approx(d["paper4_balance"] - 10.0)
    assert d["paper3_orders_open_count"] == 0           # Paper khác không bị ảnh hưởng
    PP.close_now(4, "ETHUSDT", 110.0)
    A._STATUS_CACHE["t"] = 0.0   # bỏ cache trạng thái ngắn hạn của web
    closed = [o for o in c.get("/api/orders?slot=4").get_json()["orders"] if not o["is_open"]]
    assert sorted(o["symbol"] for o in closed) == sorted([settings.SYMBOL, "ETHUSDT"])   # lệnh cũ = cặp chính, lệnh mới = ETH
    d = c.get("/api/status").get_json()
    assert d["paper4_orders_open_count"] == 0 and d["paper4_pnl_open"] == 0.0
