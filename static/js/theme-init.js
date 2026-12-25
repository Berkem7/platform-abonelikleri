// Sayfa çizilmeden önce temayı ayarlar (yanıp sönmeyi önler). <head> içinde, CSS'ten önce yüklenir.
(function () {
  var theme = null;
  try {
    theme = localStorage.getItem("tema");
  } catch (e) {
    // Gizli sekme vb.: localStorage kullanılamıyor
  }
  if (theme !== "light" && theme !== "dark") {
    theme = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  document.documentElement.setAttribute("data-theme", theme);
  // Safari 27.3+ açık renkli sayfaları kendisi karartabiliyor; "only light" bunu kapatır
  var meta = document.querySelector('meta[name="color-scheme"]');
  if (meta) meta.setAttribute("content", theme === "dark" ? "dark" : "only light");
})();
