# Gluetun Companion

[![fr](https://img.shields.io/badge/lang-fr-blue)](README.md)
[![en](https://img.shields.io/badge/lang-en-red)](README.en.md)

[![Build](https://github.com/Aerya/Gluetun-Companion/actions/workflows/docker-publish.yml/badge.svg?branch=main)](https://github.com/Aerya/Gluetun-Companion/actions/workflows/docker-publish.yml)
[![Trivy CVE scan](https://img.shields.io/badge/Trivy-enabled-1904DA?logo=aquasecurity&logoColor=white)](https://github.com/Aerya/Gluetun-Companion/blob/main/.github/workflows/trivy-scan.yml)
[![Dependabot](https://img.shields.io/badge/Dependabot-enabled-025E8C?logo=dependabot&logoColor=white)](https://github.com/Aerya/Gluetun-Companion/blob/main/.github/dependabot.yml)
[![Docker](https://img.shields.io/badge/Docker-ready-2496ED?logo=docker&logoColor=white)](https://github.com/Aerya/Gluetun-Companion/pkgs/container/gluetun-companion)
[![Architecture](https://img.shields.io/badge/arch-amd64%20%7C%20arm64-lightgrey)](#)
[![Gluetun compatible](https://img.shields.io/badge/Gluetun-compatible-0d1117?logo=github&logoColor=white)](https://github.com/qdm12/gluetun)
[![AirVPN compatible](https://img.shields.io/badge/AirVPN-compatible-1a7a3d)](https://airvpn.org/?referred_by=483746)
[![Proton compatible](https://img.shields.io/badge/Proton-compatible-6d4aff?logo=protonvpn&logoColor=white)](https://protonvpn.com)
[![Unraid DockerMan](https://img.shields.io/badge/Unraid-DockerMan-f15a2b?logo=unraid&logoColor=white)](#)
[![Discord](https://img.shields.io/badge/Discord-webhook-5865F2?logo=discord&logoColor=white)](https://discord.com/developers/docs/resources/webhook)
[![Apprise](https://img.shields.io/badge/Apprise-compatible-3d85c8?logo=python&logoColor=white)](https://github.com/caronc/apprise)
[![Docker socket-proxy](https://img.shields.io/badge/socket--proxy-compatible-blueviolet?logo=docker&logoColor=white)](https://github.com/Tecnativa/docker-socket-proxy)

**Article lié** — Présentation et tour d'horizon illustré (captures d'écran de l'interface) sur le blog : **[Gluetun Companion : interface web pour piloter automatiquement vos serveurs VPN WireGuard et OpenVPN dans Gluetun](https://upandclear.org/2026/06/16/gluetun-companion-interface-web-pour-piloter-automatiquement-vos-serveurs-vpn-wireguard-et-openvpn-dans-gluetun/)**.

**Vous l'utilisez ? Vous l'aimez ? [⭐ Ajouter une étoile !](https://github.com/Aerya/Gluetun-Companion/stargazers)** — ça prend deux secondes.

Gluetun Companion est une interface Web pour piloter un container [Gluetun](https://github.com/qdm12/gluetun) existant : benchmarks VPN, sélection automatique, bascules, gestion des containers dépendants, trackers BitTorrent, port forwarding et métriques.

> [!IMPORTANT]
> ## 📚 Documentation complète
>
> 🇫🇷 **[Ouvrir le Wiki français](https://github.com/Aerya/Gluetun-Companion/wiki)**
> &nbsp;·&nbsp;
> 🇬🇧 **[Open the English Wiki](https://github.com/Aerya/Gluetun-Companion/wiki/English)**

**Vous voulez aller à l’essentiel ?** Consultez la [compatibilité](#compatibilité), passez directement au [démarrage rapide](#démarrage-rapide), puis revenez aux [fonctionnalités](#fonctionnalités) et au [fonctionnement détaillé](https://github.com/Aerya/Gluetun-Companion/wiki/Fonctionnement) selon vos besoins. La maintenance du projet est décrite dans le Wiki, notamment les [workflows automatisés](https://github.com/Aerya/Gluetun-Companion/wiki/Workflows-automatisés) et la [sécurité](https://github.com/Aerya/Gluetun-Companion/wiki/Sécurité).

Gluetun Companion est une interface Web pour piloter automatiquement vos serveurs VPN WireGuard et OpenVPN dans [Gluetun](https://github.com/qdm12/gluetun) :

- Il benchmarke vos serveurs depuis le tunnel VPN lui-même, en mode sidecar sans redémarrer Gluetun, ou via le proxy HTTP intégré ;
- chaque serveur est évalué sur le débit, la latence, le jitter, la perte de paquets, le DNS, l’historique et la stabilité réelle ;
- le meilleur serveur peut être sélectionné automatiquement selon votre usage : équilibré, gaming, BitTorrent, DDL, téléchargement ou streaming ;
- les pools de rotation permettent aussi de changer de serveur sans benchmark, en aléatoire, round-robin ou selon le meilleur débit historique ;
- les profils VPN gèrent plusieurs fournisseurs, protocoles et configurations personnalisées, avec chiffrement des secrets et support WireGuard/OpenVPN ;
- le catalogue Gluetun, l’import AirVPN, la détection de nouveaux serveurs et l’exclusion des serveurs surchargés facilitent la maintenance au quotidien ;
- Companion gère les containers Docker liés à Gluetun : recréation après bascule, pause pendant les tests et mise à jour optionnelle des images ;
- il peut vérifier les trackers BitTorrent, gérer le port forwarding VPN et synchroniser les ports avec qBittorrent ou rTorrent ;
- historique, patterns horaires, notifications Discord/Apprise, API REST, endpoint Prometheus et dashboard Grafana complètent l’outil pour un vrai pilotage homelab.

> **Statut : bêta.** Gluetun Companion est encore en phase de test. Il est développé et éprouvé principalement avec **AirVPN** ; les autres fournisseurs ne sont quasiment pas testés en conditions réelles, même si la mécanique (catalogue, benchmark, bascule, gestion des containers) est strictement identique pour tous. Vos retours sont précieux.

> **État actuel des validations :**
>
> - **100 % fonctionnel avec AirVPN en WireGuard** ;
> - fonctionnement testé en WireGuard avec quelques autres fournisseurs ;
> - retours recherchés concernant les fournisseurs **OpenVPN** ;
> - **ProtonVPN WireGuard + port forwarding NAT-PMP** pris en charge via les profils VPN ; retours encore utiles sur la synchronisation qBittorrent en conditions réelles ;
> - retours recherchés pour les serveurs **Custom WireGuard** et **Custom OpenVPN**.

**Développement assisté par IA :** environ **70 % du code a été réalisé avec l’aide de Claude Code et Codex**, sous direction et validation humaines. Une attention particulière est portée à la sécurité : [chiffrement et protection des secrets](https://github.com/Aerya/Gluetun-Companion/wiki/Sécurité), [workflows automatisés, Dependabot et Trivy](https://github.com/Aerya/Gluetun-Companion/wiki/Workflows-automatisés), limitation de l’accès au socket Docker via [`docker-socket-proxy`](https://github.com/Tecnativa/docker-socket-proxy), tests automatisés et revue des modifications. Cette transparence ne remplace pas les retours en conditions réelles, particulièrement importants pendant la bêta.

**Issues et pull requests bienvenues**, en respectant les formes : pour une [issue](https://github.com/Aerya/Gluetun-Companion/issues), merci d'indiquer la version, le fournisseur VPN, les logs pertinents et les étapes de reproduction ; pour une PR, une description claire du problème résolu et du comportement attendu.

### Nettoyage des conteneurs temporaires

Le nettoyage vérifie un label posé à la création des conteneurs temporaires. Une collision de nom ne supprime plus Companion ni un conteneur tiers, même avec un hostname personnalisé ou absent. Le label est interne : ne l’ajoutez pas aux services permanents. Après une mise à jour, un ancien conteneur temporaire sans label est conservé : si son nom bloque un benchmark ou le catalogue, vérifiez son rôle avant de le supprimer manuellement. Si le nom appartient à un service permanent, renommez ce service pour libérer le nom réservé.

### Sécurité TLS — octobre 2026

Mise à jour des certificats et des composants TLS des images après l’incident eMudhra. Les contrôles couvrent les chaînes compromises, dont les deux cas « No CT », et une connexion HTTPS valide. Une image déjà en cours d’exécution reste inchangée : son remplacement doit être planifié après validation.

[Détails de l’incident](https://emudhra.we-have-a-problem.com/) · [TLS checks](security/emudhra/README.md)

**Vérification des bascules**

Companion compare le serveur demandé avec l’endpoint trouvé dans les journaux et le catalogue Gluetun. Les cibles non vérifiables restent distinctes des succès. Une expiration ou un serveur différent invalide la bascule. Seules les bascules confirmées déclenchent une notification de réussite.

**Ports AirVPN en réseau partagé**

En mode manuel AirVPN, vérifiez FIREWALL_VPN_INPUT_PORTS et le port d’écoute de qBittorrent. La publication Docker et FIREWALL_INPUT_PORTS sont facultatifs. Choisissez Manuel avec publication sur l’hôte pour les contrôler aussi. Le test externe reste distinct.

**Diagnostic de démarrage**

Dans Premiers pas, vérifiez le proxy HTTP, les droits du serveur de contrôle, les profils et le port TCP du sidecar. Un conflit Docker identifié interrompt les tests isolés avant leur lancement. Vérifiez aussi les services de l’hôte avant de choisir un port.

**Exclure les serveurs rouges**

Tous les profils peuvent écarter un serveur dès 50 ms de gigue ou 5 % d’échecs de sonde. Le classement du cycle vérifie aussi la mesure courante. Les rotations et le secours utilisent les moyennes historiques. Sans candidat admissible, aucune cible de remplacement n’est choisie. Les tests par proxy peuvent changer le tunnel pendant la mesure.

**Tests isolés à la demande**

Dans Serveurs, cochez plusieurs serveurs ou choisissez Tester uniquement. Les tests isolés utilisent le sidecar sans secours par proxy. La file accepte 200 serveurs distincts et se vide au redémarrage. Tester et basculer peut modifier le tunnel. Consultez le bilan du cycle sur le tableau de bord et la médiane, l’écart type et le nombre de mesures dans la fiche du serveur.

**Accès local sans connexion**

Dans Paramètres → Maintenance, cochez Désactiver la connexion sur le réseau local et confirmez avec le mot de passe actuel. Les accès locaux directs à cette même adresse donnent alors le contrôle de Companion. Décochez et confirmez pour rétablir la connexion obligatoire.

Option désactivée par défaut. Créez votre compte avant de l’activer. Le protocole, le nom d’hôte et le port doivent correspondre à ceux de l’activation. Les clients directs IPv4 privés, IPv6 ULA et locaux sont admis. Les en-têtes de transfert usuels imposent la connexion. Un proxy ou un NAT peut masquer l’origine réelle des connexions. Réservez cette option aux instances accessibles uniquement depuis un LAN de confiance. La protection CSRF et le jeton Bearer de /api/v1 restent obligatoires pour les requêtes concernées.

**Actions groupées sur les serveurs**

Dans Serveurs, cochez les serveurs à conserver puis inversez la sélection pour retirer les autres en une fois. Vous pouvez aussi activer, désactiver, attribuer un profil VPN ou lancer des tests isolés. La suppression conserve les mesures.

Tout sélectionner inclut les serveurs hors filtre, sauf ceux des pays exclus. Résultats filtrés et Inverser les résultats filtrés portent sur toutes les pages du filtre courant. La sélection suit la pagination. Le compteur précise combien de serveurs sont hors filtre avant confirmation. Les tests isolés utilisent la file de 200 serveurs. Après une suppression, les mesures restent liées au nom du serveur pendant la durée de conservation configurée.

**Historique des bascules**

La surveillance ignore les noms déduits des filtres Gluetun. Dans Bascules, un filtre permet de retrouver les cibles dont l’identité reste à confirmer. L’API /api/v1/switches fournit le champ outcome en complément de success. Les anciennes lignes peuvent avoir une valeur nulle.

## Fonctionnalités

- benchmarks en mode sidecar ou via le proxy HTTP Gluetun ;
- WireGuard et OpenVPN, profils multi-fournisseurs et configurations custom ;
- sélection et bascule automatique selon le débit, la stabilité, l’historique et le profil d’usage ;
- pools de rotation, failover et sélection intelligente pour les gros catalogues ;
- découverte et contrôle des trackers BitTorrent depuis qBittorrent ou rTorrent ;
- port forwarding fournisseur, natif Gluetun ou custom, avec synchronisation client ;
- gestion et recréation des containers Docker liés à Gluetun, y compris dans d’autres stacks Compose ;
- trafic réel du tunnel VPN en direct (débits, volumes, historique horaire, journalier et mensuel) ;
- notifications Discord/Apprise, API REST, Prometheus et Grafana ;
  Les changements de serveur détectés après une recréation externe de Gluetun ou une reconnexion sont également notifiés si « Bascule automatique ou externe » est activé. Le message distingue ces événements des bascules Companion ; la première observation et les bascules déjà enregistrées ne produisent pas de notification supplémentaire.
- support Unraid/DockerMan.

### Privilégier la stabilité

Dans Paramètres, choisissez le profil de bascule. Le profil Équilibré reste actif par défaut. Son curseur à 90 % applique 90 % de la pénalité calculée au débit. Le classement historique tient désormais compte de cette pénalité. La pastille résume tout l’historique, le classement utilise la fenêtre de notation et la bascule évalue les candidats du cycle courant.

- **Stabilité prioritaire** attribue 40 % aux échecs de sonde, 35 % à la gigue, 15 % aux reconnexions involontaires et 10 % au débit descendant.
- **Personnalisé** répartit les poids entre ces quatre critères, le débit montant et la latence. Les poids sont normalisés. Pour ces deux profils, chaque critère atteint la moitié des points à 100 Mbit/s, 50 ms de latence, 15 ms de gigue, 1 % d’échecs ou une reconnexion. Ils remplacent les réglages de pénalité et de mélange des débits.

Ces deux profils acceptent des plafonds inclusifs de gigue et d’échecs. Laissez vide pour désactiver un plafond. Saisissez 0 pour exiger zéro échec. Le sidecar mesure les tentatives de connexion TCP échouées, une approximation des pertes réseau. Une mesure requise absente ou un plafond dépassé écarte le serveur. Sans candidat admissible, le benchmark ne déclenche aucune bascule. Les rotations programmées, le secours d’urgence et les bascules manuelles restent indépendants.

La fenêtre de nouveautés apparaît une fois par navigateur sur le tableau de bord, dans la langue de l’interface. Cliquez sur le mégaphone pour la relire. Si le stockage local est bloqué, utilisez ce bouton pour l’ouvrir manuellement.

### Vérifier les adresses de sortie du VPN

Dans **Paramètres → Connexion VPN → Adresses publiques à vérifier**, choisissez IPv4, IPv6 ou **IPv4 + IPv6** (par défaut). Gardez les deux pour détecter une famille manquante. Sur un VPN exclusivement IPv4, sélectionnez IPv4 pour éviter les requêtes IPv6 inutiles. Le choix concerne les adresses mesurées et affichées en direct et les prochains tests. Il ne force ni le routage, ni la famille des tests de débit et ne modifie pas les données historiques.

Le tableau de bord réutilise l’adresse de la sonde de connexion et conserve le résultat complémentaire jusqu’à 30 secondes. Une adresse indisponible ne signifie pas que le VPN est coupé. Les sondes HTTPS utilisent `api.ipify.org` puis `ipv4.icanhazip.com` pour IPv4, `ipv6.icanhazip.com` puis `api6.ipify.org` pour IPv6. Companion passe toujours par le proxy configuré. Le sidecar utilise le tunnel de test. Chaque réponse est vérifiée avant enregistrement.

Mettez à jour **Companion et son sidecar**. Pour mesurer IPv6 en mode isolé, le profil VPN de test doit prendre en charge IPv6. Le clone privilégie un réseau Docker bridge IPv6 non interne déjà attaché à Gluetun, avec une adresse distincte. Sans réseau compatible ou sans accès à son inspection, le réseau par défaut reste utilisé. Dans ce cas, le test isolé peut manquer d’IPv6 même quand le VPN principal en dispose.

Les adresses disponibles figurent dans le statut, les serveurs, l’historique, les bascules et les notifications. L’API `/api/v1/status` expose `public_ipv4`, `public_ipv6` et `ip_mode` (`ipv4`, `ipv6` ou `dual`). Les valeurs absentes sont nulles.

## Compatibilité

| Élément | Support |
|---|---|
| WireGuard | Oui |
| OpenVPN | Oui |
| AirVPN | Principalement testé |
| ProtonVPN | Supporté, port forwarding NAT-PMP inclus |
| Unraid | Backend DockerMan supporté |

## Démarrage rapide

Gluetun doit exposer son proxy HTTP, et Companion doit pouvoir accéder au socket Docker — de préférence via `docker-socket-proxy` — ainsi qu’au dossier Compose de Gluetun.

```yaml
services:
  socket-proxy:
    image: tecnativa/docker-socket-proxy
    restart: unless-stopped
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock:ro
    environment:
      CONTAINERS: 1
      EVENTS: 1
      IMAGES: 1
      NETWORKS: 1
      VOLUMES: 1
      POST: 1
      DELETE: 1
      EXEC: 1

  gluetun-companion:
    image: ghcr.io/aerya/gluetun-companion:latest
    container_name: gluetun-companion
    restart: unless-stopped
    ports:
      - "8765:8765"
    volumes:
      - /chemin/vers/data:/data
      - /chemin/vers/stack/gluetun:/compose:rw
      - /chemin/vers/stacks:/stacks:ro
    extra_hosts:
      - "host.docker.internal:host-gateway"
    environment:
      - TZ=Europe/Paris
      - SECRET_KEY=remplacer-par-une-chaine-aleatoire
      - GLUETUN_HOST=host.docker.internal
      # Adresse de l’hôte Docker qui expose les ports des sidecars temporaires.
      - SIDECAR_HOST=host.docker.internal
      - GLUETUN_PROXY_PORT=8887
      - GLUETUN_CONTAINER=gluetun
      - COMPOSE_DIR=/compose
      - COMPOSE_STACKS_DIR=/stacks
      - DOCKER_HOST=tcp://socket-proxy:2375
    depends_on:
      - socket-proxy
```

`EVENTS=1` est nécessaire pour détecter immédiatement les redémarrages de Gluetun. Le dossier monté sur `/compose` doit contenir le fichier Compose de la stack Gluetun. Pour recréer aussi les services d’autres projets Compose partageant son réseau, montez la racine de leurs stacks sur `/stacks` et définissez `COMPOSE_STACKS_DIR=/stacks`. Le sous-dossier doit porter le nom du projet Compose (`/stacks/plex` pour le projet `plex`). Companion attend également la fin effective d’une suppression Docker avant de retenter une recréation interrompue.

**Lecture du trafic VPN (`EXEC: 1`).** L’exemple ci-dessus réserve le proxy Docker à Companion et active `EXEC: 1` pour lire les compteurs réseau dans Gluetun. Le trafic réel apparaît dans Dashboard et **Trafic**, sans Grafana, lorsque la collecte est activée. Cette permission sert aussi à lire le catalogue pour identifier exactement le serveur actif et à vérifier `/gluetun/wireguard/wg0.conf`. Sans accès exec autorisé (sur ce proxy ou via `TRAFFIC_DOCKER_HOST`), le monitoring affiche « Mesure indisponible » ; les benchmarks restent utilisables, et certaines informations de connexion sont signalées « non vérifiées ».

Pour une installation existante, ajoutez `EXEC: 1` dans `environment` du service `socket-proxy`, appliquez le projet pour recréer ce proxy, puis enregistrez **Paramètres → Trafic VPN** afin de relancer immédiatement la vérification. Aucun redémarrage de Gluetun n’est nécessaire pour cette modification. Gardez le proxy privé et réservé à Companion : cette permission autorise ses clients à exécuter des commandes dans les conteneurs. Si le proxy est partagé, utilisez un proxy dédié pour `TRAFFIC_DOCKER_HOST`, comme expliqué dans la section « Trafic VPN réel ».

Lorsque `GLUETUN_HOST` est un nom de service Docker, il convient aux requêtes proxy de Companion, mais pas aux sidecars temporaires de benchmark dont le port HTTP est publié sur l’hôte Docker. Définissez `SIDECAR_HOST=host.docker.internal` (en conservant le mapping `host-gateway`) pour interroger ces sidecars. S’il est absent, il reprend `GLUETUN_HOST` afin de conserver la compatibilité.

Le **port API sidecar** des paramètres est le port publié sur l’hôte Docker. Le sidecar écoute toujours sur son port interne `8766` : Companion publie automatiquement `8766/tcp` vers le port configuré, par exemple `8767`. Aucune modification du port interne ni de `catalogue_sidecar_port` n’est nécessaire. Lors d’un benchmark, `8766` est ajouté automatiquement à `FIREWALL_INPUT_PORTS` du clone temporaire, sans modifier le pare-feu du Gluetun de production.

Dans **Paramètres → Planification & Cycle**, vous pouvez soit conserver un intervalle, soit lancer le benchmark à une heure précise tous les X jours. Cette planification calendaire conserve son rythme après le redémarrage de Companion. Avec elle, un redémarrage de Gluetun (mise à jour automatique de l’image, healthcheck…) déclenche seulement un test rapide, sans benchmark complet : les cycles complets ne tournent qu’à l’heure prévue. En mode intervalle, une dérive détectée après un redémarrage lance toujours un benchmark complet, sauf si le cycle automatique est désactivé. L’**Historique** indique l’origine de chaque benchmark (planifié, manuel, API, import ou redémarrage de Gluetun) et permet de filtrer dessus ; les tests enregistrés avant cette version restent classés « Manuel ».

### Control Server Gluetun : accès et authentification

Companion lit l’état du VPN et le port forwardé avec le [Control Server officiel de Gluetun](https://github.com/qdm12/gluetun-wiki/blob/main/setup/advanced/control-server.md). Les routes sont privées par défaut dans les versions récentes de Gluetun : publier le port ne suffit donc pas, il faut aussi choisir une authentification.

La méthode recommandée avec Companion est une clé API :

1. Générez une clé avec `docker run --rm qmcgaw/gluetun genkey`.
2. Ajoutez le port et le rôle au service Gluetun. Le port hôte peut être différent si `8000` est déjà utilisé :

```yaml
services:
  gluetun:
    ports:
      - "8043:8000/tcp"
    environment:
      - HTTP_CONTROL_SERVER_AUTH_DEFAULT_ROLE={"auth":"apikey","apikey":"VOTRE_CLE_API"}
```

3. Dans **Companion → Paramètres → Ports forwardés VPN**, indiquez l’URL accessible depuis le container Companion, par exemple `http://host.docker.internal:8043`, puis saisissez la même clé dans **X-API-Key**.
4. Recréez Gluetun après la modification et vérifiez que Companion affiche son état sans erreur `401` ou `403`.

Dans `8043:8000`, `8000` est le port interne de Gluetun et `8043` le port publié sur l’hôte. Si votre configuration exige d’ajouter le Control Server à `FIREWALL_INPUT_PORTS`, utilisez donc `8000`, jamais `8043`. Vous pouvez laisser le champ URL vide lorsque l’autodétection Docker fonctionne ; avec un port remappé, Portainer ou Synology, renseignez l’URL explicitement. Elle doit être joignable **depuis le container Companion**, pas seulement depuis l’hôte ou votre navigateur.

Diagnostic rapide :

```bash
# Depuis l’hôte Docker — remplacez 8043 par le port hôte choisi
curl -i http://127.0.0.1:8043/v1/portforward

# Depuis le container Gluetun — le port interne reste toujours 8000
docker exec gluetun wget -S -O- http://127.0.0.1:8000/v1/portforward
```

La réponse attendue est `HTTP/1.1 200 OK` avec un contenu tel que `{"port":47987,"ports":[47987]}`. Un `401` ou `403` indique que la clé API n’est pas configurée de la même façon dans Gluetun et Companion.

Sur un LAN réellement maîtrisé uniquement, la forme Compose suivante désactive l’authentification :

```yaml
environment:
  - HTTP_CONTROL_SERVER_AUTH_DEFAULT_ROLE={"auth":"none"}
```

La documentation Gluetun déconseille fortement cette option. N’exposez jamais le Control Server directement sur Internet ; si un accès distant est indispensable, protégez-le avec TLS et un reverse proxy.

Avec ProtonVPN, activez `VPN_PORT_FORWARDING=on` et utilisez une règle **Natif Gluetun** sans port fixe. Gluetun obtient le port dynamique ; Companion le lit puis synchronise qBittorrent. N’ajoutez pas ce port dynamique à `FIREWALL_VPN_INPUT_PORTS`, `FIREWALL_INPUT_PORTS` ou aux mappings Docker.

### WireGuard : configuration pilotée par Companion

Pour permettre à Companion de benchmarker les serveurs puis de sélectionner et basculer automatiquement vers le meilleur d'un fournisseur pris en charge nativement (notamment ProtonVPN), ne montez pas de fichier `wg0.conf` dans `/gluetun/wireguard/wg0.conf`. Gluetun donne priorité à ce fichier et à son endpoint WireGuard, ce qui est incompatible avec les variables `SERVER_*` écrites par Companion. Configurez plutôt le fournisseur et les identifiants WireGuard via un profil VPN dans Companion.

La **clé privée WireGuard** du profil principal est obligatoire pour les bascules de Gluetun. La **clé privée Sidecar** est une seconde identité réservée aux containers de benchmark : elle ne remplace jamais la clé principale.

Un `wg0.conf` reste adapté à une configuration WireGuard custom et figée. Dans ce mode, Companion ne peut ni benchmarker les serveurs en basculant le Gluetun principal, ni appliquer automatiquement le meilleur résultat. Des benchmarks isolés par sidecar restent possibles avec un profil VPN compatible, mais Companion refuse toute bascule gérée afin de ne pas appliquer un override qui arrêterait Gluetun.

```bash
docker compose up -d
```

Ouvrir ensuite [http://localhost:8765](http://localhost:8765). Pour le Compose complet, Unraid, les profils, les trackers, les variables et le dépannage, consulter le [Wiki français](https://github.com/Aerya/Gluetun-Companion/wiki/Accueil).

Lors de la création du premier compte, Companion ouvre automatiquement un **guide de démarrage en trois étapes** : préparer les branchements Compose, choisir entre reprendre la configuration Gluetun actuelle ou importer des serveurs depuis un catalogue, puis lancer un premier benchmark. Le bouton **?** de la barre de navigation permet de rouvrir ce guide à tout moment.

## Applications tierces

- [AirDash](https://github.com/zlimteck/AirDash) — tableau de bord AirVPN natif et non officiel pour iPhone et iPad.

### Observation continue et serveurs admissibles

**Observation continue :** le réveil automatique applique les mêmes exclusions de pays, de types de serveurs et les mêmes seuils AirVPN que le cycle de test. Sans serveur admissible à tester, aucun conteneur catalogue n’est créé. L’observation reprend automatiquement lorsque les filtres ou les données AirVPN permettent à nouveau un test.

### Changement manuel prioritaire

Depuis **Serveurs**, une demande de changement est enregistrée immédiatement, même pendant un benchmark planifié ou une observation continue. Companion demande l’arrêt du test, attend son nettoyage, puis change le serveur et reconnecte les applications sous le même verrou. Le suivi sur la page indique l’attente, la bascule, la reconnexion ou l’échec ; un second clic ne remplace pas la demande en cours.

Les tâches automatiques déjà en attente cèdent la priorité. Si le verrou reste occupé pendant dix minutes, la demande échoue explicitement sans forcer son déverrouillage. Après un redémarrage de Companion, une demande interrompue est signalée et n’est pas rejouée automatiquement : vérifiez le serveur actif avant de réessayer. Le fonctionnement automatique reprend ensuite selon les réglages existants.

### Trafic VPN réel

Le bloc **Trafic VPN en direct** du tableau de bord et la page **Trafic** affichent ce qui passe réellement dans le tunnel du Gluetun principal : débits descendant et montant, volumes reçus et envoyés (dernière heure, jour, mois, cumul), serveur, fournisseur, protocole et interface. L’historique couvre le temps réel, 1 h, 24 h, 7 j, 30 j et les mois. Ces mesures sont distinctes des benchmarks.

**Méthode.** Companion lit `/proc/net/dev` dans Gluetun via `docker exec cat` (lecture seule, sans shell ni privilège). L’interface est `VPN_INTERFACE` si elle est définie, sinon `tun0`, puis `wg0`. Les conteneurs en `network_mode: service:gluetun` partagent ce tunnel : leur trafic est compté une fois, au total par défaut. Seul le contenu des compteurs réseau est lu, jamais celui des communications.

**Détail facultatif par application (eBPF)**

Pour identifier les conteneurs qui téléchargent et envoient des données via le VPN, ouvrez **Paramètres → Trafic VPN** et activez le suivi puis le détail par conteneur. Le détail est désactivé par défaut. Le collecteur est intégré à Companion. Il ne nécessite aucun autre conteneur ni port.

Avant l’activation, ajoutez ces éléments au service Companion existant dans Compose, en conservant ses autres volumes et permissions. Recréez uniquement Companion.

```yaml
    cap_add: [BPF, NET_ADMIN]
    volumes:
      - /sys/fs/cgroup:/host-cgroup:ro
```

Ces droits supplémentaires s’appliquent au conteneur entier, même lorsque la case est décochée. Pour les retirer, supprimez ces ajouts puis recréez Companion. Ne passez pas en mode privilégié. L’hôte doit être le même que celui de Gluetun, avec cgroups v2, les liens eBPF de type cgroup et les chemins Docker standard (systemd ou cgroupfs, 128 conteneurs maximum). Le client Docker du suivi doit aussi pouvoir lister les conteneurs. Le proxy dédié limité aux opérations sur Gluetun décrit ci-dessous ne le permet pas. En cas d’incompatibilité, les totaux du tunnel continuent à fonctionner.

Dans **Trafic**, choisissez une période pour afficher les volumes estimés par nom de conteneur et par transport (TCP, UDP, autres). Les conteneurs partageant directement le réseau de Gluetun sont détectés toutes les 30 secondes. Le total Gluetun inclut ses clients proxy. Le trafic transféré par une passerelle, les périodes sans collecte et les différences de comptage peuvent apparaître en volume non attribué ou en excédent. Les totaux de l’interface restent la référence. Aucun domaine, adresse de destination ou contenu des paquets n’est enregistré.

Désactiver l’option arrête la collecte et masque le détail. Les volumes déjà mesurés restent en base par minute (48 h), par jour (rétention configurée) et par mois. La remise à zéro du trafic efface aussi ce détail.

**Clients du proxy HTTP et passerelles**

Dans **Paramètres → Trafic VPN**, activez le détail par conteneur puis **Identifier les clients du proxy HTTP et les applications derrière une passerelle**. Cette seconde option est désactivée par défaut. Elle réutilise le même conteneur, les mêmes permissions et la même rétention.

- **Proxy HTTP de Gluetun** — Companion détecte le port interne et les adresses Docker non ambiguës sur les réseaux communs. Le tableau des clients mesure les échanges TCP avec le proxy, en-têtes et échanges locaux compris. Ces chiffres ne sont jamais ajoutés au total VPN. Les clients non identifiés restent inclus dans Gluetun.
- **Passerelle** — Companion lit les compteurs IPv4 existants avec `iptables -nvxL HYDRA_GATEWAY` dans Gluetun. Pour une autre chaîne compatible, définissez `TRAFFIC_GATEWAY_CHAIN` sur Companion. Seules les règles `ACCEPT` avec deux interfaces explicites, dont celle du VPN, et une adresse Docker individuelle identifiable sont prises en compte. Les règles tous protocoles apparaissent sous "Mixte". Aucune règle n’est créée, modifiée ou remise à zéro. Une chaîne absente ou inaccessible laisse la ventilation du proxy disponible.

Si Docker masque la source ou si un client est externe, ajoutez des associations dans les paramètres, une par ligne. Voici un exemple fictif.

```text
Bureau=192.168.1.25
@downloader=192.168.1.10:8888
```

La première ligne nomme une machine par son adresse source. Plusieurs applications sur cette machine restent regroupées. La seconde mesure directement dans le conteneur local `downloader`, avant traduction d’adresse, uniquement vers l’IP et le port publié du proxy indiqués. Utilisez le nom exact du conteneur, jusqu’à 32 clients locaux, et des crochets pour IPv6 avec port. Vérifiez le port publié et l’adresse du serveur. L’association explicite remplace la détection automatique pour ce conteneur.

Seuls les noms et compteurs figurent dans l’historique. Les associations saisies sont conservées dans les paramètres. Effacez le champ et enregistrez pour les supprimer. La désactivation masque le détail étendu sans supprimer son historique.

**Fiabilité.** Une reconnexion, un changement de serveur ou un redémarrage de Gluetun remet les compteurs de l’interface à zéro : Companion le détecte, sans pic ni débit négatif. Les volumes sont persistés et survivent aux redémarrages de Companion. Aucun historique n’est inventé avant l’activation. Après une interruption de la collecte, le volume manquant est réparti uniformément sur la période, sans débit instantané. Les sondes de Companion qui passent par le proxy HTTP de Gluetun sont elles aussi comptées.

**État du tunnel.** La présence de `tun0`/`wg0` ne prouve pas que le VPN fonctionne. « Tunnel connecté » n’est donc affiché que si le healthcheck Docker de Gluetun, qui teste une connexion à travers le tunnel, est `healthy`. Sinon : « Interface présente, VPN en échec » (`unhealthy`) ou « Interface présente » (healthcheck absent ou en cours). Les compteurs restent mesurés dans tous les cas. Prometheus distingue `gluetun_companion_vpn_tunnel_up` (interface présente) de `gluetun_companion_vpn_tunnel_healthy` (healthcheck).

**Autorisations Docker.** La lecture passe par `docker exec`. Avec le socket monté directement (Unraid, Synology), rien n’est à configurer. Avec `docker-socket-proxy`, l’exec est refusé par défaut et la page affiche « Mesure indisponible » sans valeur trompeuse. Tant que le refus dure, Companion ne crée aucun exec ; il revérifie toutes les 5 minutes et immédiatement à l’enregistrement des réglages, sans redémarrage. Deux options :

- **Proxy dédié** (`wollomatic/socket-proxy`), déclaré avec `TRAFFIC_DOCKER_HOST=tcp://traffic-proxy:2375` dans Companion. Il n’accepte que Companion (`-allowfrom`) et n’autorise que l’inspection de Gluetun, l’exec dans Gluetun (ciblé par son nom) et le démarrage d’un exec. Le proxy principal garde `EXEC=0`. Remplacez `gluetun` par la valeur de `GLUETUN_CONTAINER` :

```yaml
  traffic-proxy:
    image: wollomatic/socket-proxy:1
    restart: unless-stopped
    # L'image tourne en 65534 : ajoutez le GID du groupe docker de l'hôte
    # (getent group docker | cut -d: -f3), sinon le socket est illisible.
    user: "65534:998"
    read_only: true
    cap_drop: [ALL]
    security_opt: [no-new-privileges:true]
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock:ro
    command:
      - '-listenip=0.0.0.0'
      - '-allowfrom=gluetun-companion'
      - '-allowGET=((/v1\..{1,2})?/version|/v1\..{1,2}/containers/gluetun/json)'
      - '-allowPOST=/v1\..{1,2}/(containers/gluetun/exec|exec/[0-9a-f]{64}/start)'
```

- **`EXEC: 1` sur le proxy principal** : plus simple, mais tous les clients de ce proxy peuvent alors démarrer des commandes dans n’importe quel conteneur. **Si Companion est le seul client de ce proxy, c’est l’option à privilégier** : le risque est comparable à celui du proxy dédié (voir ci-dessous), avec un conteneur de moins. Elle permet aussi de nommer exactement le serveur actif et de vérifier `wg0.conf`.

**Ce que le proxy dédié protège, et ce qu’il ne protège pas.** Testé avec Companion, il refuse l’exec dans les autres conteneurs (y compris via `..`, `%2F`, `//` ou un identifiant), la création, l’arrêt et la liste des conteneurs, ainsi que toute requête d’un autre conteneur. En revanche :
- toute commande peut être lancée dans Gluetun, pas seulement `cat` ;
- un exec créé ailleurs peut être démarré si son identifiant est connu. Or `docker-socket-proxy` avec `CONTAINERS=1` et `POST=1` autorise la *création* d’un exec dans n’importe quel conteneur : en combinant les deux proxys, Companion peut donc exécuter une commande ailleurs que dans Gluetun.

Le proxy dédié n’ajoute donc aucune autorisation pour les *autres* clients du proxy principal, mais ne confine pas Companion lui-même. Ce n’est pas un recul : `CONTAINERS=1` et `POST=1`, déjà requis par les benchmarks et la recréation des conteneurs, permettent de créer un conteneur avec n’importe quelle configuration, ce qui équivaut déjà à un accès root sur l’hôte.

**Réglages** (**Paramètres → Trafic VPN**) : activation, fréquence de collecte (3 à 60 s, 5 s par défaut), conservation du détail horaire (90 j par défaut) et journalier (730 j par défaut ; 0 = illimité), unités, et réinitialisation confirmée des statistiques, sans effet sur le VPN. Les totaux mensuels sont toujours conservés.

**Prometheus.** `/metrics` expose `gluetun_companion_vpn_traffic_received_bytes_total` et `gluetun_companion_vpn_traffic_sent_bytes_total` (compteurs), les débits courants `..._receive_bytes_per_second` et `..._transmit_bytes_per_second`, `gluetun_companion_vpn_tunnel_up`, `gluetun_companion_vpn_tunnel_healthy` et `gluetun_companion_vpn_traffic_monitoring_available{status}`. Le dashboard Grafana fourni comprend une section « Trafic VPN réel ». L’API REST propose `GET /api/v1/traffic` (et `?range=24h`, `7d`, `30d`, `months`…).

### Premier test et diagnostic des sidecars

Le **Guide de démarrage** (bouton `?`) vérifie le conteneur Gluetun détecté,
la présence d’un profil VPN et le premier benchmark sidecar réussi. Il permet
l’import explicite du profil actif, l’enregistrement de l’adresse de l’hôte Docker
et le lancement d’un test sur un seul serveur. Les instructions et paramètres
avancés sont repliés jusqu’à une première réussite ; ils restent ouvrables à tout
moment. Le test utilise les profils et options sidecar existants ; pour WireGuard,
configurez une seconde identité ou autorisez explicitement la réutilisation du profil.

Companion crée automatiquement `gluetun-companion-test` et
`gluetun-companion-sidecar`, puis les supprime après le test. **Ne les ajoutez pas
comme services permanents dans votre Compose.** Le port API du sidecar est publié
sur l’hôte Docker. Si `GLUETUN_HOST=gluetun-test` désigne votre Gluetun existant,
il ne convient pas nécessairement au sidecar. Sur Synology, utilisez par exemple :

```yaml
services:
  gluetun-companion:
    environment:
      - GLUETUN_HOST=gluetun-test
      - SIDECAR_HOST=192.168.1.20  # à remplacer par l’IP LAN de votre NAS
```

Appliquez le projet pour recréer Companion après un changement d’environnement.
L’adresse enregistrée dans le guide prime sur `SIDECAR_HOST`, puis sur le repli
historique `GLUETUN_HOST`. Elle prend effet au prochain test sans recréation ;
indiquez un nom d’hôte ou une IP, sans `http://`, port ni identifiants. Le port
reste réglable dans les paramètres sidecar. L’adresse n’est validée en connexion
que pendant le test, depuis Companion.

Les échecs distinguent désormais une **API inaccessible**, une **erreur HTTP**,
une **réponse invalide** et un **VPN pas encore prêt**. Le diagnostic indique
l’endpoint interrogé et les points à contrôler, sans corps de réponse ni jeton
sidecar. Dans Dashboard et Historique, cliquez sur **Échec — voir le détail** :
le texte est consultable au clavier et sur mobile, et copiable (ou sélectionnable
si le navigateur refuse le presse-papiers).

Après nettoyage, le délai de fermeture des sessions VPN est affiché avec le temps
restant. L’arrêt du benchmark et une bascule manuelle interrompent cette attente ;
le délai configuré n’est pas supprimé pour les tests qui se poursuivent.

**Versions réellement utilisées.** Le guide affiche l’ID d’image Docker, les
digests disponibles et les métadonnées OCI de version/révision des conteneurs
présents. Le sidecar apparaît pendant son exécution seulement : rafraîchissez le
guide pendant un test. Une métadonnée absente reste affichée comme absente ;
le tag `latest` ne prouve pas que l’image locale est à jour.

**Trafic VPN sans Grafana.** Dashboard et la page **Trafic** présentent les débits
et volumes réels, indépendamment des benchmarks. Si Docker refuse la lecture,
ajoutez `EXEC: 1` dans `environment` du service `socket-proxy` réservé à Companion,
appliquez le projet pour recréer ce proxy, puis enregistrez **Paramètres → Trafic
VPN** pour relancer immédiatement la vérification. Cette permission permet des
commandes dans les conteneurs via ce proxy : gardez-le privé. Pour un proxy partagé,
consultez plus haut l’option `TRAFFIC_DOCKER_HOST` avec proxy dédié. La collecte doit
être activée ; l’historique commence à sa mise en fonctionnement.

Le test du guide reste isolé : il ne bascule pas le Gluetun principal après réussite
et ne déclenche pas le repli proxy en cas d’échec. Les tests de la page Serveurs
conservent leur comportement habituel.

### Sortie VPN non confirmée malgré du trafic sur wg1

Le tableau de bord teste la sortie HTTPS via le proxy HTTP de Gluetun. La page Trafic lit les compteurs réseau et le healthcheck Docker séparément. Si le test échoue, vérifiez que le proxy HTTP est actif, que `GLUETUN_HOST` et `GLUETUN_PROXY_PORT` sont accessibles depuis Companion et que les identifiants concordent (407). Une cible de test indisponible peut aussi expliquer cet état. Les protections de bascule restent actives. Les valeurs historiques `stopped` et `vpn_connected=false` signalent une sortie non confirmée.
