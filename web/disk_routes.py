# -*- coding: utf-8 -*-
"""
[2026-11-21] Trang "Chiến lược" (/strategies) và trang "Backtest" (/backtest).

/strategies: kho đĩa chiến lược (strategy/disks.py) — xem, tải .md, NẠP đĩa mới, xoá đĩa nạp, bật paper cho đĩa
             (PP6, PP6.1, PP7, đĩa nạp). Mọi thao tác ghi cần đăng nhập admin (LIVE_ADMIN_PASSWORD, như /live) + CSRF.
/backtest:   chọn đĩa, một hoặc nhiều cặp coin, khoảng ngày, vốn, tham số thử → chạy (mỗi cặp một job, tối đa 3 job
             song song); nến đã tải được giữ trong backtest/data_cache nên chạy lại rất nhanh; mọi kết quả được lưu
             (data/backtests) để xem lại và tải Excel.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime

from flask import Blueprint, Response, jsonify, render_template, request, session

bp = Blueprint("disks", __name__)
_SYMBOL_RE = re.compile(r"^[A-Z0-9]{2,20}USDT$")
MAX_SYMBOLS = 10
MAX_ZIP = 50  # [2026-11-22] số kết quả tối đa mỗi lần tải ZIP


def _admin():
    from web.live_routes import _logged_in
    return _logged_in()


def _need_admin():
    """None nếu được phép ghi; ngược lại trả response lỗi."""
    import hmac
    if not _admin():
        return jsonify({"ok": False, "error": "Cần đăng nhập admin (mật khẩu như trang Trade thật)"}), 401
    token = request.headers.get("X-CSRF-Token", "")
    if not token or not hmac.compare_digest(token, session.get("csrf", "")):
        return jsonify({"ok": False, "error": "Phiên hết hạn, tải lại trang"}), 403
    return None


def _page(template, **kw):
    resp = Response(render_template(template, is_admin=_admin(), csrf=session.get("csrf", "") if _admin() else "", **kw))
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _err(msg, code=400):
    return jsonify({"ok": False, "error": str(msg)}), code


# ------------------------------------------------------------------ trang
@bp.route("/strategies")
def page_strategies():
    return _page("strategies.html", nav_active="strategies")


@bp.route("/paper/d/<disk_id>")
@bp.route("/paper/d/<disk_id>/<symbol>")
def page_paper_disk(disk_id, symbol=None):
    """Tab Paper realtime của 1 pp thêm từ Chiến lược. /paper/d/<id>/<cặp> = cửa sổ chi tiết riêng cho 1 cặp."""
    from strategy import disks
    from bot import disk_paper
    d = disks.find_disk(disk_id)
    if d is None or disk_id in disk_paper.OWN_PAGE_IDS:
        return Response("Không có pp này", status=404)
    return _page("paper_disk.html", nav_active="pd:" + disk_id, disk=d.to_public(), solo_symbol=(symbol or "").upper())


@bp.route("/backtest")
def page_backtest():
    from config import settings
    return _page("backtest.html", nav_active="backtest", default_symbol=settings.SYMBOL,
                 default_lev=float(settings.LEVERAGE), default_wct=float(settings.WALLET_PCT) * 100)


# ------------------------------------------------------------------ đĩa
def _disk_row(d, with_paper=True):
    from bot import disk_paper
    row = d.to_public()
    row["own_page"] = {"1": "/paper", "2": "/paper2", "3": "/paper3", "4": "/paper4", "5": "/paper5"}.get(d.id)
    if with_paper and d.id not in disk_paper.OWN_PAGE_IDS:
        p = disk_paper.public(d.id)
        p.pop("trades", None)
        row["paper"] = p
    return row


@bp.route("/api/disks")
def api_disks():
    from strategy import disks
    return jsonify({
        "disks": [_disk_row(d) for d in disks.sorted_disks()],
        "errors": disks.load_errors(),
        "blocks": {k: v[0] for k, v in disks.BLOCKS.items()},
        "bases": disks.BASES,
        "is_admin": _admin(),
    })


@bp.route("/api/disks/schema")
def api_disk_schema():
    from strategy import disks
    sc = disks.param_schema()
    return jsonify({k: {"type": v["type"].__name__, "default": v["default"], "enum": v.get("enum")} for k, v in sorted(sc.items())})


@bp.route("/api/disks/<disk_id>")
def api_disk(disk_id):
    from strategy import disks
    d = disks.find_disk(disk_id)
    if d is None:
        return _err("Không có đĩa này", 404)
    row = _disk_row(d)
    row["body_html"] = disks.render_markdown_safe(d.body)
    return jsonify(row)


@bp.route("/api/disks/<disk_id>/md")
def api_disk_md(disk_id):
    from strategy import disks
    d = disks.find_disk(disk_id)
    if d is None or not d.text:
        return _err("Không có đĩa này", 404)
    safe = re.sub(r"[^a-z0-9_.-]", "_", d.id)
    resp = Response(d.text, mimetype="text/markdown; charset=utf-8")
    resp.headers["Content-Disposition"] = f'attachment; filename="dia_{safe}.md"'
    return resp


def _upload_text():
    f = request.files.get("file")
    if f is not None:
        raw = f.read(70 * 1024)
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError("File phải là văn bản UTF-8 (.md)")
    data = request.get_json(silent=True) or {}
    return str(data.get("text") or "")


@bp.route("/api/disks/validate", methods=["POST"])
def api_disk_validate():
    """Kiểm tra đĩa (không lưu) — xem trước trước khi nạp."""
    bad = _need_admin()
    if bad:
        return bad
    from strategy import disks
    try:
        d = disks.parse_disk(_upload_text(), source="upload")
    except (ValueError, disks.DiskError) as e:
        return _err(e)
    ex = disks.find_disk(d.id)
    row = d.to_public()
    row["body_html"] = disks.render_markdown_safe(d.body)
    row["replaces"] = bool(ex and ex.source == "upload")
    row["conflict_builtin"] = bool(ex and ex.source == "builtin")
    return jsonify({"ok": True, "disk": row})


@bp.route("/api/disks/upload", methods=["POST"])
def api_disk_upload():
    bad = _need_admin()
    if bad:
        return bad
    from strategy import disks
    from bot import disk_paper
    try:
        text = _upload_text()
        d = disks.parse_disk(text, source="upload")
        ex = disks.find_disk(d.id)
        if ex is not None and ex.source == "upload" and disk_paper.has_open_trade(d.id):
            return _err("Đĩa này đang có lệnh paper mở — đóng lệnh trước rồi mới thay đĩa")
        d = disks.install_disk(text)
    except (ValueError, disks.DiskError) as e:
        return _err(e)
    return jsonify({"ok": True, "disk": _disk_row(d)})


@bp.route("/api/disks/<disk_id>/delete", methods=["POST"])
def api_disk_delete(disk_id):
    bad = _need_admin()
    if bad:
        return bad
    from strategy import disks
    from bot import disk_paper
    if disk_paper.has_open_trade(disk_id):
        return _err("Đĩa đang có lệnh paper mở — đóng lệnh trước")
    try:
        disks.remove_disk(disk_id)
    except disks.DiskError as e:
        return _err(e)
    disk_paper.set_status(disk_id, "stopped")
    return jsonify({"ok": True})


# ------------------------------------------------------------------ paper của đĩa
def _paper_check(disk_id):
    from bot import disk_paper
    from strategy import disks
    if disks.find_disk(disk_id) is None or disk_id in disk_paper.OWN_PAGE_IDS:
        return _err("Không có khe paper cho đĩa này", 404)
    return None


def _price(symbol):
    from exchange.binance_client import BinanceClient
    try:
        df = BinanceClient().get_klines_1m(symbol, limit=2)
        if df is not None and not df.empty:
            return float(df["close"].iloc[-1])
    except Exception:
        pass
    return None


@bp.route("/api/paper/disks")
def api_paper_disks():
    """Danh sách đĩa đã thêm vào tab Paper (cho menu dropdown + trang Chiến lược)."""
    from bot import disk_paper
    from strategy import disks
    out = []
    for did in disk_paper.in_paper_ids():
        d = disks.find_disk(did)
        if d is None:
            continue
        p = disk_paper.public(did)
        out.append({"id": did, "short": d.to_public().get("short"), "name": d.name, "status": p["status"], "n_pairs": len(p["pairs"]),
                    "n_open": p["n_open"]})
    return jsonify({"disks": out})


@bp.route("/api/disks/<disk_id>/paper")
def api_disk_paper(disk_id):
    from bot import disk_paper
    bad = _paper_check(disk_id)
    if bad:
        return bad
    return jsonify(disk_paper.public(disk_id))


@bp.route("/api/disks/<disk_id>/paper/trades")
def api_disk_paper_trades(disk_id):
    from bot import disk_paper
    bad = _paper_check(disk_id)
    if bad:
        return bad
    return jsonify({"trades": disk_paper.all_trades(disk_id)})


@bp.route("/api/disks/<disk_id>/paper/pair/<symbol>")
def api_disk_paper_pair(disk_id, symbol):
    """Chi tiết 1 (pp + cặp): thống kê + lịch sử lệnh — cho popup Chi tiết."""
    from bot import disk_paper
    bad = _paper_check(disk_id)
    if bad:
        return bad
    try:
        return jsonify(disk_paper.public_pair(disk_id, symbol.upper(), _price(symbol.upper())))
    except ValueError as e:
        return _err(e, 404)


@bp.route("/api/disks/<disk_id>/paper/<path:action>", methods=["POST"])
def api_disk_paper_action(disk_id, action):
    bad = _need_admin()
    if bad:
        return bad
    from bot import disk_paper
    bad = _paper_check(disk_id)
    if bad:
        return bad
    data = request.get_json(silent=True) or {}
    sym = (data.get("symbol_target") or "").strip().upper() or None  # cặp được thao tác (khác với 'symbol' = cặp thêm mới)
    try:
        if action == "add":
            disk_paper.add_to_paper(disk_id, data.get("symbols") or data.get("symbol"), data.get("capital"),
                                    data.get("leverage"), data.get("wallet_pct"))
        elif action == "remove":
            disk_paper.remove_from_paper(disk_id, delete_history=bool(data.get("delete_history")))
        elif action == "start":
            disk_paper.start(disk_id, capital=data.get("capital"), leverage=data.get("leverage"),
                             wallet_pct=data.get("wallet_pct"), symbol=data.get("symbol"), symbols=data.get("symbols"))
        elif action in ("pause", "stop"):
            st = "paused" if action == "pause" else "stopped"
            if sym:
                disk_paper.set_pair_status(disk_id, sym, st)
            else:
                disk_paper.set_status(disk_id, st)
        elif action == "resume" and sym:
            disk_paper.set_pair_status(disk_id, sym, "running")
        elif action == "settings":
            with disk_paper._lock:
                disk_paper._apply_params(disk_paper.slot(disk_id), data.get("capital"), data.get("leverage"), data.get("wallet_pct"))
                disk_paper.save()
        elif action == "pair/add":
            disk_paper.add_pair(disk_id, data.get("symbol"))
        elif action == "pair/remove" and sym:
            disk_paper.remove_pair(disk_id, sym, delete_history=bool(data.get("delete_history")))
        elif action == "reset":
            disk_paper.reset(disk_id, capital=data.get("capital"), symbol=sym)
        elif action == "hide" and sym:
            disk_paper.toggle_hidden(disk_id, sym, int(data.get("idx")), bool(data.get("hidden", True)))
        elif action == "close":
            sym = sym or next(iter(disk_paper.slot(disk_id)["pairs"]), None)
            px = _price(sym) if sym else None
            if px is None:
                return _err("Không lấy được giá hiện tại")
            disk_paper.close_now(disk_id, px, reason="MANUAL_WEB", symbol=sym)
        else:
            return _err("Thao tác không hợp lệ", 404)
    except (ValueError, TypeError) as e:
        return _err(e)
    return jsonify({"ok": True, "paper": disk_paper.public(disk_id)})


# ------------------------------------------------------------------ backtest
@bp.route("/api/backtest/run", methods=["POST"])
def api_backtest_run():
    """Một đĩa × nhiều cặp: mỗi cặp một job (xếp hàng, tối đa 3 chạy cùng lúc). Trả danh sách job + mã lô."""
    from backtest import web_backtest
    from config import settings
    from strategy import disks
    data = request.get_json(silent=True) or {}
    method = str(data.get("method") or "").strip().lower()
    if disks.find_disk(method) is None:
        return _err("Chọn đĩa chiến lược")
    syms = data.get("symbols") or []
    if isinstance(syms, str):
        syms = re.split(r"[\s,;]+", syms)
    syms = [s.strip().upper() for s in syms if s and s.strip()]
    syms = list(dict.fromkeys(s if s.endswith("USDT") else s + "USDT" for s in syms)) or [settings.SYMBOL]
    if len(syms) > MAX_SYMBOLS:
        return _err(f"Tối đa {MAX_SYMBOLS} cặp mỗi lần")
    bad = [s for s in syms if not _SYMBOL_RE.match(s)]
    if bad:
        return _err(f"Cặp không hợp lệ: {', '.join(bad)}")
    start, end = str(data.get("start_date") or ""), (str(data.get("end_date") or "") or None)
    try:
        datetime.strptime(start, "%Y-%m-%d")
        if end:
            datetime.strptime(end, "%Y-%m-%d")
    except ValueError:
        return _err("Ngày không hợp lệ (dùng YYYY-MM-DD)")
    try:
        capital = float(data.get("initial_capital") or 1000)
        leverage = float(data.get("leverage") or settings.LEVERAGE)
        wct = float(data.get("wallet_pct") or settings.WALLET_PCT)
        wct = wct / 100.0 if wct > 1 else wct
        if not (1 <= capital <= 1e9 and 1 <= leverage <= 125 and 0 < wct <= 1):
            raise ValueError
    except (TypeError, ValueError):
        return _err("Vốn / đòn bẩy / % vốn không hợp lệ")
    params = data.get("params") or {}
    try:
        if isinstance(params, str):
            params = _parse_kv(params)
        params = disks.check_params(params)
    except (ValueError, disks.DiskError) as e:
        return _err(e)
    batch = uuid.uuid4().hex[:10]
    jobs = []
    for s in syms:
        jid = web_backtest.submit(
            method=method, symbol=s, start=start, end=end, initial_capital=capital, leverage=leverage,
            wallet_pct=wct, lookback_trades=int(getattr(settings, "LOOKBACK_TRADES", 15)), overrides=params, batch=batch,
        )
        jobs.append({"job_id": jid, "symbol": s})
    return jsonify({"ok": True, "batch": batch, "jobs": jobs})


def _parse_kv(text: str) -> dict:
    """'M7_RISK_PCT=0.01\\nM6_EXIT_MODE=close' → dict (số / true-false / chữ)."""
    from strategy.disks import _scalar
    out = {}
    for ln in str(text).splitlines():
        ln = ln.split("#", 1)[0].strip()
        if not ln:
            continue
        k, sep, v = ln.replace(":", "=", 1).partition("=")
        if not sep:
            raise ValueError(f"Dòng '{ln}' cần dạng TÊN=giá trị")
        out[k.strip().upper()] = _scalar(v, 0)
    return out


@bp.route("/api/backtests")
def api_backtests():
    from backtest import results_store, web_backtest
    running = []
    for jid, j in list(web_backtest._jobs.items()):
        if "result" not in j:
            p = j.get("params") or {}
            running.append({"id": jid, "method": p.get("method"), "symbol": p.get("symbol"), "batch": p.get("batch"),
                            "queued": "started" not in j})
    return jsonify({"items": results_store.listing(int(request.args.get("limit", 100))),
                    "running": running, "cache": results_store.cache_overview(), "is_admin": _admin()})


@bp.route("/api/backtests/<job_id>")
def api_backtest_saved(job_id):
    from backtest import web_backtest
    d = web_backtest.status(job_id)
    if d.get("state") == "unknown":
        return _err("Không có kết quả này", 404)
    return jsonify(d)


@bp.route("/api/backtests/<job_id>/delete", methods=["POST"])
def api_backtest_delete(job_id):
    bad = _need_admin()
    if bad:
        return bad
    from backtest import results_store
    return jsonify({"ok": results_store.delete(job_id)})


@bp.route("/api/backtests/zip")
def api_backtests_zip():
    """[2026-11-22] Tải nhiều kết quả đã chọn thành 1 file ZIP = 1 thư mục gồm các file Excel (cùng quy tắc tên như
    tải lẻ: Tổng quan, Biểu đồ PnL, Lệnh) + TONG_HOP.xlsx so sánh nhanh. ?ids=a,b,c (tối đa MAX_ZIP)."""
    import io
    import time
    import zipfile

    from backtest import results_store, web_backtest
    from backtest.xlsx_export import _vn_time, backtest_filename, backtest_result_xlsx, summary_xlsx

    ids = [i for i in re.split(r"[\s,]+", request.args.get("ids", "")) if re.match(r"^[a-f0-9]{8,32}$", i)]
    ids = list(dict.fromkeys(ids))
    if not ids:
        return _err("Chưa chọn kết quả nào", 400)
    if len(ids) > MAX_ZIP:
        return _err(f"Chọn tối đa {MAX_ZIP} kết quả mỗi lần tải", 400)
    stamp = _vn_time(time.time()).replace("-", "").replace(" ", "-").replace(":", "")
    folder = f"backtest_{stamp}_{len(ids)}-ket-qua"
    buf, entries, used = io.BytesIO(), [], set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for jid in ids:
            d = web_backtest.status(jid)
            if d.get("state") != "done" or d.get("error"):
                continue
            meta = results_store.meta(jid)
            name = backtest_filename(d, meta, jid)
            base, k = name[:-5], 2
            while name in used:
                name, k = f"{base}_{k}.xlsx", k + 1
            used.add(name)
            z.writestr(f"{folder}/{name}", backtest_result_xlsx(d, meta, jid))
            entries.append((name, d, meta))
        if not entries:
            return _err("Không tìm thấy kết quả nào đã chọn", 404)
        z.writestr(f"{folder}/TONG_HOP.xlsx", summary_xlsx(entries))
    resp = Response(buf.getvalue(), mimetype="application/zip")
    resp.headers["Content-Disposition"] = f'attachment; filename="{folder}.zip"'
    return resp
