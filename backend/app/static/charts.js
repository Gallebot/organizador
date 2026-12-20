(function () {
  var raw = document.getElementById("chart-data");
  if (!raw || typeof Chart === "undefined") return;
  var d = JSON.parse(raw.textContent);
  var css = getComputedStyle(document.documentElement);
  var text = css.getPropertyValue("--text").trim(), line = css.getPropertyValue("--line").trim();
  Chart.defaults.color = text;
  Chart.defaults.borderColor = line;
  var money = function (v) { return "$" + Number(v).toLocaleString("es-MX", { minimumFractionDigits: 2, maximumFractionDigits: 2 }); };
  var tip = { callbacks: { label: function (c) { return c.dataset.label + ": " + money(c.parsed.y !== undefined ? c.parsed.y : c.parsed); } } };

  new Chart(document.getElementById("barChart"), {
    type: "bar",
    data: { labels: d.labels, datasets: [
      { label: "Límite", data: d.limit, backgroundColor: line, borderColor: text, borderWidth: 1 },
      { label: "Saldo usado", data: d.used, backgroundColor: d.colors }
    ] },
    options: { maintainAspectRatio: false, plugins: { tooltip: tip }, scales: { y: { ticks: { callback: money } } } }
  });

  new Chart(document.getElementById("pieChart"), {
    type: "doughnut",
    data: { labels: ["Usado", "Disponible"], datasets: [{ label: "Monto", data: [d.total_used, d.total_available], backgroundColor: ["#d9534f", "#3aa76d"] }] },
    options: { maintainAspectRatio: false, plugins: { tooltip: { callbacks: { label: function (c) { return c.label + ": " + money(c.parsed); } } } } }
  });
})();
