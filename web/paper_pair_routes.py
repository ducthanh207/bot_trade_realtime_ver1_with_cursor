# -*- coding: utf-8 -*-
"""[2026-12-30] API cặp coin thêm cho Paper 1–5 (/api/paper_pairs/<1-5>/...). Xem: ai cũng xem được như trang Paper; ghi: admin + CSRF."""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from web.disk_routes import _err, _need_admin, _price

bp = Blueprint("paper_pairs", __name__)


@bp.route("/api/paper_pairs/<int:slot>")
def api_pairs(slot):
    from bot import paper_pairs
    try:
        return jsonify(paper_pairs.public(slot))
    except ValueError as e:
        return _err(e, 404)


@bp.route("/api/paper_pairs/<int:slot>/pair/<symbol>")
def api_pair_detail(slot, symbol):
    from bot import paper_pairs
    sym = symbol.upper()
    try:
        return jsonify(paper_pairs.public_pair(slot, sym, _price(sym)))
    except ValueError as e:
        return _err(e, 404)


@bp.route("/api/paper_pairs/<int:slot>/<path:action>", methods=["POST"])
def api_pairs_action(slot, action):
    bad = _need_admin()
    if bad:
        return bad
    from bot import paper_pairs
    data = request.get_json(silent=True) or {}
    sym = (data.get("symbol_target") or "").strip().upper() or None
    try:
        if action == "pair/add":
            paper_pairs.add_pair(slot, data.get("symbol"))
        elif action == "pair/remove" and sym:
            paper_pairs.remove_pair(slot, sym)
        elif action in ("pause", "resume", "stop") and sym:
            paper_pairs.set_pair_status(slot, sym, {"pause": "paused", "resume": "running", "stop": "stopped"}[action])
        elif action == "close" and sym:
            px = _price(sym)
            if px is None:
                return _err("Không lấy được giá hiện tại")
            paper_pairs.close_now(slot, sym, px)
        else:
            return _err("Thao tác không hợp lệ", 404)
    except (ValueError, TypeError) as e:
        return _err(e)
    return jsonify({"ok": True, "paper": paper_pairs.public(slot)})
