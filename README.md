# Killer digital

Un killer pour une soirée d'une douzaine de personnes : chacun reçoit sur son téléphone une cible et une mission secrètes, et un iPad posé dans la pièce affiche les vivants, les morts et le fil des éliminations.

Tout tourne sur un laptop, sur le Wi-Fi local. Une fois l'installation faite, Internet n'est plus nécessaire.

> **Organisateur, tu joues aussi.** Trois endroits contiennent des secrets : `missions.txt`, la base `data/killer.db`, et le lien de reconnexion d'un autre joueur. Ne les ouvre pas pendant la partie. L'admin, le hub et les logs, eux, sont sans danger.

## Installation

Il faut Python 3 avec de quoi créer un venv. Sur Ubuntu, l'un des deux paquets suffit :

    sudo apt install python3-venv     # ou python3-pip, déjà présent sur ce laptop

Le reste est fait par `./run.sh` au premier lancement (connexion Internet nécessaire cette fois-là).

## Lancement

    ./run.sh

Le script crée le venv, installe les dépendances, prépare `.env` et la base, puis affiche les adresses des joueurs, du hub et de l'admin. Au tout premier lancement, il génère aussi le code PIN de l'admin et l'affiche.

`Ctrl+C` arrête le serveur. Relancer `./run.sh` reprend la partie exactement où elle en était, téléphones connectés compris.

Tant que le serveur tourne, la mise en veille du laptop est bloquée (`systemd-inhibit`).

### Essayer seul, sans toucher à la vraie partie

    ./run.sh --test                                # terminal 1, port 8001
    .venv/bin/python scripts/bots.py 6             # terminal 2 : 6 faux joueurs
    .venv/bin/python scripts/bots.py 6 --attaque   # variante : ils tuent aussi

Inscris-toi avec ton téléphone, puis démarre la partie dans l'admin **du port 8001** (même code PIN). Les bots confirment leur mort au bout de 2 secondes. Avec `--attaque`, l'un d'eux finira par déclarer t'avoir tué.

Le mode test a sa base (`data-test/`), ses cookies et ses fausses missions (`scripts/missions-test.txt`). Un badge « Mode test » s'affiche sur tous les écrans, et les bots refusent de jouer sur la vraie partie.

## Configuration

Dans `.env`, créé au premier lancement à partir de `.env.example` :

| Variable | Rôle | Par défaut |
|---|---|---|
| `ADMIN_PIN` | Code de `/admin`, au moins 4 chiffres. Le changer déconnecte les admins. | généré |
| `PORT` | Port d'écoute. Le mode test utilise le suivant. | 8000 |
| `WIFI_NAME` | Nom du Wi-Fi affiché aux joueurs sur le hub. | Nouvel An 2027 |
| `WIFI_PASSWORD` | Mot de passe du Wi-Fi, affiché lui aussi sur le hub. | vide |
| `INTERFACE` | Carte réseau dont l'IP va dans les QR codes, par exemple `enx00e04c6828f6`. | route par défaut |
| `BASE_URL` | Adresse fixe, par exemple `http://192.168.1.36:8000`. Désactive la détection. | détectée |

Relance `./run.sh` après une modification.

**QR code de connexion au Wi-Fi :** l'app le dessine elle-même à partir de `WIFI_NAME` et `WIFI_PASSWORD` (WPA/WPA2). Ils doivent être identiques à ceux de la box, majuscules et espaces compris.

L'IP est relue en permanence : si elle change, le QR code du hub se met à jour en 3 secondes, sans relance. Si `INTERFACE` n'a pas d'adresse (câble débranché), c'est la route par défaut qui sert.

Les missions sont dans `missions.txt`, une par ligne, relues à chaque démarrage de partie. Il en faut au moins autant que de joueurs. Un `!` en début de ligne rend une mission **prioritaire** : ces missions-là sont toutes distribuées avant qu'on pioche dans les autres. Pour ne pas te gâcher la surprise, fais-les relire par quelqu'un qui ne joue pas.

## Déroulé d'une partie

1. **Lobby.** Ouvre `/hub` sur l'iPad : il affiche les deux étapes, le Wi-Fi puis le QR code, et les règles du jeu. Chacun entre son prénom, puis prend une photo ou en choisit une. Toi aussi.
2. **Démarrage.** Dans `/admin`, « Démarrer la partie ». Plus personne ne peut s'inscrire ensuite.
3. **Chasse.** Chacun révèle sa cible et sa mission, qui se remasquent après 10 secondes. Mission accomplie : « J'ai tué ma cible ».
4. **Confirmation.** La victime confirme sur son téléphone. Le tueur hérite alors de sa cible et de sa mission. Si elle conteste, réglez-le de vive voix, ou tranche dans l'admin : tu n'y verras que le nom de la victime.
5. **Fin.** Quand il reste un survivant, ou quand tu cliques sur « Terminer la partie maintenant ». Tout est révélé sur tous les écrans.
6. **Récit.** Le hub affiche le résumé de la partie en un seul écran. Le récit complet, action par action, s'ouvre depuis chaque téléphone et se télécharge depuis l'admin.
7. **Nouvelle partie.** « Rejouer avec les mêmes joueurs » garde les inscrits et leurs photos ; « Repartir de zéro » efface aussi les joueurs. Dans les deux cas, le récit est d'abord enregistré dans `data/recaps/`.

**Sons.** L'écran commun joue un gong au démarrage, un cri à chaque meurtre confirmé et une fanfare à la fin. Le navigateur l'interdit tant qu'on n'a pas appuyé une fois sur « Activer le son ». Pour changer un son, remplace `start.mp3`, `kill.mp3` ou `end.mp3` dans `static/sounds/`, puis recharge le hub.

Des inscrits traînent dans le lobby avant même de jouer ? Dans l'admin, « Vider le lobby ».

Dans l'admin, touche un nom pour reconnecter ou retirer un joueur. « Annuler cet événement » revient juste avant la dernière élimination, le dernier retrait ou la fin de partie, autant de fois que nécessaire.

**Téléphone changé, déchargé ou cookies perdus :** admin, nom du joueur, « Reconnecter », puis fais scanner le QR code. L'ancien téléphone est déconnecté.

## Checklist du jour J

- [ ] Laptop **sur secteur** et **câblé** à la box, `INTERFACE` réglée sur cette carte.
- [ ] **IP du laptop stable, de préférence réservée dans le DHCP** pour l'adresse MAC de la carte câblée. Si elle change, le QR code suit, mais l'iPad et les téléphones déjà ouverts restent sur l'ancienne adresse : rouvre `/hub`, et reconnecte chaque joueur depuis l'admin (un cookie est lié à l'adresse).
- [ ] Wi-Fi `WIFI_NAME` actif, **sur le même réseau que le laptop** et **sans isolation des clients**. Attention aux réseaux « invités », qui l'activent souvent.
- [ ] `./run.sh` lancé une fois avec Internet, et l'adresse affichée est bien celle de la carte câblée.
- [ ] iPad : verrouillage automatique sur « Jamais » (Réglages, Luminosité et affichage), branché.
- [ ] iPad : `/hub` ajouté à l'écran d'accueil depuis Safari, pour l'avoir en plein écran.
- [ ] Télé comme écran commun : ouvrir `/hub` dans son navigateur, et désactiver l'économiseur d'écran et l'arrêt automatique.
- [ ] Télé : « Activer le son » pressé sur le hub (un gong confirme), volume réglé. À refaire si la page est rechargée.
- [ ] Un tour complet testé avec **un iPhone et un Android**.
- [ ] Code PIN noté, et `/admin` ouvert sur ton téléphone.
- [ ] Mode test arrêté.

## Dépannage

**Un téléphone n'ouvre pas la page.**
Vérifie qu'il est sur le même Wi-Fi, sans VPN, et que l'adresse commence par `http://` et non `https://`. Si aucun téléphone n'y arrive, regarde le pare-feu avec `sudo ufw status`. S'il est actif :

    sudo ufw allow from 192.168.1.0/24 to any port 8000 proto tcp   # ouvre le port au réseau local

**L'adresse affichée est fausse** (Docker, Tailscale ou autre VPN). `ip -br addr` donne la bonne carte ; mets son nom dans `INTERFACE` et relance.

**« Reconnexion… » reste affiché.** Le téléphone ne joint plus le serveur : Wi-Fi coupé ou serveur arrêté. Le bandeau disparaît tout seul au retour, sans recharger la page.

**Un joueur retombe sur « La partie a commencé ».** Il a changé de navigateur, est en navigation privée, ou a ouvert le QR code dans une autre application que Safari ou Chrome. Reconnecte-le depuis l'admin.

**« Trop d'essais » sur le code PIN.** Attends cinq minutes, ou relance le serveur. Le code est dans `.env`.

**« Address already in use ».** Un autre serveur occupe le port : `ss -ltnp | grep 8000`.

**Le venv ne marche plus** (par exemple après une mise à jour de Python). Avec Internet : `rm -rf .venv`, puis `./run.sh`. La partie n'est pas touchée.

**Sauvegarder ou repartir de zéro.** Tout l'état est dans `data/`. Serveur arrêté, copie ce dossier pour le sauvegarder, ou renomme-le pour repartir d'une base vide.

**Logs.** Ils s'affichent dans le terminal : une ligne par action, sans cible, tueur, mission ni jeton. Il n'y a volontairement pas de journal d'accès, car l'heure et l'IP d'une déclaration suffiraient à trahir un tueur.

**Retrouver le récit d'une partie passée.** Dans `data/recaps/`, un fichier par partie, nommé d'après son heure de début. Ouvre-le dans un navigateur.

## Pour lire le code

| Fichier | Contenu |
|---|---|
| `engine.py` | Les règles, les transactions, et les vues qui décident ce que chaque écran peut savoir |
| `app.py` | Les routes, les cookies, le polling |
| `config.py` | `.env`, clé secrète, détection de l'IP |
| `templates/_*.html` | Les fragments rechargés toutes les 3 secondes |
| `static/app.js` | Masquage des secrets, recadrage et envoi des photos, confort du polling, bandeau de reconnexion |
| `static/sound.js` | Les sons de l'écran commun |

Les tests durent environ 20 secondes :

    .venv/bin/python -m pytest -q

## Décisions

Les points que le cahier des charges laissait ouverts :

- **La fin manuelle s'annule aussi**, comme une élimination, en cas d'appui par erreur.
- **Nouvelle partie** n'est possible qu'une fois la partie terminée. « Rejouer avec les mêmes joueurs » ne garde pas ceux qui ont été retirés. Les résultats précédents sont effacés, après l'enregistrement du récit. Si le récit ne peut pas être écrit, rien n'est effacé.
- **Récit de la partie :** un fichier HTML autonome, photos comprises, qui s'ouvre sans le serveur. Il n'est accessible qu'une fois la partie finie, et n'est écrit sur le disque qu'au lancement de la suivante : tant que la fin peut être annulée, il trahirait une partie en cours. Il raconte aussi ce qui a été annulé, mais pas les reconnexions ni les photos.
- **Missions prioritaires :** elles sortent toujours, mais qui reçoit laquelle reste tiré au sort, puisque l'organisateur joue aussi. Avec moins de joueurs que de missions prioritaires, on pioche parmi elles.
- **Hub sur une télé :** il doit marcher sur une Samsung de 2021, dont le navigateur date de 2019 (Chromium 76). Deux expressions de `static/htmx.min.js` ont donc été réécrites à l'identique dans une syntaxe plus ancienne ; à refaire si on met HTMX à jour (un test le vérifie).
- **Sons :** ils suivent ce que le hub affiche, donc jamais avant la confirmation d'un meurtre. Une annulation, un retrait ou un rechargement de page ne jouent rien. Si le dernier meurtre finit la partie, le cri passe avant la fanfare.
- **Hub de fin :** les listes rétrécissent jusqu'à tenir sur l'écran, sans défilement.
- **Un joueur retiré** apparaît « a quitté la partie » sur le hub. Ses meurtres comptent dans le classement.
- **Sans aucun meurtre**, le meilleur tueur est « Personne ».
- **Les résultats** sont visibles par tous à la fin, même sur un téléphone sans session.
- **Le lien de reconnexion** ouvre d'abord une page avec un bouton. Sinon, l'aperçu automatique d'une messagerie suffirait à le consommer.
- **Annuler un événement** ne touche pas aux sessions : un joueur reconnecté entre-temps le reste.
- **Code PIN :** 5 essais ratés par adresse IP toutes les 5 minutes, pour qu'un invité ne puisse pas bloquer l'organisateur.
- **Après chaque changement d'écran**, les appuis sont ignorés pendant 0,6 seconde, pour ne pas valider sa mort parce qu'un bouton vient d'arriver sous le doigt.
- **Heures affichées :** celle de la confirmation sur le hub, celle de la déclaration dans l'admin.
- **Photos de profil :** facultatives, l'initiale du prénom les remplace. Elles sont recadrées en carré par le téléphone, ce qui efface aussi leurs données GPS, puis rangées dans la base. Elles sont figées au lancement de la partie : on ne peut plus ni en ajouter, ni en changer. Elles suivent le joueur dans « Rejouer avec les mêmes joueurs » et disparaissent avec lui.
- **Appareil photo :** en `http://`, un navigateur interdit la caméra aux pages web. Le bouton ouvre donc l'appareil photo du téléphone.
- **Police :** Abril Fatface, licence libre OFL, servie localement.
