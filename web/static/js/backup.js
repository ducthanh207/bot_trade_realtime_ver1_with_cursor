/* [2026-12-30] Tab Sao lưu */
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var esc = function (s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]; }); };
  var CSRF = $("bkPage").dataset.csrf;
  var REASON = {"khoi-dong": "Bot khởi động / update", "co-thay-doi": "Có lệnh / chiến lược mới", "thu-cong": "Bấm sao lưu"};
  function size(n) { return n > 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB"; }
  function when(t) { return t.slice(0, 19).replace("T", " "); }
  function api(url, post) {
    var o = post ? {method: "POST", headers: {"X-CSRF-Token": CSRF, "Content-Type": "application/json"}, body: "{}"} : {};
    return fetch(url, o).then(function (r) { return r.json().then(function (j) { if (!r.ok && !j.error) j.error = "Lỗi " + r.status; return j; }); });
  }
  function load() {
    api("/api/backups/list").then(function (r) {
      if (r.error) { $("bkMsg").textContent = r.error; return; }
      $("bkGap").textContent = r.min_gap_min;
      $("bkSum").textContent = r.items.length + " bản · " + size(r.total_size);
      $("bkRows").innerHTML = r.items.map(function (i) {
        var rs = i.reason.replace(/-\d+$/, "");
        return "<tr><td>" + esc(when(i.time)) + "</td><td>" + esc(REASON[rs] || i.reason) + "</td><td>" + size(i.size) + "</td><td>" +
          "<a class='btn sm' href='/api/backups/" + encodeURIComponent(i.name) + "/download'>⬇ Tải ZIP</a> " +
          "<button class='btn danger sm' data-del='" + esc(i.name) + "'>Xóa</button></td></tr>";
      }).join("") || "<tr><td colspan='4' class='muted'>Chưa có bản sao lưu nào.</td></tr>";
    });
  }
  $("bkNow").addEventListener("click", function () {
    $("bkMsg").textContent = "Đang sao lưu...";
    api("/api/backups/create", true).then(function (r) { $("bkMsg").textContent = r.error ? r.error : "✓ Đã sao lưu " + r.name; load(); });
  });
  $("bkRows").addEventListener("click", function (e) {
    var n = e.target.dataset.del;
    if (n && confirm("Xóa bản sao lưu này?")) api("/api/backups/" + encodeURIComponent(n) + "/delete", true).then(load);
  });
  load(); setInterval(function () { if (!document.hidden) load(); }, 30000);
})();
