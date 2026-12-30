/* [2026-12-30] Tab Paper realtime của 1 pp (đĩa) thêm từ Chiến lược.
   - nhiều cặp coin chạy song song, chung 1 ví; bảng cặp + lọc lệnh theo cặp
   - nút "Chi tiết" mở cửa sổ nổi KÉO THẢ được (nhiều cửa sổ cùng lúc), thao tác trên đúng pp + cặp đó. */
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var V = window.BTView, esc = V.esc;
  var page = $("pdPage"), DID = page.dataset.disk, CSRF = page.dataset.csrf, ADMIN = page.dataset.admin === "1";
  var SOLO = page.dataset.solo || "";
  var ST = {running: ["chạy", "run"], paused: ["tạm dừng", "pause"], stopped: ["dừng", ""]};
  var SLOT = page.dataset.mode === "slot";   // [2026-12-30] panel cặp coin trong trang Paper 1–5 (không có thanh vốn / bảng lệnh riêng)
  var base = page.dataset.base || ("/api/disks/" + encodeURIComponent(DID) + "/paper");
  var TITLE = SLOT ? "Paper " + DID : DID.toUpperCase();
  var data = null, filter = "", wins = {}, zTop = 100, trades = [];

  function api(url, body) {
    var o = {};
    if (body !== undefined) o = {method: "POST", headers: {"X-CSRF-Token": CSRF, "Content-Type": "application/json"}, body: JSON.stringify(body)};
    return fetch(url, o).then(function (r) { return r.json().then(function (j) { if (!r.ok && !j.error) j.error = "Lỗi " + r.status; return j; }); });
  }
  function msg(t, bad) { $("pdMsg").innerHTML = t ? "<div class='notice" + (bad ? " err" : "") + "' style='margin-bottom:8px'>" + esc(t) + "</div>" : ""; }
  function cls(v) { return Number(v) >= 0 ? "pos" : "neg"; }
  function badge(st) { var s = ST[st] || ST.stopped; return "<span class='badge " + s[1] + "'>" + s[0] + "</span>"; }

  // ---------------------------------------------------------- tab chính
  function render() {
    var d = data, ret = d.initial_capital ? (d.balance / d.initial_capital - 1) * 100 : 0;
    if ($("pdStatus")) { $("pdStatus").className = "badge " + (ST[d.status] || ST.stopped)[1]; $("pdStatus").textContent = (ST[d.status] || ST.stopped)[0]; }
    var ae = document.activeElement;
    if (!SLOT && ae !== $("pdCap") && ae !== $("pdLev") && ae !== $("pdWct")) {
      var has = d.n_trades || d.n_open;
      $("pdCap").value = d.initial_capital; $("pdCap").disabled = !!has; $("pdCap").title = has ? "Đã có lệnh — xóa lịch sử để đổi vốn" : "";
      $("pdLev").value = d.leverage; $("pdWct").value = Math.round(d.wallet_pct * 1000) / 10;
    }
    $("pdChips").innerHTML = "<span class='chip" + (filter ? "" : " on") + "' data-f=''>Tất cả</span>" + d.pairs.map(function (p) {
      return "<span class='chip" + (filter === p.symbol ? " on" : "") + "' data-f='" + esc(p.symbol) + "'>" + esc(p.symbol) + (p.is_primary ? " <small>(chính)</small>" : "") +
        (ADMIN && !p.is_primary ? "<span class='x' data-rm='" + esc(p.symbol) + "' title='Gỡ cặp'>✕</span>" : "") + "</span>";
    }).join("");
    if ($("pdStats")) $("pdStats").innerHTML = "<span>Vốn ví: <b>" + V.num(d.balance, 2) + "</b> (<span class='" + cls(ret) + "'>" + V.money(ret) + "%</span>)</span>" +
      "<span>Lệnh hoàn thành: " + d.n_trades + "</span><span>Đang mở: " + d.n_open + "</span>" +
      "<span>Winrate: " + (d.n_trades ? Math.round(d.wins / d.n_trades * 100) : 0) + "%</span>" +
      "<span>PNL_Open: <span class='" + cls(d.unrealized_pnl || 0) + "'>" + V.money(d.unrealized_pnl || 0) + "</span></span>" +
      "<span>Capital_Open: " + V.num(Number(d.balance) + Number(d.unrealized_pnl || 0), 2) + "</span>" +
      "<span class='muted'>Bắt đầu: " + (d.started_at ? V.tshort(d.started_at) : "—") + "</span>";
    $("pdPairs").innerHTML = d.pairs.map(function (p) {
      var o = p.open_trade;
      return "<tr><td><span class='badge'>" + esc(p.symbol) + "</span></td><td>" + badge(p.effective_status) + "</td><td>" + p.n_trades +
        "</td><td>" + (p.n_trades ? Math.round(p.wins / p.n_trades * 100) : 0) + "%</td><td class='" + cls(p.pnl) + "'>" + V.money(p.pnl) +
        "</td><td>" + (o ? "<span class='" + (o.side === "LONG" ? "pos" : "neg") + "'>" + esc(o.side) + "</span> @ " + V.num(o.entry_price, 4) : "—") +
        "</td><td><button class='btn primary sm' data-detail='" + esc(p.symbol) + "'>🔍 Chi tiết</button></td></tr>";
    }).join("") || "<tr><td colspan='7' class='muted'>Chưa có cặp nào — thêm cặp ở trên.</td></tr>";
    if ($("pdTrades")) renderTrades();
    if (SLOT) applyOrdersFilter();
  }
  // Trang Paper 1–5: lọc bảng lệnh có sẵn (#ordersBody, do paper.js vẽ) theo cặp đang chọn. Lệnh cũ không có symbol = cặp chính.
  var obs = null;
  function applyOrdersFilter() {
    var body = document.getElementById("ordersBody"); if (!body) return;
    var prim = (data && data.primary) || page.dataset.primary || "";
    var run = function () {
      Array.prototype.forEach.call(body.rows, function (tr) {
        var sym = (tr.cells[1] ? tr.cells[1].textContent : "").trim() || prim;
        tr.style.display = (!filter || sym === filter) ? "" : "none";
      });
    };
    run();
    if (!obs) { obs = new MutationObserver(function () { if (filter) run(); }); obs.observe(body, {childList: true}); }
  }
  function drawMain(rows) {   // biểu đồ giống trang Paper 1–5: vốn theo thời gian + profit từng lệnh (theo lọc cặp)
    var closed = rows.filter(function (t) { return !t.open; }).slice().reverse(), c = Number(data.initial_capital) || 0;
    var cap = closed.map(function (t) { c += Number(t.profit || 0); return c; });
    if ($("pdChartCap")) miniLine($("pdChartCap"), cap);
    if ($("pdChartProfit")) miniBars($("pdChartProfit"), closed.map(function (t) { return Number(t.profit || 0); }));
  }
  function renderTrades() {
    var rows = trades.filter(function (t) { return !t.hidden && (!filter || t.symbol === filter); });
    drawMain(rows);
    $("pdTrades").innerHTML = rows.map(function (t) {
      var op = t.open;
      return "<tr><td><span class='badge'>" + esc(t.symbol) + "</span></td><td class='" + (t.side === "LONG" ? "pos" : "neg") + "'>" + esc(t.side) +
        "</td><td>" + V.tshort(t.entry_time) + "</td><td>" + V.num(t.entry_price, 4) + "</td><td>" + (op ? "—" : V.tshort(t.exit_time)) +
        "</td><td>" + (op ? "—" : V.num(t.exit_price, 4)) + "</td><td class='" + cls(t.profit || 0) + "'>" + (op ? "<span class='muted'>đang mở</span>" : V.money(t.profit)) +
        "</td><td>" + esc(t.exit_reason || "") + "</td></tr>";
    }).join("") || "<tr><td colspan='8' class='muted'>Chưa có lệnh.</td></tr>";
  }
  function load() {
    return Promise.all([api(base), SLOT ? Promise.resolve({}) : api(base + "/trades")]).then(function (r) {
      if (r[0].error) { msg(r[0].error, true); return; }
      data = r[0]; trades = r[1].trades || []; render();
      Object.keys(wins).forEach(function (k) { refreshWin(k); });
    });
  }

  function post(action, body, after) {
    msg("...");
    return api(base + "/" + action, body || {}).then(function (r) {
      if (r.error) { msg(r.error, true); return r; }
      msg(""); if (after) after(r); return load().then(function () { return r; });
    });
  }
  function ctlBody() { return {capital: $("pdCap").disabled ? null : $("pdCap").value, leverage: $("pdLev").value, wallet_pct: $("pdWct").value}; }

  if (!SOLO) {
    if ($("pdCtl")) $("pdCtl").addEventListener("click", function (e) {
      var a = e.target.dataset.act; if (!a) return;
      if (a === "reset" && !confirm("Xóa lịch sử MỌI cặp của pp này và đặt lại vốn? (không thể hoàn tác)")) return;
      if (a === "remove") {
        var del = confirm("Gỡ pp này khỏi tab Paper.\n\nOK = gỡ và XÓA luôn lịch sử lệnh.\nHủy = tiếp tục hỏi (có thể giữ lịch sử).");
        if (!del && !confirm("Gỡ pp khỏi Paper nhưng GIỮ lịch sử (thêm lại sẽ thấy tiếp)?")) return;
        post("remove", {delete_history: del}, function () { location.href = "/strategies"; });
        return;
      }
      var body = (a === "start" || a === "settings") ? ctlBody() : (a === "reset" ? {capital: $("pdCap").value} : {});
      post(a, body);
    });
    var addPair = document.querySelector("[data-act='pair/add']");
    if (addPair) addPair.addEventListener("click", function () {
      post("pair/add", {symbol: $("pdNewSym").value}, function () { $("pdNewSym").value = ""; });
    });
    $("pdChips").addEventListener("click", function (e) {
      var rm = e.target.dataset.rm;
      if (rm) {
        e.stopPropagation();
        if (SLOT) { if (confirm("Gỡ cặp " + rm + " khỏi " + TITLE + "?\nLịch sử lệnh đã đóng của cặp vẫn được GIỮ trong bảng lệnh.")) post("pair/remove", {symbol_target: rm}); return; }
        var del = confirm("Gỡ cặp " + rm + " khỏi pp?\nOK = gỡ và XÓA lịch sử cặp này.\nHủy = hỏi tiếp (có thể giữ lịch sử).");
        if (!del && !confirm("Gỡ " + rm + " nhưng GIỮ lịch sử cặp?")) return;
        post("pair/remove", {symbol_target: rm, delete_history: del}); return;
      }
      if (e.target.dataset.f !== undefined) { filter = e.target.dataset.f; render(); }
    });
    $("pdPairs").addEventListener("click", function (e) { var s = e.target.dataset.detail; if (s) openWin(s); });
    if ($("pdCsv")) $("pdCsv").addEventListener("click", function () {
      var rows = [["symbol", "side", "entry_time", "entry_price", "exit_time", "exit_price", "profit", "reason"]];
      trades.forEach(function (t) { if (!t.hidden && !t.open && (!filter || t.symbol === filter)) rows.push([t.symbol, t.side, t.entry_time, t.entry_price, t.exit_time, t.exit_price, t.profit, t.exit_reason]); });
      var a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([rows.map(function (r) { return r.join(","); }).join("\n")], {type: "text/csv"}));
      a.download = DID + (filter ? "_" + filter : "_all") + ".csv"; a.click();
    });
  }

  // ---------------------------------------------------------- chi tiết 1 cặp (nội dung dùng cho cửa sổ nổi + trang riêng)
  function miniLine(cv, pts) {
    var dpr = window.devicePixelRatio || 1, W = cv.clientWidth || 300, H = cv.clientHeight || 110;
    cv.width = W * dpr; cv.height = H * dpr; var g = cv.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
    if (!pts.length) { g.fillStyle = "#787b86"; g.font = "12px sans-serif"; g.fillText("Chưa có dữ liệu", 10, 20); return; }
    var mn = Math.min.apply(null, pts.concat([0])), mx = Math.max.apply(null, pts.concat([0])); if (mx - mn < 1e-9) mx += 1;
    var X = function (i) { return 6 + i / Math.max(1, pts.length - 1) * (W - 12); }, Y = function (v) { return 8 + (mx - v) / (mx - mn) * (H - 16); };
    g.strokeStyle = "#2a2e39"; g.beginPath(); g.moveTo(0, Y(0)); g.lineTo(W, Y(0)); g.stroke();
    g.strokeStyle = "#2962ff"; g.lineWidth = 2; g.beginPath(); pts.forEach(function (v, i) { i ? g.lineTo(X(i), Y(v)) : g.moveTo(X(i), Y(v)); }); g.stroke();
  }
  function miniBars(cv, vals) {
    var dpr = window.devicePixelRatio || 1, W = cv.clientWidth || 300, H = cv.clientHeight || 110;
    cv.width = W * dpr; cv.height = H * dpr; var g = cv.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
    if (!vals.length) return;
    var m = Math.max.apply(null, vals.map(Math.abs).concat([1e-9])), bw = Math.max(2, Math.min(18, (W - 12) / vals.length - 2)), y0 = H / 2;
    vals.forEach(function (v, i) { g.fillStyle = v >= 0 ? "#26a69a" : "#ef5350"; var h = Math.abs(v) / m * (H / 2 - 6); g.fillRect(6 + i * (bw + 2), v >= 0 ? y0 - h : y0, bw, Math.max(1, h)); });
  }
  function detailHtml(sym, d) {
    var ot = d.open_trade, h = "<div class='pd-bar' style='margin-bottom:10px'>" +
      "<span>Lệnh: <b>" + d.n_trades + "</b></span><span>Winrate: <b>" + (d.n_trades ? Math.round(d.wins / d.n_trades * 100) : 0) + "%</b></span>" +
      "<span>PNL: <b class='" + cls(d.pnl) + "'>" + V.money(d.pnl) + "</b></span><span>Max DD: <b>" + V.num(d.max_drawdown, 2) + "</b></span>" +
      "<span>Phí vào: " + V.num(d.total_fee, 2) + "</span><span>Đòn bẩy " + d.leverage + "x · " + Math.round(d.wallet_pct * 100) + "% vốn</span></div>";
    h += "<div class='pd-charts'><div class='card'><div class='muted'>PNL cộng dồn của " + esc(sym) + "</div><canvas class='pd-mini' data-k='line'></canvas></div>" +
      "<div class='card'><div class='muted'>Profit từng lệnh</div><canvas class='pd-mini' data-k='bars'></canvas></div></div>";
    if (ot) h += "<p>Lệnh mở: <b class='" + (ot.side === "LONG" ? "pos" : "neg") + "'>" + esc(ot.side) + "</b> @ " + V.num(ot.entry_price, 4) + " · size " + V.num(ot.size, 4) +
      " · stop " + V.num(ot.trail_stop, 4) + " · PNL mở <span class='" + cls(d.unrealized_pnl || 0) + "'>" + V.money(d.unrealized_pnl || 0) + "</span> · từ " + V.tshort(ot.entry_time) + "</p>";
    h += "<div style='overflow-x:auto'><table class='pd-table'><thead><tr><th>#</th><th>Side</th><th>Vào lúc</th><th>Giá vào</th><th>Ra lúc</th><th>Giá ra</th><th>Profit</th><th>Reason</th>" + (ADMIN && !SLOT ? "<th></th>" : "") + "</tr></thead><tbody>";
    h += (d.trades || []).map(function (t) {
      return "<tr" + (t.hidden ? " style='opacity:.45'" : "") + "><td>" + (t.idx + 1) + "</td><td class='" + (t.side === "LONG" ? "pos" : "neg") + "'>" + esc(t.side) + "</td><td>" + V.tshort(t.entry_time) +
        "</td><td>" + V.num(t.entry_price, 4) + "</td><td>" + V.tshort(t.exit_time) + "</td><td>" + V.num(t.exit_price, 4) + "</td><td class='" + cls(t.profit || 0) + "'>" + V.money(t.profit) +
        "</td><td>" + esc(t.exit_reason || "") + "</td>" + (ADMIN && !SLOT ? "<td><button class='btn sm' data-hide='" + t.idx + "' data-hv='" + (t.hidden ? 0 : 1) + "'>" + (t.hidden ? "Hiện" : "Ẩn") + "</button></td>" : "") + "</tr>";
    }).join("") || "<tr><td colspan='9' class='muted'>Chưa có lệnh.</td></tr>";
    h += "</tbody></table></div>";
    if (SLOT && d.is_primary) {
      h += "<div class='row' style='margin-top:10px'><button class='btn sm' data-pa='csv'>Xuất CSV</button><span class='muted'>Cặp chính: Kích hoạt / Tạm dừng / Dừng / Đóng lệnh ở thanh trên của trang.</span></div>";
    } else if (ADMIN) {
      var st = d.status;
      h += "<div class='row' style='margin-top:10px'>" +
        (st === "running" ? "<button class='btn warn sm' data-pa='pause'>⏸ Tạm dừng cặp</button>" : "<button class='btn ok sm' data-pa='resume'>▶ Chạy cặp</button>") +
        (ot ? "<button class='btn danger sm' data-pa='close'>Đóng lệnh ngay</button>" : "") +
        "<button class='btn sm' data-pa='csv'>Xuất CSV</button>" + (SLOT ? "" : "<button class='btn sm' data-pa='reset'>Xóa lịch sử cặp này</button>") +
        "<button class='btn danger sm' data-pa='pair/remove'>🗑 Gỡ cặp khỏi pp</button><span class='muted' data-pm></span></div>";
    }
    return h;
  }
  function drawCharts(el, d) {
    var tr = (d.trades || []).filter(function (t) { return !t.hidden; }).slice().reverse(), c = 0;
    var cum = tr.map(function (t) { c += Number(t.profit || 0); return c; });
    var l = el.querySelector("canvas[data-k=line]"), b = el.querySelector("canvas[data-k=bars]");
    if (l) miniLine(l, cum); if (b) miniBars(b, tr.map(function (t) { return Number(t.profit || 0); }));
  }
  function csv(sym, d) {
    var rows = [["symbol", "side", "entry_time", "entry_price", "exit_time", "exit_price", "profit", "reason"]];
    (d.trades || []).slice().reverse().forEach(function (t) { if (!t.hidden) rows.push([sym, t.side, t.entry_time, t.entry_price, t.exit_time, t.exit_price, t.profit, t.exit_reason]); });
    var a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([rows.map(function (r) { return r.join(","); }).join("\n")], {type: "text/csv"}));
    a.download = DID + "_" + sym + ".csv"; a.click();
  }
  function bindDetail(el, sym, d, reload) {
    el.onclick = function (e) {
      var t = e.target, h = t.dataset.hide, a = t.dataset.pa; if (h === undefined && !a) return;
      var pm = el.querySelector("[data-pm]"), say = function (x) { if (pm) pm.textContent = x; };
      if (h !== undefined) { api(base + "/hide", {symbol_target: sym, idx: Number(h), hidden: t.dataset.hv === "1"}).then(function (r) { if (r.error) say(r.error); else { reload(); load(); } }); return; }
      if (a === "csv") return csv(sym, d);
      if (a === "reset" && !confirm("Xóa lịch sử cặp " + sym + "? (không thể hoàn tác; vốn ví giữ nguyên)")) return;
      var body = {symbol_target: sym};
      if (a === "pair/remove" && SLOT) {
        if (!confirm("Gỡ cặp " + sym + "? Lịch sử lệnh đã đóng vẫn được giữ.")) return;
      } else if (a === "pair/remove") {
        var del = confirm("Gỡ cặp " + sym + " khỏi pp.\nOK = gỡ và XÓA lịch sử cặp.\nHủy = hỏi tiếp (có thể giữ lịch sử).");
        if (!del && !confirm("Gỡ " + sym + " nhưng GIỮ lịch sử cặp?")) return;
        body.delete_history = del;
      }
      if (a === "close" && !confirm("Đóng lệnh " + sym + " theo giá hiện tại?")) return;
      say("...");
      api(base + "/" + a, body).then(function (r) {
        if (r.error) { say(r.error); return; }
        if (a === "pair/remove") closeWin(sym);
        load();
      });
    };
  }

  // ---------------------------------------------------------- cửa sổ nổi kéo thả
  function refreshWin(sym) {
    var w = wins[sym]; if (!w) return;
    api(base + "/pair/" + encodeURIComponent(sym)).then(function (d) {
      if (d.error) { w.body.innerHTML = "<p class='neg'>" + esc(d.error) + "</p>"; return; }
      var sc = w.body.scrollTop;
      w.title.querySelector("[data-st]").outerHTML = "<span data-st>" + badge(d.effective_status) + "</span>";
      w.body.innerHTML = detailHtml(sym, d); w.body.scrollTop = sc; drawCharts(w.body, d); bindDetail(w.body, sym, d, function () { refreshWin(sym); });
    });
  }
  function closeWin(sym) { var w = wins[sym]; if (w) { w.el.remove(); delete wins[sym]; } }
  function openWin(sym) {
    if (wins[sym]) { wins[sym].el.style.zIndex = ++zTop; return; }
    var n = Object.keys(wins).length, el = document.createElement("div");
    el.className = "pd-float"; el.style.zIndex = ++zTop; el.style.left = Math.max(8, 90 + n * 28) + "px"; el.style.top = (70 + n * 28) + "px";
    el.innerHTML = "<div class='pd-float-head'><b>" + esc(TITLE) + " · <span class='badge'>" + esc(sym) + "</span></b><span data-st></span>" +
      "<span style='margin-left:auto'></span>" + (SLOT ? "" : "<a class='btn sm' target='_blank' rel='noopener' href='/paper/d/" + encodeURIComponent(DID) + "/" + encodeURIComponent(sym) + "'>↗ Cửa sổ mới</a>") +
      "<button class='btn sm' type='button' data-x>✕</button></div><div class='pd-float-body'>Đang tải…</div>";
    $("pdWin").appendChild(el);
    var w = wins[sym] = {el: el, title: el.firstChild, body: el.lastChild};
    el.addEventListener("pointerdown", function () { el.style.zIndex = ++zTop; });
    w.title.querySelector("[data-x]").addEventListener("click", function () { closeWin(sym); });
    var drag = null;   // kéo bằng thanh tiêu đề (chuột + cảm ứng)
    w.title.addEventListener("pointerdown", function (e) {
      if (e.target.closest("button,a")) return;
      var r = el.getBoundingClientRect(); drag = {dx: e.clientX - r.left, dy: e.clientY - r.top}; w.title.setPointerCapture(e.pointerId);
    });
    w.title.addEventListener("pointermove", function (e) {
      if (!drag) return;
      el.style.left = Math.min(Math.max(-el.offsetWidth + 80, e.clientX - drag.dx), window.innerWidth - 80) + "px";
      el.style.top = Math.min(Math.max(0, e.clientY - drag.dy), window.innerHeight - 40) + "px";
    });
    var end = function () { drag = null; };
    w.title.addEventListener("pointerup", end); w.title.addEventListener("pointercancel", end);
    refreshWin(sym);
  }

  // ---------------------------------------------------------- trang riêng 1 cặp (cửa sổ mới)
  if (SOLO && !SLOT) {
    $("pdMain").style.display = "none";
    var el = document.createElement("div"); el.className = "pd-float solo";
    el.innerHTML = "<div class='pd-float-head' style='cursor:default'><b>" + esc(DID.toUpperCase()) + " · <span class='badge'>" + esc(SOLO) + "</span></b><span data-st></span></div><div class='pd-float-body'></div>";
    $("pdWin").appendChild(el); wins[SOLO] = {el: el, title: el.firstChild, body: el.lastChild};
    refreshWin(SOLO);
    api(base).then(function (d) { if (!d.error) { data = d; $("pdStatus").textContent = (ST[d.status] || ST.stopped)[0]; } });
    setInterval(function () { if (!document.hidden) refreshWin(SOLO); }, 5000);
    return;
  }
  load();
  setInterval(function () { if (!document.hidden) load(); }, 5000);
})();
