# -*- coding: utf-8 -*-
import csv
import io
import json
import zipfile

import pytest

from bot import backup as B


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(B, "BACKUP_DIR", tmp_path / "backups")
    monkeypatch.setattr(B, "PAPER_STATE", tmp_path / "paper_state.json")
    monkeypatch.setattr(B, "DISK_PAPER", tmp_path / "disk_paper.json")
    monkeypatch.setattr(B, "PAPER_PAIRS", tmp_path / "paper_pairs.json")
    monkeypatch.setattr(B, "STRATEGY_DIR", tmp_path / "strategies")
    monkeypatch.setattr(B, "LIVE_STATE", tmp_path / "live_state.json")
    monkeypatch.setattr(B, "_last", {"fp": None, "t": 0.0})
    (tmp_path / "strategies").mkdir()
    (tmp_path / "strategies" / "pp9.md").write_text("---\ndisk: 1\nid: pp9\n---\n", encoding="utf-8")
    t = {"side": "LONG", "entry_price": 100.0, "exit_price": 110.0, "profit": 9.5, "entry_time": "2026-01-01T00:00:00", "note": "tiếng Việt"}
    (tmp_path / "paper_state.json").write_text(json.dumps({
        "paper_balance": 1009.5, "paper_trades": [t], "paper_status": "running", "paper_open_trade": None,
        "paper4_balance": 900.0, "paper4_trades": [], "paper4_open_trade": {"side": "SHORT", "entry_price": 5.0, "entry_time": "x"}}), encoding="utf-8")
    old = {"slots": {"7": {"symbol": "ETHUSDT", "balance": 50.0, "trades": [t], "open_trade": None, "status": "stopped"},
                     "8": {"balance": 10, "pairs": {"BTCUSDT": {"trades": [t, t], "open_trade": None}, "SOLUSDT": {"trades": [], "open_trade": None}}}}}
    (tmp_path / "disk_paper.json").write_text(json.dumps(old), encoding="utf-8")
    (tmp_path / "live_state.json").write_text(json.dumps({"bots": {"b1": {"trades": [t], "open_trade": None}}}), encoding="utf-8")
    return tmp_path


def _rows(z, name):
    return list(csv.DictReader(io.StringIO(z.read(name).decode("utf-8-sig"))))


def test_create_contains_csv_and_raw(env):
    p = B.create("thu-cong")
    assert p.exists() and B.NAME_RE.match(p.name)
    with zipfile.ZipFile(p) as z:
        names = set(z.namelist())
        assert {"README.txt", "paper_1_5/lenh_da_dong.csv", "paper_1_5/tong_quan.csv", "pp_chien_luoc/lenh_da_dong.csv",
                "trade_that/lenh_da_dong.csv", "chien_luoc/pp9.md", "raw/paper_state.json", "raw/disk_paper.json"} <= names
        assert not any("config" in n for n in names)  # không có khoá API
        r = _rows(z, "paper_1_5/lenh_da_dong.csv")
        assert r[0]["paper"] == "Paper 1" and r[0]["profit"] == "9.5" and r[0]["note"] == "tiếng Việt"
        assert [x["paper"] for x in _rows(z, "paper_1_5/lenh_dang_mo.csv")] == ["Paper 4"]
        d = _rows(z, "pp_chien_luoc/lenh_da_dong.csv")  # cả định dạng cũ lẫn nhiều cặp
        assert sorted((x["disk"], x["symbol"]) for x in d) == [("7", "ETHUSDT"), ("8", "BTCUSDT"), ("8", "BTCUSDT")]
        assert json.loads(z.read("raw/paper_state.json"))["paper_balance"] == 1009.5


def test_auto_only_when_changed(env, monkeypatch):
    assert B.check_and_backup() is not None            # lần đầu
    assert B.check_and_backup() is None                # không đổi
    ps = json.loads(B.PAPER_STATE.read_text(encoding="utf-8"))
    ps["paper_balance"] = 1234.0                       # đổi số dư (không phải lệnh) → vẫn không tạo bản mới
    B.PAPER_STATE.write_text(json.dumps(ps), encoding="utf-8")
    monkeypatch.setitem(B._last, "t", 0.0)
    assert B.check_and_backup() is None
    import time
    B._last["t"] = time.time()
    ps["paper_trades"].append({"side": "SHORT", "profit": -1.0})  # lệnh mới → sao lưu (khi đã quá khoảng cách tối thiểu)
    B.PAPER_STATE.write_text(json.dumps(ps), encoding="utf-8")
    assert B.check_and_backup() is None                # chưa đủ MIN_GAP_SEC
    monkeypatch.setitem(B._last, "t", 0.0)
    assert B.check_and_backup() is not None


def test_prune_and_names(env, monkeypatch):
    monkeypatch.setattr(B, "KEEP_AUTO", 2)
    for _ in range(4):
        B.create("khoi-dong")
    B.create("thu-cong")
    items = B.listing()
    assert sum(1 for i in items if not i["manual"]) == 2 and sum(1 for i in items if i["manual"]) == 1
    assert B.path_of("../x.zip") is None and B.path_of("backup_x.zip") is None
    assert B.delete(items[0]["name"]) and len(B.listing()) == 2


def test_web_admin_only(env, monkeypatch):
    from web import app as A
    c = A.app.test_client()
    assert c.get("/backup").status_code == 200
    for url in ("/api/backups/list", "/api/backups/backup_20260101-000000_thu-cong.zip/download"):
        assert c.get(url).status_code == 401
    assert c.post("/api/backups/create").status_code == 401
