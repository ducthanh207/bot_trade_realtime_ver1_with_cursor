/* [2026-11-21] Trang Chiến lược: danh sách đĩa, xem / tải .md, nạp đĩa (admin), paper cho đĩa (admin). */
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var V = window.BTView, esc = V.esc;
  var page = $("dkPage"), CSRF = page.dataset.csrf, ADMIN = page.dataset.admin === "1";
  var BLOCK_NAMES = {regime_cut: "Giai đoạn + cắt lỗ sớm", daily_cycle: "Chu kỳ ngày", cvd: "CVD",
    trend_filter_always: "Lọc trend EMA50", stop_atr_4h: "Stop ATR 4H", risk_sizing: "Size theo rủi ro"};
  var STATUS = {running: ["Đang chạy", "run"], paused: ["Tạm dừng", "pause"], stopped: ["Đã dừng", ""]};
  var disks = [], openId = null;
  function dkName(x) { return (x.name || "").indexOf(x.short) === 0 ? x.name : x.short + " — " + x.name; }

  function api(url, body, raw) {
    var o = {};
    if (body !== undefined) {
      o = {method: "POST", headers: {"X-CSRF-Token": CSRF}};
      if (raw) o.body = body; else { o.headers["Content-Type"] = "application/json"; o.body = JSON.stringify(body); }
    }
    return fetch(url, o).then(function (r) { return r.json().then(function (j) { if (!r.ok && !j.error) j.error = "Lỗi " + r.status; return j; }); });
  }

  function badges(d) {
    var h = "<span class='badge base'>" + esc(d.base.toUpperCase()) + "</span> ";
    h += d.blocks.map(function (b) { return "<span class='badge blk' title='" + esc(d.blocks_text[b]) + "'>" + esc(BLOCK_NAMES[b] || b) + "</span>"; }).join(" ");
    if (d.source !== "builtin") h += " <span class='badge up'>Đĩa nạp</span>";
    return h;
  }
  function paperLine(d) {
    if (d.own_page) return "<a class='btn sm' href='" + d.own_page + "'>Mở trang Paper " + esc(d.id) + "</a>";
    var p = d.paper || {}, st = STATUS[p.status] || STATUS.stopped;
    if (!p.in_paper) return "<span class='badge'>Chưa thêm vào Paper realtime</span>";
    var ret = p.initial_capital ? (p.balance / p.initial_capital - 1) * 100 : 0;
    return "<span class='badge " + st[1] + "'>Paper: " + st[0] + "</span> <span class='muted'>" + p.pairs.length + " cặp (" +
      esc((p.symbols || []).join(", ")) + ") · vốn " + V.num(p.balance, 2) + " (<span class='" + (ret >= 0 ? "pos" : "neg") + "'>" + V.money(ret) + "%</span>) · " +
      p.n_trades + " lệnh" + (p.n_open ? " · " + p.n_open + " đang mở" : "") + "</span>";
  }
  function paperBtns(d) {
    if (d.own_page) return "";
    var p = d.paper || {};
    if (p.in_paper) return "<a class='btn ok sm' href='/paper/d/" + encodeURIComponent(d.id) + "'>→ Mở tab Paper</a>" +
      (ADMIN ? "<button class='btn danger sm' data-rmp='" + esc(d.id) + "'>🗑 Xóa khỏi Paper</button>" : "");
    return ADMIN ? "<button class='btn primary sm' data-addp='" + esc(d.id) + "'>＋ Thêm vào Paper realtime</button>" : "";
  }
  function card(d) {
    var params = Object.keys(d.params || {});
    return "<article class='card'><div class='row' style='justify-content:space-between'><h2 style='margin:0'>" + esc(d.name) +
      "</h2><span class='badge'>" + esc(d.short) + "</span></div>" +
      "<p class='muted' style='margin:6px 0'>" + esc(d.description) + "</p><div class='row'>" + badges(d) + "</div>" +
      (params.length ? "<p class='muted' style='margin:6px 0 0'>Tham số riêng: " + params.map(function (k) { return esc(k) + "=" + esc(d.params[k]); }).join(", ") + "</p>" : "") +
      "<div class='row' style='margin-top:8px'>" + paperLine(d) + "</div>" +
      "<div class='row' style='margin-top:10px'>" + paperBtns(d) + "<button class='btn sm' data-open='" + esc(d.id) + "'>Chi tiết</button>" +
      "<a class='btn sm' href='/backtest?disk=" + encodeURIComponent(d.id) + "'>Backtest</a>" +
      "<a class='btn sm' href='/api/disks/" + encodeURIComponent(d.id) + "/md'>Tải .md</a>" +
      (ADMIN && d.source !== "builtin" ? "<button class='btn sm danger' data-del='" + esc(d.id) + "'>Xoá</button>" : "") +
      "</div></article>";
  }
  function load(reopen) {
    return api("/api/disks").then(function (r) {
      disks = r.disks || [];
      $("diskGrid").innerHTML = disks.map(card).join("");
      var errs = r.errors || {};
      $("loadErr").innerHTML = Object.keys(errs).length ? "<div class='notice err' style='margin-bottom:12px'>Đĩa lỗi, không nạp: " +
        Object.keys(errs).map(function (k) { return esc(k) + " — " + esc(errs[k]); }).join("; ") + "</div>" : "";
      if (reopen !== false && openId) openDisk(openId, true);
    });
  }
  $("diskGrid").addEventListener("click", function (e) {
    var o = e.target.dataset.open, del = e.target.dataset.del;
    if (e.target.dataset.addp) { openDisk(e.target.dataset.addp); return; }
    if (e.target.dataset.rmp) { removeFromPaper(e.target.dataset.rmp); return; }
    if (o) openDisk(o);
    if (del && confirm("Xoá đĩa " + del + "? (lịch sử paper của đĩa vẫn giữ trong file)")) {
      api("/api/disks/" + encodeURIComponent(del) + "/delete", {}).then(function (r) { if (r.error) alert(r.error); load(); });
    }
  });

  // ---------- chi tiết + paper ----------
  function removeFromPaper(id) {
    var del = confirm("Xóa pp " + id + " khỏi Paper realtime.\n\nOK = xóa luôn lịch sử lệnh/vốn paper của pp này.\nHủy = hỏi tiếp (có thể giữ lịch sử).");
    if (!del && !confirm("Gỡ khỏi Paper nhưng GIỮ lịch sử (thêm lại sẽ thấy tiếp)?")) return;
    api("/api/disks/" + encodeURIComponent(id) + "/paper/remove", {delete_history: del}).then(function (r) {
      if (r.error) alert(r.error); load();
    });
  }
  function paperPanel(d) {
    if (d.own_page) return "<p><a class='btn sm' href='" + d.own_page + "'>Paper " + esc(d.id) + " có trang riêng</a></p>";
    var p = d.paper || {};
    var h = "<section class='card' style='margin-top:10px' id='ppSec'><h2>Paper realtime</h2><div class='row'>" + paperLine(d) + "</div>";
    if (!ADMIN) return h + "<p class='muted'><a href='/live/login?next=/strategies'>Đăng nhập admin</a> để thêm pp này vào Paper realtime.</p></section>";
    if (p.in_paper) {
      return h + "<div class='row' style='margin-top:8px'><a class='btn ok sm' href='/paper/d/" + encodeURIComponent(d.id) + "'>→ Mở tab Paper</a>" +
        "<button class='btn danger sm' data-rmp='" + esc(d.id) + "'>🗑 Xóa khỏi Paper</button></div></section>";
    }
    var hasOld = p.n_trades || (p.pairs || []).length;
    return h + (hasOld ? "<p class='muted'>Đã có dữ liệu paper cũ (" + p.n_trades + " lệnh) — thêm lại sẽ dùng tiếp.</p>" : "") +
      "<div class='bt-form' style='margin-top:8px'>" +
      "<label class='field'><span>Cặp coin (cách nhau dấu phẩy)</span><input type='text' id='ppSyms' value='" + esc((p.symbols || []).join(",") || "BTCUSDT") + "'></label>" +
      "<label class='field'><span>Vốn</span><input type='number' id='ppCap' value='" + esc(p.initial_capital) + "'" + (p.n_trades ? " disabled" : "") + "></label>" +
      "<label class='field'><span>Đòn bẩy</span><input type='number' id='ppLev' value='" + esc(p.leverage) + "'></label>" +
      "<label class='field'><span>% vốn</span><input type='number' id='ppWct' value='" + esc(Math.round(p.wallet_pct * 1000) / 10) + "'></label></div>" +
      "<div class='row' style='margin-top:8px'><button class='btn primary sm' data-pp='add'>＋ Thêm vào Paper realtime</button>" +
      "<span class='muted' id='ppMsg'>Thêm xong sẽ ở trạng thái DỪNG — bấm Kích hoạt trong tab Paper.</span></div></section>";
  }
  function openDisk(id, keepScroll) {
    openId = id;
    api("/api/disks/" + encodeURIComponent(id)).then(function (d) {
      if (d.error) return;
      $("dkTitle").textContent = dkName(d);
      $("dkMd").href = "/api/disks/" + encodeURIComponent(id) + "/md";
      $("dkBt").href = "/backtest?disk=" + encodeURIComponent(id);
      var params = Object.keys(d.params || {});
      $("dkMeta").innerHTML = "<div class='row'>" + badges(d) + "</div><p class='muted'>" + esc(d.base_text) + "</p>" +
        d.blocks.map(function (b) { return "<p class='muted' style='margin:2px 0'>• <b>" + esc(BLOCK_NAMES[b] || b) + "</b>: " + esc(d.blocks_text[b]) + "</p>"; }).join("") +
        (params.length ? "<p class='muted'>Tham số riêng (chỉ cho đĩa này): " + params.map(function (k) { return esc(k) + "=" + esc(d.params[k]); }).join(", ") + "</p>"
          : "<p class='muted'>Không có tham số riêng: dùng theo .env.</p>");
      $("dkPaper").innerHTML = paperPanel(d);
      $("dkBody").innerHTML = d.body_html || "";
      $("dkDrawer").classList.add("open");
    });
  }
  $("dkPaper").addEventListener("click", function (e) {
    if (e.target.dataset.rmp) { removeFromPaper(e.target.dataset.rmp); return; }
    if (e.target.dataset.pp !== "add") return;
    $("ppMsg").textContent = "...";
    api("/api/disks/" + encodeURIComponent(openId) + "/paper/add", {symbols: $("ppSyms").value, capital: $("ppCap").disabled ? null : $("ppCap").value,
      leverage: $("ppLev").value, wallet_pct: $("ppWct").value}).then(function (r) {
      if (r.error) { $("ppMsg").innerHTML = "<span class='neg'>" + esc(r.error) + "</span>"; return; }
      location.href = "/paper/d/" + encodeURIComponent(openId);
    });
  });
  function close() { $("dkDrawer").classList.remove("open"); openId = null; }
  $("dkClose").addEventListener("click", close);
  $("dkDrawer").addEventListener("click", function (e) { if (e.target === this) close(); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") close(); });

  // ---------- nạp đĩa ----------
  if (ADMIN) {
    var text = "";
    $("btnPaste").addEventListener("click", function () { $("upText").style.display = ""; $("upText").focus(); });
    $("upFile").addEventListener("change", function () {
      var f = this.files[0]; if (!f) return;
      if (f.size > 64 * 1024) { $("upMsg").textContent = "File quá lớn (tối đa 64 KB)"; return; }
      f.text().then(function (t) { $("upText").value = t; $("upText").style.display = ""; check(); });
    });
    $("upText").addEventListener("input", function () { $("btnUpload").disabled = true; });
    function check() {
      text = $("upText").value;
      $("btnUpload").disabled = true; $("upMsg").textContent = "Đang kiểm tra...";
      api("/api/disks/validate", {text: text}).then(function (r) {
        if (r.error) { $("upMsg").innerHTML = "<span class='neg'>✗ " + esc(r.error) + "</span>"; $("upPreview").innerHTML = ""; return; }
        var d = r.disk;
        $("upMsg").innerHTML = d.conflict_builtin ? "<span class='neg'>✗ id '" + esc(d.id) + "' là đĩa có sẵn, đổi id khác</span>"
          : "<span class='pos'>✓ Hợp lệ</span>" + (d.replaces ? " — sẽ thay đĩa nạp cùng id" : "");
        $("btnUpload").disabled = !!d.conflict_builtin;
        $("upPreview").innerHTML = "<div class='card' style='background:#131722'><b>" + esc(dkName(d)) + "</b><div class='row' style='margin-top:6px'>" +
          badges(d) + "</div>" + (Object.keys(d.params).length ? "<p class='muted'>Tham số: " + Object.keys(d.params).map(function (k) { return esc(k) + "=" + esc(d.params[k]); }).join(", ") + "</p>" : "") + "</div>";
      });
    }
    $("btnCheck").addEventListener("click", check);
    $("btnUpload").addEventListener("click", function () {
      api("/api/disks/upload", {text: text}).then(function (r) {
        if (r.error) { $("upMsg").innerHTML = "<span class='neg'>✗ " + esc(r.error) + "</span>"; return; }
        $("upMsg").innerHTML = "<span class='pos'>✓ Đã nạp " + esc(r.disk.short) + ". Đĩa ở trạng thái paper DỪNG — bật trong Chi tiết.</span>";
        $("upText").value = ""; $("upPreview").innerHTML = ""; $("btnUpload").disabled = true;
        load();
      });
    });
  }
  load();
  setInterval(function () { if (!document.hidden) load(false); }, 30000);
})();
