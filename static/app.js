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

  // --- Fin de partie sur le hub : chaque liste rétrécit jusqu'à tenir dans son cadre -----------
  const SMALLEST = 8; // px ; en dessous, la liste défile plutôt que de devenir illisible
  const fit = () => {
    for (const el of all("[data-fit]")) {
      el.style.fontSize = "";
      let size = parseFloat(getComputedStyle(el).fontSize);
      while (size > SMALLEST && (el.scrollHeight > el.clientHeight || el.scrollWidth > el.clientWidth)) {
        size -= 0.5;
        el.style.fontSize = `${size}px`;
      }
    }
  };
  body.addEventListener("htmx:afterSwap", fit);
  window.addEventListener("resize", fit);
  document.fonts.ready.then(fit);
  fit();

  // --- Photo de profil ------------------------------------------------------------------------
  // En http:// le navigateur interdit la caméra aux pages web : on passe par l'appareil photo
  // du téléphone. L'image est recadrée ici, ce qui l'allège et efface aussi ses données GPS.
  const PHOTO_SIZE = 512;
  const PHOTO_TIMEOUT = 20000;
  const photoStatus = document.getElementById("photo-status");
  let statusTimer;
  const tell = (text, duration) => {
    clearTimeout(statusTimer);
    photoStatus.textContent = text;
    photoStatus.hidden = !text;
    if (duration) statusTimer = setTimeout(() => tell(""), duration);
  };

  const squareJpeg = async (file) => {
    const url = URL.createObjectURL(file);
    try {
      const image = new Image();
      await new Promise((resolve, reject) => {
        image.onload = resolve;
        image.onerror = reject;
        image.src = url;
      });
      const side = Math.min(image.naturalWidth, image.naturalHeight);
      const canvas = document.createElement("canvas");
      canvas.width = canvas.height = PHOTO_SIZE;
      canvas.getContext("2d").drawImage(
        image, (image.naturalWidth - side) / 2, (image.naturalHeight - side) / 2, side, side,
        0, 0, PHOTO_SIZE, PHOTO_SIZE);
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.85));
      if (!blob) throw new Error("image vide");
      return blob;
    } finally {
      URL.revokeObjectURL(url);
    }
  };

  const sendPhoto = async (file) => {
    tell("Envoi de ta photo…");
    let jpeg;
    try {
      jpeg = await squareJpeg(file);
    } catch {
      return tell("Impossible de lire cette photo. Essaie avec une autre.", 6000);
    }
    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), PHOTO_TIMEOUT);
    try {
      const response = await fetch("/photo", {
        method: "POST", body: jpeg, headers: { "Content-Type": "image/jpeg" }, signal: abort.signal,
      });
      if (!response.ok) {
        const refusal = response.status < 500 && await response.text();
        return tell(refusal || "Petit souci technique. Réessaie.", 6000);
      }
    } catch {
      return tell("La photo n'est pas partie. Vérifie le Wi-Fi et réessaie.", 6000);
    } finally {
      clearTimeout(timer);
    }
    const panel = document.getElementById("my-photo");
    if (panel) panel.open = false;
    tell("Photo enregistrée.", 2500);
    refresh();
  };

  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-photo]");
    if (button) document.getElementById(button.dataset.photo).click();
  });
  for (const input of all('input[type="file"]')) {
    input.addEventListener("change", () => {
      const [file] = input.files;
      input.value = "";  // pour pouvoir rechoisir la même photo
      if (file) sendPhoto(file);
    });
  }

  // --- Coupure réseau : le polling continue, on prévient seulement -----------------------------
  const banner = document.getElementById("offline");
  for (const name of ["htmx:sendError", "htmx:timeout", "htmx:responseError"]) {
    body.addEventListener(name, () => { banner.hidden = false; });
  }
  body.addEventListener("htmx:afterRequest", (event) => {
    if (event.detail.successful) banner.hidden = true;
  });
})();
