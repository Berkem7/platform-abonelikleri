// Gezilebilir kopya: sunucunun yaptığı üç işi tarayıcıda yapar (zam süzme, arama sayfası, karşılaştırma).
(function () {
  var searchInput = document.getElementById("arama");
  if (!searchInput) return;
  var ROOT = searchInput.getAttribute("data-api").replace(/api\/servisler\.json$/, "");
  var params = new URLSearchParams(window.location.search);

  function make(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  }

  // ---------- Son zamlar: seçilen kategori ayrı sayfadır ----------
  var filter = document.querySelector('form[action="' + ROOT + 'zamlar/"]');
  if (filter) {
    filter.addEventListener("submit", function (e) {
      e.preventDefault();
      var target = ROOT + "zamlar/";
      ["donem", "kategori"].forEach(function (name) {
        var field = filter.elements[name];
        if (field && field.value) target += name + "-" + encodeURIComponent(field.value) + "/";
      });
      window.location.href = target;
    });
  }

  // ---------- Arama sayfası ----------
  if (window.location.pathname === ROOT + "ara/" && (params.get("q") || "").trim()) {
    var query = params.get("q").trim().slice(0, 100);
    searchInput.value = query;
    fetch(searchInput.getAttribute("data-api"))
      .then(function (res) { return res.json(); })
      .then(function (data) { showHits(query, data.servisler); });
  }

  function showHits(query, services) {
    var fold = window.aramaMetni;
    var q = fold(query);
    var hits = services.filter(function (s) {
      return fold(s.ad).indexOf(q) !== -1 || s.slug.replace(/-/g, " ").indexOf(q) !== -1;
    });
    var lead = document.querySelector("main .lead");
    lead.textContent = hits.length ? '"' + query + '" için ' + hits.length + " sonuç" : '"' + query + '" ile eşleşen servis bulunamadı.';
    var list = make("ul", "search-hits");
    hits.forEach(function (s) {
      var link = make("a", "card search-hit");
      link.href = ROOT + encodeURIComponent(s.slug) + "/";
      var badge = make(s.logo ? "img" : "span", s.logo ? "avatar avatar-logo" : "avatar cat-" + s.kategori_id, s.logo ? "" : s.harfler);
      if (s.logo) {
        badge.alt = "";
        badge.src = s.logo;
      }
      var text = make("span");
      text.appendChild(make("span", "card-title", s.ad));
      text.appendChild(make("span", "card-sub", s.kategori));
      link.appendChild(badge);
      link.appendChild(text);
      list.appendChild(make("li")).appendChild(link);
    });
    lead.after(list);
  }

  // ---------- Karşılaştır (kurallar: app/services/compare.py) ----------
  var form = document.querySelector(".vs-form");
  if (!form) return;
  var selects = Array.prototype.slice.call(form.querySelectorAll("select"));
  var known = Array.prototype.map.call(selects[0].options, function (o) { return o.value; });
  var slugs = params.getAll("s").join(",").split(",").filter(function (slug, i, all) {
    return slug && known.indexOf(slug) !== -1 && all.indexOf(slug) === i;
  }).slice(0, 3);
  slugs.forEach(function (slug, i) {
    selects[i].value = slug;
    selects[i].dispatchEvent(new Event("change"));
  });
  var empty = document.querySelector("main > .empty-note");
  if (slugs.length === 1) empty.textContent = "Karşılaştırmak için en az 2 servis seçin.";
  if (slugs.length < 2) return;

  fetch(ROOT + "karsilastir/parcalar.html")
    .then(function (res) { return res.text(); })
    .then(function (html) { compare(new DOMParser().parseFromString(html, "text/html")); });

  function compare(parts) {
    var sources = slugs.map(function (slug) { return parts.querySelector('[data-servis="' + slug + '"]'); });
    var wins = slugs.map(function () { return 0; });
    var grid = make("div", "duel-grid");

    sources[0].querySelectorAll("section").forEach(function (first, r) {
      var section = make("section", first.className);
      section.appendChild(make("h2", "", first.querySelector("h2").textContent));
      var list = section.appendChild(make("ul"));
      var rows = sources.map(function (source) {
        return list.appendChild(document.importNode(source.querySelectorAll("section")[r].querySelector(".duel-row"), true));
      });
      rows.forEach(function (row, i) {
        if (!row.dataset.deger) return;
        var group = rows.filter(function (other) {
          return other.dataset.deger && other.dataset.grup === row.dataset.grup;
        }).map(function (other) { return Number(other.dataset.deger); });
        if (group.length < 2) return;
        var value = Number(row.dataset.deger);
        var top = Math.max.apply(null, group);
        if (top > 0) row.querySelector(".duel-value").after(bar(Math.max(3, Math.round((value / top) * 100))));
        if (value === Math.min.apply(null, group)) {
          wins[i] += 1;
          row.classList.add("is-best");
          var note = row.querySelector(".duel-note") || row.appendChild(make("span", "duel-note"));
          note.appendChild(document.createTextNode(" "));
          note.appendChild(make("span", "best-label", "En uygun"));
        }
      });
      grid.appendChild(section);
    });

    var most = Math.max.apply(null, wins);
    var cards = make("ul", "vs-cards vs-cols-" + slugs.length);
    var names = sources.map(function (source, i) {
      var card = cards.appendChild(document.importNode(source.querySelector(".vs-card"), true));
      if (wins[i]) card.appendChild(make("p", "vs-wins", wins[i] + " başlıkta en uygun"));
      if (wins[i] && wins[i] === most) card.classList.add("is-leader");
      return card.querySelector(".vs-name").textContent;
    });

    document.title = document.title.replace(/^[^—]*—/, names.join(", ") + " karşılaştırma —");
    empty.replaceWith(cards, grid, make("p", "cell-note compare-footnote",
      'Sadece doğrulanmış fiyatlar kullanılır. TL ile dolar, aylık ile yıllık fiyat birbiriyle karşılaştırılmaz. "—": doğrulanmış veri yok.'));
    // Şu an açık olan karşılaştırma, hazır seçeneklerde bir daha çıkmaz
    document.querySelectorAll(".vs-ideas a").forEach(function (link) {
      if (new URL(link.href).searchParams.get("s") === slugs.join(",")) link.closest("li").remove();
    });
  }

  function bar(width) {
    var NS = "http://www.w3.org/2000/svg";
    var svg = document.createElementNS(NS, "svg");
    svg.setAttribute("class", "duel-bar");
    svg.setAttribute("aria-hidden", "true");
    [["duel-track", "100%"], ["duel-fill", width + "%"]].forEach(function (item) {
      var rect = document.createElementNS(NS, "rect");
      rect.setAttribute("class", item[0]);
      rect.setAttribute("width", item[1]);
      rect.setAttribute("height", "8");
      rect.setAttribute("rx", "4");
      svg.appendChild(rect);
    });
    return svg;
  }
})();
