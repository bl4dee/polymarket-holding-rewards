"use strict";
// Progressive enhancement only: the table is fully rendered at build time.
// This adds client-side sorting on header click. No fetches, no storage.
(function () {
  var table = document.getElementById("mkts");
  if (!table || !table.tHead) return;
  var tbody = table.tBodies[0];
  var headers = table.tHead.rows[0].cells;

  function cellValue(row, i) {
    var text = row.cells[i].textContent.trim();
    var num = parseFloat(text.replace(/,/g, ""));
    return isNaN(num) ? text.toLowerCase() : num;
  }

  Array.prototype.forEach.call(headers, function (th, i) {
    th.addEventListener("click", function () {
      var dir = th.dataset.dir === "asc" ? -1 : 1;
      Array.prototype.forEach.call(headers, function (h) {
        delete h.dataset.dir;
      });
      th.dataset.dir = dir === 1 ? "asc" : "desc";
      var rows = Array.prototype.slice.call(tbody.rows);
      rows.sort(function (a, b) {
        var x = cellValue(a, i);
        var y = cellValue(b, i);
        if (typeof x === "number" && typeof y === "number") return (x - y) * dir;
        x = String(x); y = String(y);
        return x < y ? -dir : x > y ? dir : 0;
      });
      rows.forEach(function (r) { tbody.appendChild(r); });
    });
  });
})();
