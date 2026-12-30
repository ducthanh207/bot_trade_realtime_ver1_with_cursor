# -*- coding: utf-8 -*-
"""[2026-12-30] Tab "Sao lưu" (/backup): danh sách bản sao lưu CSV nén, sao lưu ngay, tải về, xoá. Chỉ admin (như /live)."""

from __future__ import annotations

from flask import Blueprint, Response, jsonify, send_file

from web.disk_routes import _admin, _err, _need_admin, _page

bp = Blueprint("backup", __name__)


@bp.route("/backup")
def page_backup():
    return _page("backup.html", nav_active="backup")


@bp.route("/api/backups/list")
def api_backup_list():
    if not _admin():
        return _err("Cần đăng nhập admin", 401)
    from bot import backup
    items = backup.listing()
    return jsonify({"items": items, "total_size": sum(i["size"] for i in items), "keep_auto": backup.KEEP_AUTO,
                    "min_gap_min": backup.MIN_GAP_SEC // 60})


@bp.route("/api/backups/create", methods=["POST"])
def api_backup_create():
    bad = _need_admin()
    if bad:
        return bad
    from bot import backup
    files = backup.collect()
    if not files:
        return _err("Chưa có dữ liệu nào để sao lưu")
    p = backup.create("thu-cong", files)
    return jsonify({"ok": True, "name": p.name})


@bp.route("/api/backups/<name>/download")
def api_backup_download(name):
    if not _admin():
        return _err("Cần đăng nhập admin", 401)
    from bot import backup
    p = backup.path_of(name)
    if p is None:
        return _err("Không có bản sao lưu này", 404)
    return send_file(p, mimetype="application/zip", as_attachment=True, download_name=p.name)


@bp.route("/api/backups/<name>/delete", methods=["POST"])
def api_backup_delete(name):
    bad = _need_admin()
    if bad:
        return bad
    from bot import backup
    return jsonify({"ok": backup.delete(name)})
