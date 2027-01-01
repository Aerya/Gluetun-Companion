# Trafic VPN

## Lire le tableau et les graphiques

Le total du tunnel est la référence. Chaque ligne affiche le **Total** de l’application et ses protocoles. La flèche turquoise ↓ indique les octets reçus et la flèche orange ↑ les octets envoyés.

| Libellé | Signification |
| --- | --- |
| TCP et UDP | Protocoles de transport identifiés |
| Non classé | Ancien libellé "Autre". Le collecteur n’a pas identifié TCP ou UDP. Impossible d’en déduire une application ou un protocole précis. |
| Mixte | Un compteur de passerelle ne distingue pas les protocoles. |
| Non attribué ou excédent | Écart entre les mesures par application et celles de l’interface VPN. |

Survolez un point pour lire les débits ou une barre pour lire les volumes de cet intervalle. L’infobulle affiche jusqu’à sept entrées par volume, puis le nombre restant. Les lignes "proxy" et "relais" détaillent le trafic déjà inclus dans Gluetun. Ne les additionnez pas aux volumes du tunnel. Les intervalles sans collecte détaillée ne peuvent pas être reconstitués.

![Trafic sur 24 heures](images/traffic-fr.png)

## Deux applications sur une même machine

Le relais HTTP intégré est **désactivé par défaut**. Il fonctionne sans eBPF, sans SSH et sans installation sur les clients. Chaque application doit accepter un proxy HTTP, y compris pour HTTPS via CONNECT. Les flux UDP, SOCKS et les connexions qui ignorent le proxy ne passent pas par ce relais.

1. Vérifiez le proxy HTTP de Gluetun et les ports libres et réservés. Ajoutez les lignes suivantes aux listes existantes du service Companion. Remplacez les adresses d’exemple. Ici, l’hôte Companion est `192.168.1.10` et les deux clients autorisés sont `192.168.1.25` et `192.168.1.26`.

```yaml
services:
  gluetun-companion:
    ports:
      - "192.168.1.10:18941:18941/tcp"
      - "192.168.1.10:18942:18942/tcp"
    environment:
      - TRAFFIC_RELAY_ALLOW=192.168.1.25,192.168.1.26
```

2. Recréez uniquement Companion. Dans **Paramètres → Trafic VPN**, activez le suivi puis le relais. Enregistrez une ligne par application.

```text
Browser=18941
Music=18942
```

3. Dans les réglages de proxy HTTP de chaque application, indiquez l’hôte Companion et son port dédié. Dans cet exemple, Browser utilise 18941 et Music 18942. Conservez les identifiants du proxy Gluetun si celui-ci en exige.
4. Dans **Trafic**, vérifiez "En écoute", puis faites un transfert depuis chaque application. Ce statut confirme l’ouverture des ports. Un transfert réussi vérifie aussi le proxy amont.

![Réglages du relais](images/relay-fr.png)

**Limites et sécurité**

- Le nom correspond au port choisi. Deux clients qui utilisent le même port sont regroupés. Le relais ne vérifie pas l’identité du processus. Renommer une application crée une nouvelle ligne d’historique.
- Configurez 1 à 32 noms uniques de 40 caractères maximum et des ports distincts de 1024 à 65535. Évitez 8765, 8766 et le port amont. Le relais accepte jusqu’à 128 connexions simultanées.
- Restreignez les ports au LAN de confiance et au pare-feu. La liste obligatoire accepte des IPv4 privées ou des réseaux CIDR privés séparés par des virgules. Si Docker masque les sources, vérifiez l’adresse réellement visible. Autoriser une passerelle peut autoriser tous ses clients. Ne publiez jamais ces ports sur Internet.
- La seule sortie est `GLUETUN_HOST` sur `GLUETUN_PROXY_PORT`. Aucun accès direct de secours. Les échanges TCP incluent les en-têtes et les tentatives infructueuses. Le relais ne déchiffre pas TLS et ne journalise ni destinations ni contenu.
- Changer les ports ou désactiver le relais ou le suivi interrompt les connexions relayées. Pour revenir en arrière, rétablissez d’abord le proxy Gluetun dans les applications, puis désactivez le relais et retirez ses ports et sa liste d’autorisation de Compose.

## Collecte du tunnel et des conteneurs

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

Dans **Trafic**, choisissez une période pour afficher les volumes estimés par nom de conteneur et par transport (TCP, UDP, non classé). Les conteneurs partageant directement le réseau de Gluetun sont détectés toutes les 30 secondes. Le total Gluetun inclut ses clients proxy. Le trafic transféré par une passerelle, les périodes sans collecte et les différences de comptage peuvent apparaître en volume non attribué ou en excédent. Les totaux de l’interface restent la référence. Aucun domaine, adresse de destination ou contenu des paquets n’est enregistré.

Désactiver l’option arrête la collecte et masque le détail. Les volumes déjà mesurés restent en base par minute (48 h), par heure (rétention configurée), par jour (rétention configurée) et par mois. La remise à zéro du trafic efface aussi ce détail.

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

**État du tunnel.** La présence de `tun0`/`wg0` ne prouve pas que le VPN fonctionne. "Tunnel connecté" n’est donc affiché que si le healthcheck Docker de Gluetun, qui teste une connexion à travers le tunnel, est `healthy`. Sinon : "Interface présente, VPN en échec" (`unhealthy`) ou "Interface présente" (healthcheck absent ou en cours). Les compteurs restent mesurés dans tous les cas. Prometheus distingue `gluetun_companion_vpn_tunnel_up` (interface présente) de `gluetun_companion_vpn_tunnel_healthy` (healthcheck).

**Autorisations Docker.** La lecture passe par `docker exec`. Avec le socket monté directement (Unraid, Synology), rien n’est à configurer. Avec `docker-socket-proxy`, l’exec est refusé par défaut et la page affiche "Mesure indisponible" sans valeur trompeuse. Tant que le refus dure, Companion ne crée aucun exec ; il revérifie toutes les 5 minutes et immédiatement à l’enregistrement des réglages, sans redémarrage. Deux options :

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

**Prometheus.** `/metrics` expose `gluetun_companion_vpn_traffic_received_bytes_total` et `gluetun_companion_vpn_traffic_sent_bytes_total` (compteurs), les débits courants `..._receive_bytes_per_second` et `..._transmit_bytes_per_second`, `gluetun_companion_vpn_tunnel_up`, `gluetun_companion_vpn_tunnel_healthy` et `gluetun_companion_vpn_traffic_monitoring_available{status}`. Le dashboard Grafana fourni comprend une section "Trafic VPN réel". L’API REST propose `GET /api/v1/traffic` (et `?range=24h`, `7d`, `30d`, `months`…).

## Latence du tunnel

La mesure est désactivée par défaut. Dans **Paramètres → Trafic VPN**, activez-la et choisissez une cible publique (`1.1.1.1` par défaut). Companion exécute `ping` dans Gluetun grâce à la même permission Docker `EXEC` que les compteurs. Aucun port ni conteneur supplémentaire. Les sondes continuent même quand la page est fermée, à raison d’une par seconde.

La latence correspond à l’aller-retour jusqu’à la cible. Sur la dernière minute, la gigue mesure la variation absolue moyenne entre deux réponses successives. Les pertes indiquent la part des sondes restées sans réponse pendant deux secondes. Une cible qui filtre les pings peut donc signaler 100 % de pertes même si le VPN fonctionne. Quand Docker est inaccessible ou Gluetun arrêté, la période reste vide.

Sur **Trafic**, consultez les cinq dernières minutes en direct ou un historique de 1 h, 24 h, 7 jours ou 30 jours. Les données sont agrégées par minute et par cible, puis purgées après 31 jours. Changer de cible affiche son propre historique.

L’API REST protégée par jeton expose `GET /api/v1/latency` et accepte `?range=1h|24h|7d|30d`. Prometheus expose `gluetun_companion_vpn_latency_milliseconds`, `gluetun_companion_vpn_jitter_milliseconds` et `gluetun_companion_vpn_packet_loss_percent` sur `/metrics`, avec la cible dans le label `target`.
