// Üst şeritteki geri, ileri ve yenile butonları. Gidilecek sayfa yoksa (tarayıcı söylüyorsa) buton soluk durur.
(function () {
  var back = document.getElementById("sayfa-geri");
  var forward = document.getElementById("sayfa-ileri");
  var reload = document.getElementById("sayfa-yenile");
  if (!back || !forward || !reload) return;

  back.addEventListener("click", function () { window.history.back(); });
  forward.addEventListener("click", function () { window.history.forward(); });
  reload.addEventListener("click", function () {
    reload.classList.add("is-busy");
    window.location.reload();
  });

  function update() {
    reload.classList.remove("is-busy");
    if (!window.navigation) return; // eski tarayıcı: butonlar hep açık
    // canGoBack sadece bu sitenin sayfalarını sayar; başka siteden gelen de geri dönebilsin
    back.disabled = !window.navigation.canGoBack && window.history.length < 2;
    forward.disabled = !window.navigation.canGoForward;
  }
  update();
  window.addEventListener("pageshow", update); // geri gelince sayfa hafızadan açılabilir
})();
