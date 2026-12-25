// Kartların üstünde fareyi izleyen yumuşak ışık. Dokunmatik ekranda ve hareket azaltma açıkken çalışmaz.
(function () {
  if (!window.matchMedia("(hover: hover) and (prefers-reduced-motion: no-preference)").matches) return;
  document.addEventListener("pointermove", function (e) {
    var card = e.target.closest && e.target.closest(".glow");
    if (!card) return;
    var box = card.getBoundingClientRect();
    card.style.setProperty("--mx", e.clientX - box.left + "px");
    card.style.setProperty("--my", e.clientY - box.top + "px");
  }, { passive: true });
})();

// Karşılama alanı ekranda değilken ışıkları durur: kaydırma akıcı kalsın
(function () {
  var hero = document.querySelector(".hero");
  if (!hero || !("IntersectionObserver" in window)) return;
  new IntersectionObserver(function (entries) {
    hero.classList.toggle("is-offscreen", !entries[entries.length - 1].isIntersecting);
  }).observe(hero);
})();
