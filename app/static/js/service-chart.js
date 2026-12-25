// Servis sayfası: paket bazlı fiyat geçmişi grafiği (Chart.js, yerel dosya).
// Veri sayfadaki <script type="application/json" id="chart-data"> bloğundan okunur.
(function () {
  var dataEl = document.getElementById("chart-data");
  var canvas = document.getElementById("price-chart");
  if (!dataEl || !canvas || typeof Chart === "undefined") return;

  var data = JSON.parse(dataEl.textContent);
  var buttons = Array.prototype.slice.call(document.querySelectorAll(".chip[data-plan]"));
  var MONTHS = ["Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"];
  var chart = null;
  var selected = data.selected;

  function cssVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  // "2026-09-29" → UTC gece yarısı (ms). Saat dilimi kayması olmasın diye UTC kullanılır.
  function toTime(iso) {
    var p = iso.split("-");
    return Date.UTC(+p[0], +p[1] - 1, +p[2]);
  }

  function formatMonth(ms) {
    var d = new Date(ms);
    return MONTHS[d.getUTCMonth()] + " " + d.getUTCFullYear();
  }

  function seriesById(id) {
    for (var i = 0; i < data.series.length; i++) {
      if (data.series[i].id === id) return data.series[i];
    }
    return data.series[0];
  }

  function render() {
    var series = seriesById(selected);
    var points = series.points.map(function (p) {
      return { x: toTime(p.d), y: Number(p.v), label: p.t, when: p.w };
    });
    var accent = cssVar("--accent");
    var text2 = cssVar("--text-2");
    var border = cssVar("--border");

    if (chart) chart.destroy();
    chart = new Chart(canvas, {
      type: "line",
      data: {
        datasets: [
          {
            label: series.label,
            data: points,
            stepped: "before",
            borderColor: accent,
            backgroundColor: accent + "26", // çizginin altı hafif dolgulu (%15)
            fill: "start",
            pointBackgroundColor: accent,
            borderWidth: 2.5,
            pointRadius: 4,
            pointHoverRadius: 6,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        parsing: false,
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              title: function (items) {
                return items[0].raw.when;
              },
              label: function (item) {
                return item.raw.label;
              },
            },
          },
        },
        scales: {
          x: {
            type: "linear",
            ticks: {
              color: text2,
              maxTicksLimit: 6,
              callback: function (value) {
                return formatMonth(value);
              },
            },
            grid: { color: border },
          },
          y: {
            beginAtZero: false,
            ticks: { color: text2 },
            grid: { color: border },
          },
        },
      },
    });
  }

  buttons.forEach(function (button) {
    button.addEventListener("click", function () {
      selected = Number(button.getAttribute("data-plan"));
      buttons.forEach(function (b) {
        b.setAttribute("aria-pressed", b === button ? "true" : "false");
      });
      render();
    });
  });

  // Tema değişince grafik renklerini yenile
  new MutationObserver(render).observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["data-theme"],
  });

  render();
})();
