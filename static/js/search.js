// Üst menüdeki anlık servis araması.
// JavaScript yoksa form /ara sayfasına gider. Varsa servis listesi ilk odaklanmada bir kez alınır
// ve yazdıkça öneriler gösterilir. Eşleştirme kuralı app/services/search.py ile aynıdır.
(function () {
  var input = document.getElementById("arama");
  var list = document.getElementById("arama-onerileri");
  if (!input || !list) return;

  var MAX_SUGGESTIONS = 8;
  var FOLD = { "ç": "c", "ğ": "g", "ı": "i", "ö": "o", "ş": "s", "ü": "u", "â": "a", "î": "i", "û": "u" };
  var services = null;
  var loading = null;
  var items = [];
  var active = -1;

  // Türkçe küçük harf + aksansız + tek boşluk (Python: app.text.search_fold)
  function fold(text) {
    return text
      .replace(/I/g, "ı")
      .replace(/İ/g, "i")
      .toLowerCase()
      .replace(/[çğıöşüâîû]/g, function (ch) {
        return FOLD[ch];
      })
      .normalize("NFKD")
      .replace(/[̀-ͯ]/g, "")
      .split(/\s+/)
      .filter(Boolean)
      .join(" ");
  }

  window.aramaMetni = fold; // Aboneliklerim sayfasındaki filtre de aynı kuralı kullanır

  function load() {
    if (services || loading) return loading;
    loading = fetch(input.getAttribute("data-api"), { headers: { Accept: "application/json" } })
      .then(function (res) {
        if (!res.ok) throw new Error("HTTP " + res.status);
        return res.json();
      })
      .then(function (data) {
        services = data.servisler.map(function (s) {
          return { s: s, name: fold(s.ad), slug: s.slug.replace(/-/g, " ") };
        });
      })
      .catch(function () {
        services = null; // anlık arama çalışmazsa form /ara sayfasıyla çalışmaya devam eder
      })
      .then(function () {
        loading = null;
      });
    return loading;
  }

  function search(query) {
    var q = fold(query.slice(0, 100));
    if (!q || !services) return [];
    var hits = [];
    services.forEach(function (item) {
      var rank;
      if (item.name.indexOf(q) === 0) rank = 0;
      else if (
        item.name.split(" ").some(function (w) {
          return w.indexOf(q) === 0;
        }) ||
        item.slug.indexOf(q) === 0
      )
        rank = 1;
      else if (item.name.indexOf(q) !== -1 || item.slug.indexOf(q) !== -1) rank = 2;
      else return;
      hits.push({ rank: rank, item: item });
    });
    // Liste sunucudan Türkçe alfabe sırasıyla geliyor; sort kararlı olduğu için sıra korunur
    hits.sort(function (a, b) {
      return a.rank - b.rank;
    });
    return hits.slice(0, MAX_SUGGESTIONS).map(function (h) {
      return h.item.s;
    });
  }

  function close() {
    list.hidden = true;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
    active = -1;
  }

  function setActive(index) {
    var options = list.querySelectorAll("[role=option]");
    if (!options.length) return;
    active = (index + options.length) % options.length;
    options.forEach(function (el, i) {
      el.setAttribute("aria-selected", i === active ? "true" : "false");
    });
    input.setAttribute("aria-activedescendant", options[active].id);
    options[active].scrollIntoView({ block: "nearest" });
  }

  function go(service) {
    window.location.href = "/platform-abonelikleri/" + encodeURIComponent(service.slug) + "/";
  }

  function render() {
    items = search(input.value);
    while (list.firstChild) list.removeChild(list.firstChild);
    active = -1;
    input.removeAttribute("aria-activedescendant");

    if (!input.value.trim()) {
      close();
      return;
    }

    if (!items.length) {
      var empty = document.createElement("li");
      empty.className = "search-empty";
      empty.textContent = services ? "Eşleşen servis yok" : "Aramak için Enter'a basın";
      list.appendChild(empty);
    }

    items.forEach(function (service, i) {
      var li = document.createElement("li");
      li.id = "arama-oneri-" + i;
      li.setAttribute("role", "option");
      li.setAttribute("aria-selected", "false");
      li.className = "search-option";

      var badge = document.createElement(service.logo ? "img" : "span");
      if (service.logo) {
        badge.className = "avatar avatar-sm avatar-logo";
        badge.alt = "";
        badge.src = service.logo;
      } else {
        badge.className = "avatar avatar-sm cat-" + service.kategori_id;
        badge.setAttribute("aria-hidden", "true");
        badge.textContent = service.harfler;
      }

      var text = document.createElement("span");
      var name = document.createElement("span");
      name.className = "search-option-name";
      name.textContent = service.ad;
      var cat = document.createElement("span");
      cat.className = "search-option-cat";
      cat.textContent = service.kategori;
      text.appendChild(name);
      text.appendChild(cat);

      li.appendChild(badge);
      li.appendChild(text);
      // mousedown: input'un blur olayından önce çalışır
      li.addEventListener("mousedown", function (e) {
        e.preventDefault();
        go(service);
      });
      list.appendChild(li);
    });

    list.hidden = false;
    input.setAttribute("aria-expanded", "true");
  }

  input.addEventListener("focus", load);
  input.addEventListener("input", function () {
    var pending = load();
    if (pending) pending.then(render);
    else render();
  });

  input.addEventListener("keydown", function (e) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (list.hidden) render();
      setActive(active + 1);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive(active - 1);
    } else if (e.key === "Enter" && active >= 0 && items[active]) {
      e.preventDefault();
      go(items[active]);
    } else if (e.key === "Escape") {
      close();
    }
  });

  input.addEventListener("blur", close);
})();
