// Stream321 - architecture CIBLE (to-be), modèle C4 au format c4izer.
//
// Légende des tags :
//   Nouveau  : conteneur qui n'existe pas encore dans le code (Bus de messages) ;
//              bordure orange épaisse, pour voir l'écart avec l'as-is.
//   Async    : relation asynchrone via le bus (AMQP) ; trait pointillé violet, la couleur du MOM.
//   Broker   : le MOM (RabbitMQ), forme Pipe (file de messages).
//   Database : base de données, forme Cylinder. Storage : stockage de fichiers, forme Folder.
//   WebApp   : application exécutée dans le navigateur, forme WebBrowser.
//   Gateway  : la passerelle API, forme Hexagon.
//   Evenements : conteneurs reliés au bus ; la vue filtrée tobe-c2-mom garde
//              ces conteneurs et les relations Async (flux MOM seul).
//   Cache    : le cache Redis de la passerelle, forme Cylinder, fond rouge.
//   Observability : nœuds du namespace observability (métriques, journaux et
//              traces) ; fond gris ardoise. Index : index de recherche
//              (Elasticsearch), forme Cylinder.
//   NonImplemente : élément de la cible que le projet ne réalise pas (décision
//              du PO, 8 décembre 2026) : Redis, Logstash, Elasticsearch, Tempo
//              et les flux qui les touchent. Fond gris clair, bordure grise ;
//              le mot « Non implémenté » ouvre aussi leur description. Grafana,
//              lui, est réalisé : il n'a pas ce tag ; ses alertes, sans nœud
//              propre, sont marquées non implémentées dans sa description.
// Aucune relation ne va d'un microservice à un autre : les services ne parlent
// qu'à la passerelle (qui les appelle), à leur propre stockage et au bus.
// Chaque stockage a un seul service propriétaire (une base par microservice) :
// Base Auth -> Auth, Base Catalog -> Catalog, Stockage vidéo -> Média,
// Cache -> Passerelle.
// Vue tobe-c2 : chaque microservice et son stockage sont dans un même groupe
// (Auth, Catalog, Média), comme dans le cours 01 : données, logique et API
// appartiennent au même service.
// Vue tobe-k8s : même regroupement, par un nœud « Microservice » autour du
// Deployment et de son stockage. Ce nœud est logique : ce n'est pas un objet
// Kubernetes.
// Mise en ligne = SAGA par chorégraphie : Média réencode la vidéo en HLS puis
// publie video.uploaded, Catalog publie video.published (ou video.rejected, et
// Média supprime le dossier HLS).
//
// Cache, journaux et métriques (règles : docs/ARCHITECTURE.md) :
//   Redis    : cache de la passerelle, son seul propriétaire (R4), partagé par
//              ses réplicas. Lectures publiques du catalogue seulement. NON
//              IMPLÉMENTÉ.
//   Journaux : la passerelle et les services les publient sur le bus (exchange
//              stream321.logs) ; Logstash consomme la file et indexe dans
//              Elasticsearch. NON IMPLÉMENTÉ : en réalité, les journaux restent
//              sur la sortie standard des pods.
//
// Vue tobe-k8s seulement : Traefik et la pile d'observabilité sont des outils
// de la plateforme, pas des conteneurs C4 de Stream321 (comme Kubernetes). Ce
// sont des nœuds de déploiement, absents des vues C1 et C2.
//   Traefik  : proxy inverse et répartiteur de charge. Son Service
//              LoadBalancer est la seule entrée externe ; tous les autres
//              Services restent ClusterIP. La passerelle garde les tâches
//              applicatives (JWT, routage /api/v2 ; cours 01, p.14).
//   Métriques : Prometheus découvre les pods par l'API Kubernetes et interroge
//              /metrics de chacun, microservices compris. Comme les sondes
//              /health, c'est un appel de l'infrastructure, pas d'un
//              microservice vers un autre (R2). Seules les collectes de
//              Traefik, de la passerelle et de RabbitMQ sont tracées : celles
//              des services croiseraient les autres lignes.
//   Traces   : la passerelle et les services envoient leurs traces distribuées
//              à Tempo avec OpenTelemetry (OTLP), sans Collector (cours 09,
//              p.31). NON IMPLÉMENTÉ. Seul l'envoi de la passerelle est tracé :
//              ceux des services croiseraient les autres lignes, comme pour
//              les métriques.
//   Grafana  : lit Prometheus (réalisé), Elasticsearch et Tempo (non
//              implémentés) ; pas de Kibana. Alertes sur seuils des métriques
//              Prometheus, avec notification : NON IMPLÉMENTÉ, sans nœud
//              propre. Accès interne (port-forward), non exposé par Traefik.
//
// Vérifier et générer les diagrammes (depuis la racine du dépôt) :
//   c4izer-cli validate docs/architecture/to-be/workspace.dsl
//   c4izer-cli lint docs/architecture/to-be/workspace.dsl
//   c4izer-cli render docs/architecture/to-be/workspace.dsl -o docs/architecture/to-be/diagrams

workspace "Stream321 - architecture cible" "Cible : microservices derrière une passerelle /api/v2, un stockage privé par service, échanges asynchrones par RabbitMQ, déploiement Kubernetes." {

    model {
        visitor = person "Visiteur" "Personne anonyme : parcourt, recherche et regarde des vidéos sans compte."
        member = person "Utilisateur inscrit" "Se connecte et gère ses vidéos favorites."
        creator = person "Créateur" "Compte lié à une chaîne (channel_id) ; téléverse des vidéos."

        stream321 = softwareSystem "Stream321" "Plateforme de streaming vidéo : catalogue, lecture, favoris et mise en ligne de vidéos." {
            spa = container "Application web" "Accueil, recherche, lecteur, connexion, favoris, upload." "React, TypeScript, servie par nginx" "WebApp"
            gateway = container "API Gateway" "Point d'entrée unique : route /api/v2 vers Auth, Catalog et Média (JWT validé, corps relayés en flux)." "Python 3.12, FastAPI, httpx, PyJWT" "Gateway"
            group "Auth" {
                auth = container "Service Auth" "Compte, JWT et autres sécurité, favoris, etc." "Python 3.12, FastAPI, SQLAlchemy, PyJWT EdDSA, aio-pika" "Service,Evenements"
                authDb = container "Base Auth" "Tables users, favorites et video_refs (copie alimentée par les événements)." "MariaDB 11" "Database"
            }
            group "Catalog" {
                catalog = container "Service Catalog" "Métadonnées, recherche et miniatures ; valide les vidéos." "Python 3.12, FastAPI, SQLAlchemy, aio-pika" "Service,Evenements"
                catalogDb = container "Base Catalog" "Stockages des vidéos, minatures et tags." "MariaDB 11" "Database"
            }
            group "Média" {
                media = container "Service Média" "Gère l'upload, le réencodag en HLS 360p et 720p, publie et gère le flux HLS." "Python 3.12, FastAPI, ffmpeg, aio-pika" "Service,Evenements"
                videoStore = container "Stockage vidéo" "Dossiers HLS (playlists et segments), privés au Service Média (partagés seulement entre ses réplicas)." "Volume privé (PVC)" "Storage"
            }
            broker = container "MOM" "Le bus de messages" "RabbitMQ 3 (AMQP 0-9-1)" "Broker,Nouveau,Evenements"
            cache = container "Cache de la passerelle" "Copies à durée courte (TTL) des lectures publiques du catalogue." "Redis 7" "Nouveau,Cache,NonImplemente"
        }

        // Personnes -> SPA
        visitor -> spa "Parcourt, recherche et regarde des vidéos" "HTTPS"
        member -> spa "Se connecte et gère ses favoris" "HTTPS"
        creator -> spa "Téléverse des vidéos" "HTTPS"

        // SPA -> passerelle (seul point d'entrée)
        spa -> gateway "Appelle l'API /api/v2" "JSON/HTTPS"

        // Passerelle -> services (requêtes synchrones)
        gateway -> auth "Route /api/v2/auth (comptes, favoris)" "JSON/HTTP"
        gateway -> catalog "Route /api/v2/catalog (lecture publique)" "JSON/HTTP"
        gateway -> media "Route /api/v2/upload/videos et /api/v2/stream" "HTTP (multipart, HLS)"

        // Passerelle -> son cache (non implémenté)
        gateway -> cache "Lit et écrit les réponses en cache" "RESP" "NonImplemente"

        // Services -> leur propre stockage (un seul service propriétaire par stockage)
        auth -> authDb "Lit et écrit comptes et favoris" "SQL (PyMySQL)"
        catalog -> catalogDb "Lit et écrit vidéos, miniatures et tags" "SQL (PyMySQL)"
        media -> videoStore "Écrit et lit les fichiers HLS" "Système de fichiers"

        // Services -> bus de messages (asynchrone, publication/abonnement)
        media -> broker "Publie : vidéo envoyée. Reçoit : vidéo refusée." "AMQP" "Async"
        catalog -> broker "Reçoit : vidéo envoyée. Publie : vidéo publiée, retirée ou refusée." "AMQP" "Async"
        auth -> broker "Reçoit : vidéo publiée ou retirée (favoris)." "AMQP" "Async"

        prod = deploymentEnvironment "Production" {
            cluster = deploymentNode "Cluster Kubernetes" "Cluster de production. Les Services Kubernetes sont de type ClusterIP, sauf celui de Traefik (LoadBalancer), seule entrée externe." "Kubernetes" {
                obs = deploymentNode "observability" "Namespace d'observabilité : métriques, journaux et traces, séparé de l'application." "Namespace" {
                    logstash = infrastructureNode "Logstash" "Consomme les logs des services, les formatte et les envoie à Elasticsearch." "Logstash 8" "Observability,NonImplemente"
                    elastic = infrastructureNode "Elasticsearch" "Index des logs : permet la recherche par service, niveau et date." "Elasticsearch 8" "Observability,Index,NonImplemente"
                    grafana = infrastructureNode "Grafana" "Tableaux de bord des métriques Prometheus. Non implémentés : journaux Elasticsearch, traces Tempo, alertes sur basé sur les métriques." "Grafana" "Observability"
                    prometheus = infrastructureNode "Prometheus" "Collecte les métriques des services, de Traefik et de RabbitMQ (pull)." "Prometheus" "Observability"
                    tempo = infrastructureNode "Tempo" "Garde les traces distribuées envoyées avec OpenTelemetry par l'API gateway." "Tempo" "Observability,NonImplemente"
                }
                ns = deploymentNode "stream321" "Namespace de l'application." "Namespace" {
                    ingress = infrastructureNode "Traefik" "Proxy inverse et répartiteur de charge." "Traefik 3"
                    redisPod = containerInstance cache
                    spaPod = containerInstance spa
                    gatewayPod = containerInstance gateway
                    svcAuth = deploymentNode "Auth" "Le service et sa base." "Microservice" {
                        authPod = containerInstance auth
                        authDbPod = containerInstance authDb
                    }
                    svcCatalog = deploymentNode "Catalog" "Le service et sa base." "Microservice" {
                        catalogPod = containerInstance catalog
                        catalogDbPod = containerInstance catalogDb
                    }
                    svcMedia = deploymentNode "Média" "Le service et son stockage vidéo." "Microservice" {
                        streamingPod = containerInstance media
                        mediaVol = containerInstance videoStore
                    }
                    brokerPod = containerInstance broker
                }
            }
            ingress -> spaPod "Route / vers la web app" "HTTP"
            spaPod -> ingress "Appelle l'API /api/v2 depuis le navigateur" "JSON/HTTPS"
            ingress -> gatewayPod "Route /api vers l'API gateway" "HTTP"
            logstash -> brokerPod "Lit les logs" "AMQP" "Async,NonImplemente"
            logstash -> elastic "Indexe les logs" "HTTPS" "NonImplemente"
            grafana -> elastic "Recherche les logs" "HTTPS" "NonImplemente"
            grafana -> prometheus "Interroge les métriques" "HTTP (PromQL)"
            grafana -> tempo "Recherche les traces" "HTTP (TraceQL)" "NonImplemente"
            gatewayPod -> tempo "Envoie les traces" "OTLP" "NonImplemente"
            prometheus -> gatewayPod "Collecte /metrics" "HTTP (pull)"
            prometheus -> ingress "Collecte /metrics" "HTTP (pull)"
            prometheus -> brokerPod "Collecte /metrics (files, messages en attente)" "HTTP (pull)"
        }
    }

    views {
        systemContext stream321 "tobe-c1" "Contexte système de Stream321 (cible)" {
            title "Stream321 - contexte système (cible)"
            subtitle "Les trois profils d'utilisateurs et la plateforme ; aucun système externe."
            include *
            technology off
        }

        container stream321 "tobe-c2" "Conteneurs de Stream321 (cible)" {
            title "Stream321 - conteneurs (cible)"
            subtitle "Passerelle /api/v2 unique, aucun appel direct entre services, événements via RabbitMQ (pointillés) ; cache privé à la passerelle (non implémenté)."
            include *
            maxCrossings 0
            labelWidth 20
            at visitor 430 2380
            at member 790 2380
            at creator 1150 2380
            at spa 790 1960
            at gateway 1130 1640
            at authDb 370 950
            at auth 550 1250
            at catalog 1140 1260
            at media 1670 1250
            at catalogDb 960 960
            at videoStore 1490 960
            at broker 1190 600
            at cache 20 1640
            anchor gateway -> auth to bottom
            anchor gateway -> catalog to bottom
            anchor gateway -> media to bottom
            size gateway 1500 160
            size broker 1400 140
            line gateway -> media position 41
        }

        filtered "tobe-c2" include "Evenements,Async" "tobe-c2-mom" "Stream321 - flux d'événements par le bus de messages (cible)"

        deployment stream321 "Production" "tobe-k8s" "Déploiement Kubernetes de Stream321 (cible)" {
            title "Stream321 - déploiement Kubernetes (Production)"
            subtitle "Namespace stream321 : l'application ; Traefik est la seule entrée. Namespace observability : Prometheus et Grafana pour les métriques ; non implémentés : Logstash et Elasticsearch (journaux du bus), Tempo (traces OpenTelemetry), alertes Grafana sur seuils."
            include *
            exclude "spaPod -> gatewayPod"
            maxCrossings 1
            labelWidth 20
            at ingress 1200 1970
            at spaPod 1200 2370
            anchor spaPod -> ingress from top 25 to bottom 25
            anchor ingress -> spaPod from bottom 75 to top 75
            at gatewayPod 1200 1640
            at authDbPod 370 960
            at authPod 570 1260
            at catalogPod 1200 1260
            at streamingPod 1830 1260
            at catalogDbPod 1000 960
            at mediaVol 1630 960
            at brokerPod 1250 600
            at redisPod 20 1640
            at logstash 2440 600
            at elastic 2440 950
            at grafana 2440 1300
            at prometheus 2440 1640
            anchor gatewayPod -> authPod to bottom
            anchor gatewayPod -> catalogPod to bottom
            anchor gatewayPod -> streamingPod to bottom
            size gatewayPod 1600 160
            size brokerPod 1500 140
            line gatewayPod -> streamingPod position 41
            line gatewayPod -> tempo position 44
            anchor logstash -> brokerPod from left to right
            anchor logstash -> elastic from bottom 90 to top 90
            anchor grafana -> elastic from top 90 to bottom 90
            anchor grafana -> prometheus from bottom 90 to top 90
            anchor prometheus -> gatewayPod from left to right
            anchor prometheus -> brokerPod from left 20 to right 85
            via prometheus -> brokerPod 2160 1600 2160 650
            anchor prometheus -> ingress from bottom to right
            via prometheus -> ingress 2440 1970
            at tempo 2840 1470
            anchor grafana -> tempo from right to top
            anchor gatewayPod -> tempo from bottom 92
            anchor authPod -> authDbPod from left to bottom
            anchor catalogPod -> catalogDbPod from left to bottom
            anchor streamingPod -> mediaVol from left to bottom
            via grafana -> tempo 2800 1300
            via gatewayPod -> tempo 2540 1810 2840 1680
        }

        styles {
            element "Person" {
                shape Person
                background #0b3c6f
                color #ffffff
            }
            element "Software System" {
                background #1565c0
                color #ffffff
            }
            element "Container" {
                background #1e88e5
                color #ffffff
            }
            element "WebApp" {
                shape WebBrowser
            }
            element "Gateway" {
                shape Hexagon
                background #3949ab
            }
            element "Database" {
                shape Cylinder
                background #00796b
            }
            element "Storage" {
                shape Folder
                background #00796b
            }
            element "Broker" {
                shape Pipe
                background #6a1b9a
            }
            element "Nouveau" {
                stroke #ff6d00
                strokeWidth 5
            }
            element "Infrastructure Node" {
                background #e8f0e0
                color #1b1b1b
            }
            element "Cache" {
                shape Cylinder
                background #a93226
                color #ffffff
            }
            element "Observability" {
                background #455a64
                color #ffffff
            }
            element "Index" {
                shape Cylinder
            }
            element "NonImplemente" {
                background #cfd8dc
                color #37474f
                stroke #78909c
                strokeWidth 5
            }
            relationship "Relationship" {
                routing Orthogonal
            }
            relationship "Async" {
                style dashed
                color #6a1b9a
                thickness 2
            }
            relationship "NonImplemente" {
                color #78909c
                thickness 2
            }
        }
    }
}
