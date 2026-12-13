"use strict";
// category tabs + sort dropdown; cards are rendered at build time
(function () {
  var grid = document.getElementById("cards");
  var sel = document.getElementById("sort");
  var nav = document.getElementById("cats");
  var empty = document.getElementById("empty");
  if (!grid || !sel || !nav) return;
  var cards = Array.prototype.slice.call(grid.children);

  function num(c, k) { return parseFloat(c.dataset[k]) || 0; }
  var sorters = {
    v24: function (a, b) { return num(b, "v24") - num(a, "v24"); },
    vol: function (a, b) { return num(b, "vol") - num(a, "vol"); },
    liq: function (a, b) { return num(b, "liq") - num(a, "liq"); },
    comp: function (a, b) { return num(b, "comp") - num(a, "comp"); },
    new: function (a, b) { return b.dataset.new < a.dataset.new ? -1 : b.dataset.new > a.dataset.new ? 1 : 0; },
    end: function (a, b) {
      var x = a.dataset.end || "9999", y = b.dataset.end || "9999";
      return x < y ? -1 : x > y ? 1 : 0;
    }
  };

  function apply() {
    var on = nav.querySelector(".on");
    var cat = on ? on.dataset.cat : "";
    var shown = 0;
    cards.sort(sorters[sel.value] || sorters.v24);
    cards.forEach(function (c) {
      var ok = !cat || (" " + c.dataset.cats + " ").indexOf(" " + cat + " ") !== -1;
      c.hidden = !ok;
      if (ok) shown++;
      grid.appendChild(c);
    });
    if (empty) empty.hidden = shown > 0;
  }

  nav.addEventListener("click", function (e) {
    var b = e.target.closest("button");
    if (!b) return;
    Array.prototype.forEach.call(nav.children, function (x) { x.classList.remove("on"); });
    b.classList.add("on");
    apply();
  });
  sel.addEventListener("change", apply);
  apply();
})();
