/* Exploración geográfica de ofertas: los valores de la API se escriben como texto. */
(() => {
  "use strict";
  const panel = document.querySelector("#tab-geography");
  if (!panel) return;
  const $ = (query) => panel.querySelector(query);
  const form = $("#geo-filters");
  const groups = $("#geo-groups");
  const results = $("#geo-results");
  const previous = $("#geo-prev");
  const next = $("#geo-next");
  let place = "";
  let page = 1;
  let request;

  function el(tag, value) {
    const item = document.createElement(tag);
    if (value !== undefined) item.textContent = value;
    return item;
  }

  function render(data) {
    $("#geo-status").textContent = data.total
      ? data.total.toLocaleString("es-CL") + " ofertas · selecciona una ubicación para ver los avisos."
      : "No hay ofertas en el periodo y modalidad seleccionados.";
    const max = Math.max(1, ...data.groups.map((group) => group.count));
    const current = document.activeElement?.dataset.geoPlace;
    const nodes = data.groups.map((group) => {
      const row = el("li");
      const button = el("button", group.label + " (" + group.count.toLocaleString("es-CL") + ")");
      button.type = "button";
      button.className = "btn btn-ghost btn-sm geo-group";
      button.dataset.geoPlace = group.key;
      button.setAttribute("aria-pressed", String(place === group.key));
      const bar = el("meter");
      bar.min = 0;
      bar.max = max;
      bar.value = group.count;
      bar.setAttribute("aria-hidden", "true");
      row.append(button, bar);
      return row;
    });
    groups.replaceChildren(...nodes);
    if (current) nodes.find((row) => row.firstChild.dataset.geoPlace === current)?.firstChild.focus();

    $("#geo-detail-title").textContent = data.selected ?? "Avisos por ubicación";
    results.replaceChildren(...data.items.map((offer) => {
      const item = el("li");
      const line = el("p", offer.title);
      if (offer.url && /^https?:\/\//i.test(offer.url)) {
        const anchor = el("a", offer.title);
        anchor.href = offer.url;
        anchor.target = "_blank";
        anchor.rel = "noopener noreferrer";
        line.replaceChildren(anchor);
      }
      const info = el("p", [offer.company, offer.location, offer.modality, offer.source].filter(Boolean).join(" · "));
      info.className = "hint";
      item.append(line, info);
      return item;
    }));
    const first = data.items.length ? (data.page - 1) * data.per_page + 1 : 0;
    const last = first ? first + data.items.length - 1 : 0;
    $("#geo-page").textContent = data.selected
      ? (data.count ? first + "–" + last + " de " + data.count : "Sin ofertas para esta ubicación.")
      : "Selecciona una ubicación para abrir los avisos originales.";
    previous.disabled = data.page <= 1;
    next.disabled = !data.selected || last >= data.count;
  }

  async function load() {
    if (request) request.abort();
    request = new AbortController();
    const signal = request.signal;
    $("#geo-status").textContent = "Actualizando ubicaciones…";
    const params = new URLSearchParams(new FormData(form));
    params.set("place", place);
    params.set("page", page);
    try {
      const reply = await fetch("/admin/api/geography?" + params, {
        signal, credentials: "same-origin", cache: "no-store",
      });
      if (reply.status === 401) { window.location.assign("/admin/login"); return; }
      if (!reply.ok) throw new Error(String(reply.status));
      const data = await reply.json();
      if (!signal.aborted) render(data);
    } catch (error) {
      if (!signal.aborted) $("#geo-status").textContent = "No se pudieron actualizar las ubicaciones. Intenta otra vez.";
    }
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    place = "";
    page = 1;
    load();
  });
  groups.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-geo-place]");
    if (!button) return;
    place = button.dataset.geoPlace;
    page = 1;
    load();
  });
  previous.addEventListener("click", () => { if (page > 1) { page -= 1; load(); } });
  next.addEventListener("click", () => { page += 1; load(); });
  new MutationObserver(() => { if (!panel.hidden) load(); }).observe(panel, {
    attributes: true, attributeFilter: ["hidden"],
  });
})();
