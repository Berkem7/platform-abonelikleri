// Ana sayfadaki "Aboneliklerim" kutusu: kayıtlı liste varsa kaç abonelik olduğunu yazar.
(function () {
  var box = document.getElementById("aboneliklerim-kutu");
  if (!box) return;
  var count = 0;
  try {
    var saved = JSON.parse(localStorage.getItem("aboneliklerim"));
    count = Array.isArray(saved) ? saved.length : 0;
  } catch (e) {
    // Kayıt okunamazsa kutu ilk haliyle kalır
  }
  if (!count) return;
  box.querySelector(".my-promo-text").textContent = "Listenizde " + count + " abonelik var. Güncel toplamınıza bakın.";
  box.querySelector(".button").textContent = "Listemi aç";
})();
