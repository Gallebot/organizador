// Confirmaciones y anchos de barra (sin scripts ni estilos en línea por la CSP).
document.addEventListener("click", function (e) {
  var b = e.target.closest("[data-confirm]");
  if (b && !window.confirm(b.getAttribute("data-confirm"))) e.preventDefault();
});
document.querySelectorAll(".bar i[data-w]").forEach(function (el) { el.style.width = el.dataset.w + "%"; });
document.querySelectorAll(".bar b[data-l]").forEach(function (el) { el.style.left = el.dataset.l + "%"; });
// Cierra el menú «Más» de la barra inferior al tocar fuera de él.
document.addEventListener("click", function (e) {
  var m = document.querySelector("details.more[open]");
  if (m && !m.contains(e.target)) m.open = false;
});
