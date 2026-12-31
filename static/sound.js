// Les sons du hub : coup d'envoi, meurtre, fin de partie. Chargé par l'écran commun seulement.
// Comme app.js, ce fichier doit rester lisible par Chromium 76 (télé Samsung de 2021).
(() => {
  "use strict";
  const LATE = 5000; // ms ; un son resté bloqué plus longtemps ne correspond plus à rien
  const button = document.getElementById("sound");
  const context = new AudioContext();

  const loading = {};
  const load = (name) => {
    if (!loading[name]) {
      loading[name] = fetch(`/static/sounds/${name}.mp3`)
        .then((response) => {
          if (!response.ok) throw new Error(`son introuvable : ${name}`);
          return response.arrayBuffer();
        })
        .then((data) => context.decodeAudioData(data));
      // Une coupure réseau ne condamne pas le son : on réessaiera au moment de le jouer.
      loading[name].catch(() => { delete loading[name]; });
    }
    return loading[name];
  };

  // Les sons s'enchaînent sans se couvrir : le dernier meurtre s'entend avant la fanfare.
  let freeAt = 0;
  const play = async (names) => {
    const asked = Date.now();
    await context.resume(); // reste en attente tant que personne n'a appuyé sur la page
    for (const name of names) {
      const buffer = await load(name);
      if (Date.now() - asked > LATE) return;
      const source = context.createBufferSource();
      source.buffer = buffer;
      source.connect(context.destination);
      freeAt = Math.max(context.currentTime, freeAt);
      source.start(freeAt);
      freeAt += buffer.duration;
    }
  };
  const playSafely = (names) => play(names).catch((error) => console.warn(error));

  // --- Autorisation : un navigateur reste muet jusqu'au premier appui sur la page ---------------
  const showButton = () => { button.hidden = context.state === "running"; };
  context.addEventListener("statechange", showButton);
  showButton();
  button.focus(); // la touche OK de la télécommande suffit
  document.addEventListener("click", () => {
    if (context.state !== "running") playSafely(["start"]); // on entend tout de suite si ça marche
  });

  // --- Ce qui a changé entre deux écrans ----------------------------------------------------------
  // Une annulation fait reculer la partie : elle ne déclenche rien.
  const read = () => {
    const { status, deaths } = document.querySelector("[data-status]").dataset;
    return { status, deaths: Number(deaths) };
  };
  let before = read();
  document.body.addEventListener("htmx:afterSwap", () => {
    const now = read();
    const names = [];
    if (before.status === "lobby" && now.status === "running") names.push("start");
    if (now.deaths > before.deaths) names.push("kill");
    if (before.status === "running" && now.status === "finished") names.push("end");
    before = now;
    if (names.length) playSafely(names);
  });

  ["start", "kill", "end"].forEach((name) => load(name).catch(() => {}));
})();
