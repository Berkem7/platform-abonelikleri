// Tema butonu: açık/koyu arasında geçiş yapar, seçimi localStorage'da saklar.
(function () {
  var root = document.documentElement;
  var button = document.getElementById("theme-toggle");
  if (!button) return;
  var theme = root.getAttribute("data-theme") === "dark" ? "dark" : "light";

  function render() {
    root.setAttribute("data-theme", theme);
    var meta = document.querySelector('meta[name="color-scheme"]');
    if (meta) meta.setAttribute("content", theme === "dark" ? "dark" : "only light"); // bkz. theme-init.js
    // Buton sadece simge; geçilecek tema ekran okuyucu ve fare ipucu için yazılır
    var text = theme === "dark" ? "Açık temaya geç" : "Koyu temaya geç";
    button.setAttribute("aria-label", text);
    button.setAttribute("title", text);
  }

  button.addEventListener("click", function () {
    theme = theme === "dark" ? "light" : "dark";
    try {
      localStorage.setItem("tema", theme);
    } catch (e) {
      // Saklanamazsa tema sadece bu sayfada geçerli olur
    }
    var calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (!document.startViewTransition || calm) {
      render();
      return;
    }
    // Yeni tema butondan başlayıp daire gibi açılır
    var box = button.getBoundingClientRect();
    var x = box.left + box.width / 2;
    var y = box.top + box.height / 2;
    var radius = Math.hypot(Math.max(x, window.innerWidth - x), Math.max(y, window.innerHeight - y));
    document.startViewTransition(render).ready.then(function () {
      root.animate(
        { clipPath: ["circle(0 at " + x + "px " + y + "px)", "circle(" + radius + "px at " + x + "px " + y + "px)"] },
        { duration: 450, easing: "ease-out", pseudoElement: "::view-transition-new(root)" }
      );
    }, function () {
      // Geçiş atlandıysa (ör. sekme arka planda) tema yine değişmiştir
    });
  });

  render();
})();
