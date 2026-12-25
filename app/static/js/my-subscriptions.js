// /aboneliklerim: seçilen paketleri listeler ve toplar. Seçim (paket kimlikleri) sadece localStorage'da durur;
// fiyatlar her açılışta sayfadan okunur, zam gelince toplam da değişir. Hesap kuruş/sent olarak tam sayıyla yapılır.
(function () {
  var root = document.getElementById("aboneliklerim");
  if (!root) return;

  var KEY = "aboneliklerim";
  var rate = Number(root.getAttribute("data-kur")) || 0; // 1 dolar = rate / 10000 TL
  var boxes = Array.prototype.slice.call(root.querySelectorAll(".my-plan input"));
  var services = Array.prototype.slice.call(root.querySelectorAll(".my-service"));
  var byId = {};
  boxes.forEach(function (box) {
    byId[box.value] = box;
  });

  function el(id) {
    return document.getElementById(id);
  }

  function read() {
    try {
      var saved = JSON.parse(localStorage.getItem(KEY));
      return Array.isArray(saved) ? saved.map(String) : [];
    } catch (e) {
      return [];
    }
  }

  function save() {
    try {
      if (selected.length) localStorage.setItem(KEY, JSON.stringify(selected));
      else localStorage.removeItem(KEY);
    } catch (e) {
      // Saklanamazsa liste sadece bu sayfada geçerli olur
    }
  }

  function money(minor, currency) {
    var whole = String(Math.floor(minor / 100)).replace(/\B(?=(\d{3})+(?!\d))/g, ".");
    var text = whole + "," + String(minor % 100).padStart(2, "0");
    return currency === "USD" ? "$" + text : text + " ₺";
  }

  function info(box) {
    var d = box.dataset;
    var usd = d.para === "USD";
    var amount = Number(d.tutar);
    return {
      name: d.paket,
      amount: amount,
      currency: d.para,
      yearly: d.donem === "yearly",
      channel: d.kanal,
      taxFree: "vergisiz" in d,
      foreign: usd,
      // Toplama giren TL kuruşu; kur yoksa null
      lira: usd ? (rate ? Math.round((amount * rate) / 10000) : null) : amount,
    };
  }

  function suffix(item) {
    return item.yearly ? "/yıl" : "/ay";
  }

  function chosenIn(service) {
    return Array.prototype.slice.call(service.querySelectorAll("input:checked"));
  }

  var selected = [];

  // Kayıtlı listeyi alır; sitede artık olmayan paketleri çıkarır ve kaç tane olduğunu döndürür
  function load() {
    var saved = read();
    selected = saved.filter(function (id, i) {
      return byId[id] && saved.indexOf(id) === i;
    });
    return saved.length - selected.length;
  }

  function buildRow(id) {
    var box = byId[id];
    var item = info(box);
    var service = box.closest(".my-service");
    var name = service.querySelector(".my-service-name").textContent;
    var row = el("listem-satir").content.firstElementChild.cloneNode(true);
    row.insertBefore(service.querySelector(".avatar").cloneNode(true), row.firstChild);
    row.querySelector(".my-item-name").textContent = name;
    var sub = row.querySelector(".my-item-sub");
    sub.textContent = item.name + (item.channel ? " · " + item.channel : "") + (item.taxFree ? " · vergi hariç" : "") + " ";
    sub.appendChild(box.closest(".my-plan").querySelector(".period").cloneNode(true)); // Aylık / Yıllık etiketi
    row.querySelector(".my-item-amount").textContent = money(item.amount, item.currency) + suffix(item);
    var alt = "";
    if (item.foreign && item.lira !== null) alt = "≈ " + money(item.lira, "TRY") + suffix(item);
    else if (item.yearly) alt = "ayda " + money(Math.round(item.amount / 12), item.currency);
    row.querySelector(".my-item-alt").textContent = alt;
    var remove = row.querySelector(".my-remove");
    remove.setAttribute("aria-label", name + " " + item.name + " paketini listeden çıkar");
    remove.setAttribute("title", "Listeden çıkar");
    remove.addEventListener("click", function () {
      var index = selected.indexOf(id);
      selected.splice(index, 1);
      save();
      render();
      // Klavye kullanan yerini kaybetmesin
      var left = el("listem-satirlar").querySelectorAll(".my-remove");
      (left[Math.min(index, left.length - 1)] || el("abonelik-filtre")).focus({ preventScroll: true });
    });
    return row;
  }

  function renderTotals() {
    var liraYear = 0;
    var dollarYear = 0;
    var seen = { yearly: false, foreign: false, taxFree: false };
    selected.forEach(function (id) {
      var item = info(byId[id]);
      var times = item.yearly ? 1 : 12;
      if (item.lira === null) dollarYear += item.amount * times;
      else liraYear += item.lira * times;
      seen.yearly = seen.yearly || item.yearly;
      seen.foreign = seen.foreign || item.foreign;
      seen.taxFree = seen.taxFree || item.taxFree;
    });
    function total(divide) {
      var parts = [];
      if (liraYear || !dollarYear) parts.push(money(Math.round(liraYear / divide), "TRY"));
      if (dollarYear) parts.push(money(Math.round(dollarYear / divide), "USD"));
      return parts.join(" + ");
    }
    el("toplam-aylik").textContent = total(12);
    el("toplam-yillik").textContent = total(1);
    el("cubuk-sayi").textContent = selected.length + " abonelik · Listemi gör";
    el("cubuk-toplam").textContent = total(12) + "/ay";
    el("not-yillik").hidden = !seen.yearly;
    el("not-dolar").hidden = !seen.foreign;
    el("not-vergi").hidden = !seen.taxFree;
  }

  function render() {
    boxes.forEach(function (box) {
      box.checked = selected.indexOf(box.value) !== -1;
    });
    services.forEach(function (service) {
      var chosen = chosenIn(service);
      var note = service.querySelector(".my-service-note");
      service.classList.toggle("is-chosen", chosen.length > 0);
      note.textContent = chosen.length
        ? "✓ " + chosen.map(function (box) { return box.dataset.paket; }).join(" + ")
        : note.getAttribute("data-bos");
    });

    var list = el("listem-satirlar");
    while (list.firstChild) list.removeChild(list.firstChild);
    selected.forEach(function (id) {
      list.appendChild(buildRow(id));
    });

    var empty = selected.length === 0;
    el("listem-bos").hidden = !empty;
    el("listem-toplam").hidden = empty;
    el("listem-temizle").hidden = empty;
    el("listem-cubuk").hidden = empty;
    renderTotals();
  }

  boxes.forEach(function (box) {
    box.addEventListener("change", function () {
      var service = box.closest(".my-service");
      if (box.checked) {
        // Bir servisten tek paket seçilir (yenisi eskisinin yerine geçer); eklenti ayrıca eklenebilir
        if (!("eklenti" in box.dataset)) {
          chosenIn(service).forEach(function (other) {
            if (other !== box && !("eklenti" in other.dataset)) selected.splice(selected.indexOf(other.value), 1);
          });
        }
        selected.push(box.value);
        if (!service.querySelector("[data-eklenti]")) {
          service.open = false;
          service.querySelector("summary").focus({ preventScroll: true });
        }
      } else {
        selected.splice(selected.indexOf(box.value), 1);
      }
      el("listem-uyari").hidden = true;
      save();
      render();
    });
  });

  // Aynı anda tek servis açık kalsın
  services.forEach(function (service) {
    service.addEventListener("toggle", function () {
      if (!service.open) return;
      services.forEach(function (other) {
        if (other !== service) other.open = false;
      });
    });
  });

  el("listem-temizle").addEventListener("click", function () {
    if (!window.confirm("Listenizdeki bütün abonelikler silinsin mi?")) return;
    selected = [];
    save();
    render();
    el("abonelik-filtre").focus({ preventScroll: true });
  });

  el("abonelik-filtre").addEventListener("input", function () {
    var query = window.aramaMetni ? window.aramaMetni(this.value) : this.value.trim().toLowerCase();
    var any = false;
    root.querySelectorAll(".my-group").forEach(function (group) {
      var visible = false;
      group.querySelectorAll(".my-service").forEach(function (service) {
        var match = service.getAttribute("data-ara").indexOf(query) !== -1;
        service.hidden = !match;
        visible = visible || match;
      });
      group.hidden = !visible;
      any = any || visible;
    });
    el("filtre-bos").hidden = any;
    el("eksik-satir").hidden = !any; // sonuç yokken alttaki kutu zaten hemen görünür
    // Aranan ad bulunamadıysa bildirim formuna hazır yazılır
    var typed = this.value.trim();
    root.querySelectorAll("[data-eksik]").forEach(function (link) {
      link.search = !any && typed ? "?ad=" + encodeURIComponent(typed) : "";
    });
  });

  // Liste başka sekmede değişirse burada da değişsin
  window.addEventListener("storage", function (e) {
    if (e.key !== KEY && e.key !== null) return;
    load();
    render();
  });

  // Telefonda liste ekrandayken alttaki toplam çubuğu gizlenir (aynı toplam iki kez görünmesin)
  if ("IntersectionObserver" in window) {
    new IntersectionObserver(function (entries) {
      el("listem-cubuk").classList.toggle("is-away", entries[entries.length - 1].isIntersecting);
    }).observe(el("listem-toplam"));
  }

  var dropped = load();
  if (dropped) {
    save();
    el("listem-uyari").textContent = "Listenizdeki " + dropped + " paket artık sitede yok, listeden çıkarıldı.";
    el("listem-uyari").hidden = false;
  }
  render();
})();
