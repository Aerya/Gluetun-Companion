# Gluetun Companion

[Français](README.md) · [English](README.en.md) · [Wiki](https://github.com/Aerya/Gluetun-Companion/wiki/Accueil) · [Docker Compose](docker-compose.yml) · [Guide détaillé](docs/Guide.md)

[![Build](https://github.com/Aerya/Gluetun-Companion/actions/workflows/docker-publish.yml/badge.svg?branch=main)](https://github.com/Aerya/Gluetun-Companion/actions/workflows/docker-publish.yml)
[![Docker](https://img.shields.io/badge/Docker-ready-2496ED?logo=docker&logoColor=white)](https://github.com/Aerya/Gluetun-Companion/pkgs/container/gluetun-companion)

Pilotez [Gluetun](https://github.com/qdm12/gluetun) depuis une interface web. Comparez les serveurs VPN, choisissez une sortie WireGuard ou OpenVPN et suivez le débit réel du tunnel.

![Trafic en direct avec les applications au survol](docs/images/live-fr.png)

## Démarrage rapide

1. Vérifiez que Gluetun fonctionne et que son proxy HTTP est accessible depuis Companion.
2. Adaptez [docker-compose.yml](docker-compose.yml) à votre installation. Renseignez le nom du conteneur Gluetun, le port du proxy, les chemins des volumes et une clé durable générée avec `openssl rand -hex 32`.
3. Déployez la stack Companion, ouvrez le port Web **8765** sur votre réseau de confiance et créez votre compte. Dans **Premiers pas**, vérifiez les accès avant de lancer un test.

Gardez le proxy Docker sur un réseau privé réservé à Companion. L’exemple active `EXEC` pour lire les compteurs dans Gluetun. Cette permission permet aussi d’exécuter des commandes. Réservez le port hôte des tests temporaires (8766 par défaut).

[Installation pas à pas](https://github.com/Aerya/Gluetun-Companion/wiki/Démarrage-rapide) · [Compatibilité](https://github.com/Aerya/Gluetun-Companion/wiki/Compatibilité) · [Sécurité](https://github.com/Aerya/Gluetun-Companion/wiki/Sécurité) · [Unraid](templates/unraid/README.md)

## Que fait Companion ?

| Besoin | Où aller |
| --- | --- |
| Comparer le débit, la latence et la stabilité | Serveurs et historique des tests |
| Automatiser les bascules ou alterner les sorties | Profils, pools de rotation et planification |
| Comprendre le DL et l’UP | Trafic, du temps réel aux volumes mensuels |
| Suivre le service à distance | API, Prometheus, Grafana et notifications |

## Reprise des benchmarks après une mise à jour

Si Companion redémarre après la sélection des serveurs, il reprend automatiquement le benchmark complet dans l’ordre prévu. Avec 22 mesures enregistrées sur 50, la prochaine mesure porte sur le serveur 23. Le classement final tient compte des résultats déjà obtenus.

Conservez le volume `/data` lors de la mise à jour. Si une mesure a été interrompue avant son enregistrement, Companion la recommence. Il ignore les serveurs devenus inéligibles et ne relance ni les benchmarks arrêtés volontairement, ni les anciens cycles sans sauvegarde de progression. Le benchmark rapide et l’observation continue gardent leur fonctionnement habituel.

## Comment vérifier la qualité du tunnel ?

Dans **Paramètres → Trafic VPN**, activez la mesure de latence et choisissez une cible publique qui répond au ping (`1.1.1.1` par défaut). **Trafic** affiche la latence, la gigue et les pertes de paquets en direct et sur 1 h, 24 h, 7 jours ou 30 jours. Chaque série de 30 pings libère sa connexion à Docker dès sa fin, même si vous désactivez la mesure en cours de route. [Fonctionnement et permissions](docs/Trafic-VPN.md#latence-du-tunnel).

Depuis le tableau de bord, lancez **Benchmark rapide** pour mesurer la réception et l’envoi sans changer de serveur, même avec `VPN_SERVICE_PROVIDER=custom` et un fichier `wg0.conf`. Le résultat en réception reste disponible si l’envoi échoue. Pour les téléchargements Cloudflare, Companion demande 25 Mo à la fois et passe à 10 Mo en cas de refus HTTP 403.

Merci à [CrispCrew](https://github.com/CrispCrew/Gluetun-Companion) pour le suivi du tunnel, la prise en charge des profils personnalisés, la mesure de l’envoi et le fractionnement des téléchargements Cloudflare.

## Quelle application utilise le VPN ?

Dans **Paramètres → Trafic VPN**, choisissez le niveau de détail. Les options sont indépendantes du total du tunnel.

- **Conteneurs locaux** — eBPF distingue les applications et les transports TCP et UDP sur les hôtes compatibles.
- **Proxy et passerelles** — le détail étendu exploite les sources visibles et les compteurs existants, notamment avec Hydranos.
- **Applications distantes** — le relais intégré, désactivé par défaut, associe un port de proxy HTTP à chaque application. Aucun agent, accès SSH ou conteneur supplémentaire. Chaque application doit utiliser le port qui lui est attribué.

[Configurer les ports et lire les compteurs](docs/Trafic-VPN.md) · [Vue mobile](docs/images/mobile-fr.png)

![Totaux, protocoles et applications par intervalle](docs/images/traffic-fr.png)

*Captures réalisées avec des données de démonstration.*

## Projet

Version bêta, principalement testée avec AirVPN et WireGuard. Les retours sur OpenVPN et les profils personnalisés sont bienvenus. Le guide détaille les validations, les contributions et le développement assisté par IA.

[Présentation illustrée](https://upandclear.org/2026/06/16/gluetun-companion-interface-web-pour-piloter-automatiquement-vos-serveurs-vpn-wireguard-et-openvpn-dans-gluetun/) · [Issues](https://github.com/Aerya/Gluetun-Companion/issues) · [AirVPN (lien affilié)](https://airvpn.org/?referred_by=483746) · [Licence](LICENSE)
