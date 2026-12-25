// Karşılaştır: servis seçilince kutudaki logo hemen değişir. JavaScript kapalıyken form aynen çalışır.
(function () {
  document.querySelectorAll(".vs-slot").forEach(function (slot) {
    var select = slot.querySelector("select");
    var img = slot.querySelector("img");
    var plus = slot.querySelector(".vs-plus");
    function update() {
      var logo = select.selectedOptions[0] ? select.selectedOptions[0].dataset.logo : "";
      if (logo) img.src = logo;
      img.hidden = !logo;
      plus.hidden = !!logo;
      slot.classList.toggle("is-filled", !!select.value);
    }
    select.addEventListener("change", update);
    window.addEventListener("pageshow", update); // geri tuşu: tarayıcı seçimi kendisi geri getirir
  });
})();
