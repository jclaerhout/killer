// Le strict nécessaire autour de HTMX : cacher les secrets, ne pas gêner le joueur
// pendant le polling, et signaler une coupure réseau.
(() => {
  "use strict";
  const HIDE_AFTER = 10000; // ms ; la barre de .countdown dans style.css dure autant
  const SETTLE = 600;
  const body = document.body;

  // --- Secrets : une fois révélés, ils se masquent seuls -----------------------------
  let hideTimer;
  const hideSecrets = () => {
    for (const el of document.querySelectorAll("details[data-secret][open]")) el.open = false;
  };
  document.addEventListener("toggle", (event) => {
    if (!event.target.matches("details[data-secret]") || !event.target.isConnected) return;
    clearTimeout(hideTimer);
    if (event.target.open) hideTimer = setTimeout(hideSecrets, HIDE_AFTER);
  }, true);

  const refresh = () => htmx.trigger(body, "refresh");
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) hideSecrets();
    else refresh();
  });
  window.addEventListener("pagehide", hideSecrets);
  window.addEventListener("pageshow", (event) => { if (event.persisted) refresh(); });

  // --- Étapes de confirmation ----------------------------------------------------------
  document.addEventListener("click", (event) => {
    if (event.target.closest("[data-close]")) event.target.closest("details").open = false;
  });

  // --- Remplacement de l'écran ------------------------------------------------------------
  // Ce qui était ouvert le reste si le nouvel écran le contient encore, et ce qui vient
  // d'apparaître est mis en valeur.
  const all = (selector) => [...document.querySelectorAll(selector)];
  let openIds = [];
  let knownKeys = new Set();
  body.addEventListener("htmx:beforeSwap", () => {
    openIds = all("details[open][id]").map((el) => el.id);
    knownKeys = new Set(all("[data-key]").map((el) => el.dataset.key));
  });
  body.addEventListener("htmx:afterSwap", () => {
    for (const el of all("details[id]")) if (openIds.includes(el.id)) el.open = true;
    for (const el of all("[data-key]")) el.classList.toggle("is-new", !knownKeys.has(el.dataset.key));
    // Un bouton différent vient peut-être d'arriver sous le doigt : on ignore les appuis
    // pendant un court instant, pour que personne ne se déclare mort par accident.
    const screen = document.getElementById("screen");
    screen.classList.add("settling");
    setTimeout(() => screen.classList.remove("settling"), SETTLE);
  });

  // --- Coupure réseau : le polling continue, on prévient seulement -----------------------------
  const banner = document.getElementById("offline");
  for (const name of ["htmx:sendError", "htmx:timeout", "htmx:responseError"]) {
    body.addEventListener(name, () => { banner.hidden = false; });
  }
  body.addEventListener("htmx:afterRequest", (event) => {
    if (event.detail.successful) banner.hidden = true;
  });
})();
