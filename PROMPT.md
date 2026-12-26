# Killer digital : cahier des charges v1

Tu vas construire de bout en bout une petite application web pour jouer au « killer » pendant une soirée. Ce document contient tout le contexte et toutes les décisions déjà prises. Lis-le en entier avant d'écrire la moindre ligne.

## 1. Contexte

- J'organise le réveillon du 31 décembre 2026 chez moi, avec environ 12 personnes. La tradition est de faire un jeu, d'habitude un killer sur papier. Cette année je le veux informatisé.
- L'app tourne sur mon laptop Ubuntu 26, sur mon réseau Wi-Fi local. Les joueurs utilisent leur smartphone (iPhone et Android). Un iPad posé dans la pièce sert d'écran commun, le « hub ». Il diffuse aussi Spotify en arrière-plan.
- Je suis administrateur réseau, à l'aise avec Python et Linux. Je dois pouvoir relire et dépanner le code moi-même pendant la soirée.
- **Je joue aussi.** Ni la page admin, ni les logs, ni ce que tu m'affiches dans le terminal ne doivent me révéler qui cible qui pendant une vraie partie.

**Priorité absolue : une base simple, fiable et testée.** Les fonctionnalités avancées viendront après.

## 2. Règles du jeu

1. Chaque joueur reçoit en secret une **cible** (un autre joueur) et une **mission** (par exemple « lui faire dire trois fois "waouh" »).
2. Les cibles forment **une seule boucle fermée** : A cible B, B cible C, …, le dernier cible A.
3. Quand un joueur réussit sa mission sur sa cible, il la tue. Il récupère alors **la cible et la mission de sa victime**. La mission accomplie est consommée.
4. Un joueur tué est éliminé.
5. La partie se termine quand il reste un seul survivant, ou quand l'admin y met fin.
6. Deux titres à la fin : **dernier survivant** et **meilleur tueur** (le plus de meurtres, ex æquo possibles). En cas de fin manuelle avec plusieurs survivants, ils sont tous affichés comme survivants, classés par nombre de meurtres.

## 3. Stack imposée

| Besoin | Choix |
|---|---|
| Backend | Python 3 du système, dans un venv, avec Flask |
| Serveur | Gunicorn, **1 worker**, threads (`gthread`, environ 8) |
| Données | SQLite via le module standard `sqlite3`, sans ORM |
| Pages | Templates Jinja2 |
| Interactivité | HTMX 2.x avec polling toutes les 3 s, et un minimum de JavaScript |
| Style | Un seul fichier CSS écrit à la main, mobile d'abord |
| QR codes | `segno`, en SVG |
| Tests | `pytest` |

Contraintes :
- Pas de React, de WebSockets, de Docker, d'étape de build ni de framework CSS.
- **Tout doit fonctionner sans Internet pendant la partie.** HTMX est copié dans `static/`. Aucun CDN, aucune police distante.
- Prends les versions stables actuelles et fige-les dans `requirements.txt`.
- L'app est servie en HTTP sur le réseau local. N'utilise aucune API de navigateur qui exige HTTPS (Wake Lock, caméra, notifications push).

## 4. Écrans

### 4.1 Joueur : `/`

**Sans session, dans le lobby :** un champ prénom et un bouton « Rejoindre ». Prénom de 1 à 20 caractères, espaces superflus retirés, doublons refusés sans tenir compte de la casse ni des accents.

**Sans session, partie en cours :** message « La partie a commencé. Si tu joues déjà, demande un lien de reconnexion à l'organisateur. »

**Inscrit, dans le lobby :** « Tu es inscrit, [prénom] » et le nombre de joueurs présents.

**Vivant, partie en cours :**
- Cible et mission sont **masquées par défaut**. Un bouton « Révéler » les affiche, puis elles se masquent seules après 10 s ou quand la page passe en arrière-plan.
- Un bouton « J'ai tué ma cible » ouvre une étape de confirmation intégrée à la page, sans boîte de dialogue du navigateur.
- Après déclaration : « En attente de confirmation », avec un bouton pour annuler.
- Si la victime conteste : « Ta cible conteste. Réglez ça de vive voix ou demandez à l'organisateur. »

**Quand quelqu'un déclare m'avoir tué :** l'écran affiche le nom du tueur et la mission accomplie, avec deux boutons, « Oui, je suis mort » et « Je conteste ». Après une contestation, je peux encore confirmer.

**Mort :** qui m'a tué, avec quelle mission, l'heure, et un rappel de ne rien révéler aux vivants.

**Partie terminée :** les résultats complets (voir 4.2).

### 4.2 Hub iPad : `/hub`

Page publique, en lecture seule, lisible à 3 mètres, en paysage comme en portrait.

- **Lobby :** titre, grand QR code vers `/`, URL écrite en clair, prénoms des inscrits qui apparaissent au fur et à mesure.
- **En cours :** nombre de survivants, liste des vivants et des morts, fil des éliminations (heure, victime, mission accomplie). **Jamais le nom du tueur ni le nombre de meurtres par joueur.** Les meurtres en attente ou contestés n'apparaissent pas.
- **Terminée :** dernier survivant, meilleur tueur, classement, et révélation de tous les meurtres dans l'ordre (qui, qui, quelle mission, quelle heure).

Les listes de joueurs sont **toujours triées par ordre alphabétique**, ici comme dans l'admin, pour ne pas trahir l'ordre de la boucle.

### 4.3 Admin : `/admin`

Protégée par un code PIN lu dans la configuration, avec limitation des essais. Utilisable sur smartphone.

- Voir les inscrits et retirer quelqu'un du lobby.
- Démarrer la partie (minimum 3 joueurs, et au moins autant de missions que de joueurs).
- Voir les meurtres en attente ou contestés avec **uniquement le nom de la victime** et l'heure, puis « Valider d'office » ou « Annuler ».
- Annuler le dernier événement (élimination ou retrait), répétable.
- Retirer un joueur qui quitte la soirée.
- Reconnecter un joueur : génère un QR code et un lien `/r/<jeton>` à usage unique, qui ouvre sa session sur un nouvel appareil et invalide l'ancienne.
- Terminer la partie maintenant.
- Nouvelle partie : retour au lobby, soit en gardant les joueurs, soit en effaçant tout.

Toute action destructive demande une confirmation intégrée à la page. Aucune réponse HTML ou HTTP de l'admin ne contient de cible, de tueur ou de mission en cours.

## 5. Logique précise et cas limites

Mets toute la logique dans un module `engine.py` qui ne dépend pas de Flask, pour pouvoir le tester seul.

- **Démarrage :** mélange aléatoire des joueurs avec `random.SystemRandom`, puis boucle. Chaque joueur reçoit une mission différente.
- **Déclaration :** au plus un meurtre ouvert par tueur. Le formulaire envoie l'identifiant de la cible affichée. Le serveur refuse si elle ne correspond plus à la cible actuelle.
- **Confirmation de A tue B :** B devient mort, A prend la cible et la mission de B. Si la nouvelle cible de A est A lui-même, la partie est finie.
- **Déclarations croisées :** l'ordre des confirmations fait foi. Si B est éliminé alors qu'il avait lui-même un meurtre ouvert, celui-ci est annulé.
- **Deux survivants :** A cible B et B cible A, les deux peuvent déclarer. La première confirmation gagne.
- **Retrait d'un joueur en cours de partie :** celui qui le ciblait prend sa cible et **garde sa propre mission**. Les meurtres ouverts qui impliquent le joueur retiré sont annulés. S'il ne reste qu'un joueur, la partie est finie. Un retrait ne compte pas comme un meurtre.
- **Annulation :** avant chaque élimination ou retrait, enregistre un instantané complet de l'état (joueurs, cibles, missions, statut de la partie). Annuler restaure le dernier instantané et annule les meurtres ouverts. Cela marche aussi quand la partie vient de se terminer.
- **Double clic, requête répétée ou page périmée :** aucun effet en double, jamais d'erreur 500. Affiche un message clair et l'état à jour.
- **Atomicité :** chaque changement d'état se fait dans une seule transaction `BEGIN IMMEDIATE`, avec les vérifications à l'intérieur. SQLite en mode WAL avec `busy_timeout`, une connexion par requête.
- **Redémarrage :** si le serveur ou le laptop redémarre, la partie reprend exactement où elle en était, sessions des joueurs comprises. La clé secrète est donc générée au premier lancement et conservée sur disque.

**Invariant à vérifier après chaque changement :** les joueurs vivants forment une seule boucle fermée, personne ne se cible soi-même, et chaque vivant a une mission unique.

Modèle de données suggéré, que tu peux ajuster : `game`, `players` (avec `target_id` et `mission_id`), `missions`, `kills` (statuts `pending`, `contested`, `confirmed`, `cancelled`, `undone`), `snapshots`.

## 6. Polling

- Chaque écran recharge un fragment HTML toutes les 3 s, et immédiatement quand la page redevient visible.
- **Si rien n'a changé, le serveur répond 204** pour que HTMX ne remplace rien. Sinon une mission révélée se remasquerait et l'écran clignoterait. Par exemple, le client renvoie une empreinte du dernier fragment reçu.
- Le polling ne doit jamais interrompre une étape de confirmation ou une saisie, sauf si l'état du joueur a réellement changé.
- Si le serveur ne répond plus, affiche un petit bandeau « Reconnexion… » et continue d'essayer.
- Les réponses dynamiques portent `Cache-Control: no-store`.

## 7. Sessions et sécurité

C'est un jeu entre amis sur un réseau local, donc reste proportionné :
- Session joueur : jeton aléatoire dans un cookie `HttpOnly`, `SameSite=Lax`, valable 48 h. Pas d'attribut `Secure`, puisqu'on est en HTTP.
- Toutes les modifications passent par POST.
- Un joueur ne reçoit jamais, même dans le code source de la page, une information qu'il ne devrait pas voir.
- Les prénoms sont échappés à l'affichage.
- Les logs ne contiennent ni cible, ni mission, ni jeton.

## 8. Design

- Interface entièrement en français, tutoiement, ton complice et un peu dramatique.
- Thème sombre : ce sera utilisé le soir, et un écran lumineux attire l'attention.
- Un seul thème visuel cohérent, avec une couleur d'accent. Pas d'image sous droits.
- Smartphone à partir de 360 px de large, sans défilement horizontal. Zones tactiles d'au moins 48 px, champs de saisie en 16 px minimum pour éviter le zoom automatique d'iOS, respect des `safe-area`.
- iPad : grande typographie, lisible de loin, 12 à 16 joueurs visibles sans défilement.
- Aucun son : Spotify tourne sur l'iPad.

## 9. Missions

- Les missions sont dans `missions.txt`, une par ligne, lignes vides et lignes commençant par `#` ignorées. Le fichier est relu à chaque démarrage de partie.
- Écris-en **40 en français**. Comme je joue, **ne les affiche pas dans le terminal ni dans ton résumé**.
- Chaque mission doit fonctionner avec n'importe quelle cible, être faisable dans un appartement ou une maison pendant un réveillon, demander un peu de ruse, et avoir une réussite indiscutable.
- Varie : faire dire un mot, faire faire un geste, faire toucher ou porter un objet courant, obtenir une réponse précise.
- Exclus : tout ce qui est dangereux, humiliant, sexuel, qui pousse à boire de l'alcool, qui touche à la nourriture de quelqu'un à son insu, ou qui oblige à sortir.

## 10. Exécution sur le laptop

- `./run.sh` fait tout : crée le venv si besoin, installe les dépendances, initialise la base, puis lance Gunicorn sur `0.0.0.0:8000`. Une fois l'installation faite, il doit démarrer sans Internet.
- `run.sh` utilise `systemd-inhibit` pour empêcher la mise en veille pendant que le serveur tourne. Si l'inhibition échoue, il avertit et lance quand même le serveur.
- Au démarrage, il affiche l'URL des joueurs, celle du hub et celle de l'admin.
- Configuration dans un fichier `.env` ignoré par git, avec un `.env.example` : PIN admin, port, URL de base. Si le PIN manque, génère-le et affiche-le au premier lancement.
- L'adresse IP locale est détectée automatiquement, mais `BASE_URL` permet de la forcer, car une interface Docker ou VPN peut fausser la détection. Les QR codes utilisent toujours cette URL.
- **N'exécute aucune commande `sudo`.** Si une est nécessaire (paquet `python3-venv`, ouverture du port dans `ufw`), donne-la-moi avec une explication d'une ligne.

## 11. Tests exigés

1. **Moteur :** démarrage, élimination, héritage, contestation, déclarations croisées, deux survivants, retrait, annulation (y compris après la fin et plusieurs fois de suite), fin manuelle.
2. **Aléatoire :** au moins 500 parties simulées de 3 à 16 joueurs avec des actions au hasard, en vérifiant l'invariant après chacune.
3. **HTTP :** une partie complète à 12 joueurs avec le client de test Flask, de l'inscription aux résultats.
4. **Secret :** aucune réponse de `/hub` ou `/admin` pendant une partie ne contient de tueur, de cible ou de mission non accomplie. Aucun joueur ne reçoit les secrets d'un autre.
5. **Concurrence :** deux confirmations simultanées du même meurtre ne produisent qu'un seul effet.
6. **Redémarrage :** la partie reprend après un arrêt du serveur en cours de jeu.

Ajoute `scripts/bots.py`, qui inscrit N faux joueurs par HTTP et leur fait confirmer automatiquement leur mort, pour que je puisse essayer l'app seul avec mon téléphone. Il doit fonctionner sur une base de test séparée de la vraie.

Vérifie aussi le rendu avec des captures d'écran si un navigateur automatisé est installable sans `sudo` : 360×740 et 390×844 pour le joueur et l'admin, 1180×820 et 820×1180 pour le hub. Regarde les images et corrige ce qui déborde ou se lit mal. Si ce n'est pas possible, dis-le-moi clairement.

## 12. Hors périmètre de la v1

Ne développe pas ces idées et ne crée pas d'abstractions pour les préparer. Elles viendront une fois la base testée :
- les morts qui deviennent des fantômes (inventer des missions, voter pour le plus beau meurtre, envoyer un faux indice)
- les événements surprise (« les cibles tournent », immunités temporaires)
- les photos comme preuves de meurtre
- l'arrivée d'un joueur après le début de la partie
- l'élimination d'un tueur démasqué par sa cible

## 13. Méthode de travail

1. Vérifie l'environnement : version d'Ubuntu, de Python, disponibilité de `venv`.
2. Initialise git et crée un `CLAUDE.md` court : but du projet, stack, commandes utiles, règle de ne jamais révéler les secrets d'une partie.
3. Avance par étapes. À chaque étape, les tests passent et tu fais un commit :
   1. moteur de jeu et ses tests
   2. inscription, sessions, lobby et hub
   3. écran joueur et cycle complet d'un meurtre
   4. admin
   5. finitions visuelles, `run.sh`, bots, README
4. **Travaille en autonomie.** Si un détail manque, choisis l'option la plus simple, note-la dans la section « Décisions » du README et continue. Ne t'arrête que si tu es réellement bloqué.
5. Si une consigne en contredit une autre, le secret du jeu et la fiabilité passent avant le reste.

Le README, en français, contient : installation, lancement, configuration, déroulé d'une partie, dépannage, et une checklist du jour J (laptop sur secteur, IP réservée dans le DHCP, Wi-Fi sans isolation des clients, verrouillage automatique de l'iPad désactivé, test avec un iPhone et un Android).

## 14. Terminé quand

- [ ] `./run.sh` lance l'app depuis un clone propre
- [ ] tous les tests de la section 11 passent
- [ ] une partie complète à 12 joueurs va de l'inscription aux résultats
- [ ] un arrêt suivi d'une relance du serveur en pleine partie ne perd rien
- [ ] une mission révélée ne se remasque pas et l'écran ne clignote pas à cause du polling
- [ ] aucune requête ne part vers Internet pendant la partie
- [ ] le README est complet

À la fin, donne-moi un résumé court : ce qui marche, ce que tu as réellement vérifié et comment, ce que tu n'as pas pu vérifier, les commandes `sudo` éventuelles, et les 3 premières choses à tester avec mon téléphone et l'iPad.

Commence maintenant par l'étape 1.
