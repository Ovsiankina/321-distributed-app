// Stream321 - architecture CIBLE (to-be), modèle C4 au format c4izer.
//
// Légende des tags :
//   Nouveau  : conteneur qui n'existe pas encore dans le code (Bus de messages) ;
//              bordure orange épaisse, pour voir l'écart avec l'as-is.
//   Async    : relation asynchrone via le bus (AMQP) ; trait pointillé orange.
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
//   Traefik  : proxy inverse et répartiteur de charge, 2 réplicas. Son Service
//              LoadBalancer est la seule entrée externe ; tous les autres
//              Services restent ClusterIP. La passerelle garde les tâches
//              applicatives (JWT, routage /api/v2 ; cours 01, p.14).
//   Métriques : Prometheus découvre les pods par l'API Kubernetes et interroge
//              /metrics de chacun, microservices compris. Comme les sondes
//              /health, c'est un appel de l'infrastructure, pas d'un
//              microservice vers un autre (R2). Seules les collectes de
//              Traefik, de la passerelle et de RabbitMQ sont tracées : celles
//              des services croiseraient les autres lignes (comme ConfigMap et
//              Secret, utilisés par tous les pods sans flèche).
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
            spa = container "Application web" "SPA : accueil, recherche, lecteur, connexion, favoris, upload. N'appelle que /api/v2." "React, TypeScript, servie par nginx" "WebApp"
            gateway = container "API Gateway" "Point d'entrée unique : route /api/v2 vers Auth, Catalog et Média (JWT validé, corps relayés en flux)." "Python 3.12, FastAPI, httpx, PyJWT" "Gateway"
            group "Auth" {
                auth = container "Service Auth" "Comptes, émission des JWT (Ed25519), favoris ; garde une copie locale des vidéos connues." "Python 3.12, FastAPI, SQLAlchemy, PyJWT EdDSA, aio-pika" "Service,Evenements"
                authDb = container "Base Auth" "Tables users, favorites et video_refs (copie alimentée par les événements)." "MariaDB 11" "Database"
            }
            group "Catalog" {
                catalog = container "Service Catalog" "Métadonnées, recherche et miniatures (stockées en base) ; valide les vidéos annoncées par le bus." "Python 3.12, FastAPI, SQLAlchemy, aio-pika" "Service,Evenements"
                catalogDb = container "Base Catalog" "Tables videos (dont miniatures) et tags." "MariaDB 11" "Database"
            }
            group "Média" {
                media = container "Service Média" "Reçoit les vidéos (202), les réencode en HLS 360p et 720p, publie video.uploaded ; sert le flux HLS." "Python 3.12, FastAPI, ffmpeg, aio-pika" "Service,Evenements"
                videoStore = container "Stockage vidéo" "Dossiers HLS (playlists et segments), privés au Service Média (partagés seulement entre ses réplicas)." "Volume privé (PVC)" "Storage"
            }
            broker = container "Bus de messages" "MOM : exchange stream321.events (une file durable par abonné) ; stream321.logs (journaux, non implémenté)." "RabbitMQ 3 (AMQP 0-9-1)" "Broker,Nouveau,Evenements"
            cache = container "Cache de la passerelle" "Non implémenté. Copies à durée courte (TTL) des lectures publiques du catalogue." "Redis 7" "Nouveau,Cache,NonImplemente"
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
        gateway -> media "Route /api/v2/upload/videos (JWT requis) et /api/v2/stream/{id}/... (playlists et segments HLS)" "HTTP (multipart, HLS)"

        // Passerelle -> son cache (non implémenté)
        gateway -> cache "Lit et écrit les réponses en cache" "RESP" "NonImplemente"

        // Services -> leur propre stockage (un seul service propriétaire par stockage)
        auth -> authDb "Lit et écrit comptes, favoris et video_refs" "SQL (PyMySQL)"
        catalog -> catalogDb "Lit et écrit vidéos, miniatures et tags" "SQL (PyMySQL)"
        media -> videoStore "Écrit et lit les fichiers HLS" "Système de fichiers"

        // Services -> bus de messages (asynchrone, publication/abonnement)
        media -> broker "Publie video.uploaded (et ses journaux, non implémenté) ; consomme video.rejected" "AMQP" "Async"
        catalog -> broker "Consomme video.uploaded ; publie video.published, video.removed, video.rejected (et ses journaux, non implémenté)" "AMQP" "Async"
        auth -> broker "Consomme video.published et video.removed (publie ses journaux, non implémenté)" "AMQP" "Async"
        gateway -> broker "Publie ses journaux d'accès (non implémenté)" "AMQP" "Async,NonImplemente"

        prod = deploymentEnvironment "Production" {
            cluster = deploymentNode "Cluster Kubernetes" "Cluster de production. Les Services Kubernetes sont de type ClusterIP, sauf celui de Traefik (LoadBalancer), seule entrée externe." "Kubernetes" {
                obs = deploymentNode "observability" "Namespace d'observabilité : métriques, journaux et traces, séparé de l'application, avec ses propres Secrets." "Namespace" {
                    logstashDep = deploymentNode "logstash" "Pod sans état." "Deployment" {
                        logstash = infrastructureNode "Logstash" "Non implémenté. Consomme les journaux de la passerelle et des services, les met en forme et les envoie à Elasticsearch." "Logstash 8" "Observability,NonImplemente"
                    }
                    elasticSts = deploymentNode "elasticsearch" "StatefulSet avec son PersistentVolumeClaim." "StatefulSet + PVC" {
                        elastic = infrastructureNode "Elasticsearch" "Non implémenté. Index des journaux : recherche par service, niveau et date." "Elasticsearch 8" "Observability,Index,NonImplemente"
                    }
                    grafanaDep = deploymentNode "grafana" "Pod sans état : sources et tableaux de bord fournis par fichiers de configuration." "Deployment" {
                        grafana = infrastructureNode "Grafana" "Tableaux de bord des métriques Prometheus. Non implémentés : journaux Elasticsearch, traces Tempo, alertes sur seuils des métriques. Accès interne (port-forward), non exposé par Traefik." "Grafana" "Observability"
                    }
                    prometheusSts = deploymentNode "prometheus" "StatefulSet avec son PersistentVolumeClaim." "StatefulSet + PVC" {
                        prometheus = infrastructureNode "Prometheus" "Interroge /metrics des pods, de Traefik et de RabbitMQ (pull). Seules trois collectes sont tracées." "Prometheus" "Observability"
                    }
                    tempoSts = deploymentNode "tempo" "StatefulSet avec son PersistentVolumeClaim." "StatefulSet + PVC" {
                        tempo = infrastructureNode "Tempo" "Non implémenté. Garde les traces distribuées envoyées avec OpenTelemetry par la passerelle et les services." "Tempo" "Observability,NonImplemente"
                    }
                }
                ns = deploymentNode "stream321" "Namespace de l'application. Chaque Deployment et StatefulSet est exposé par un Service ClusterIP." "Namespace" {
                    config = infrastructureNode "ConfigMap stream321-config" "URL des services par le DNS du cluster (ex. http://catalog:8002) et réglages JWT de la passerelle." "ConfigMap"
                    secret = infrastructureNode "Secret stream321-secrets" "Clés JWT Ed25519, identifiants des bases MariaDB et de RabbitMQ." "Secret"
                    ingress = infrastructureNode "Traefik" "Proxy inverse et répartiteur de charge : seule entrée externe (Service LoadBalancer), termine TLS." "Traefik 3, Ingress Controller, 2 réplicas"
                    redisDep = deploymentNode "redis" "Non implémenté. Cache jetable : aucun PVC." "Deployment" {
                        redisPod = containerInstance cache
                    }
                    spaDep = deploymentNode "spa" "Pods sans état, sondes readiness et liveness sur /health." "Deployment" {
                        instances 2
                        spaPod = containerInstance spa
                    }
                    gatewayDep = deploymentNode "gateway" "Pods sans état, sondes readiness et liveness sur /health." "Deployment" {
                        instances 2
                        gatewayPod = containerInstance gateway
                    }
                    svcAuth = deploymentNode "Auth" "Regroupement logique, pas un objet Kubernetes : le service et son stockage." "Microservice" {
                        authDep = deploymentNode "auth" "Pods sans état, sondes readiness et liveness sur /health." "Deployment" {
                            instances 2
                            authPod = containerInstance auth
                        }
                        authDbSts = deploymentNode "auth-db" "StatefulSet avec son PersistentVolumeClaim." "StatefulSet + PVC" {
                            instances 1
                            authDbPod = containerInstance authDb
                        }
                    }
                    svcCatalog = deploymentNode "Catalog" "Regroupement logique, pas un objet Kubernetes : le service et son stockage." "Microservice" {
                        catalogDep = deploymentNode "catalog" "Pods sans état, sondes readiness et liveness sur /health." "Deployment" {
                            instances 2
                            catalogPod = containerInstance catalog
                        }
                        catalogDbSts = deploymentNode "catalog-db" "StatefulSet avec son PersistentVolumeClaim." "StatefulSet + PVC" {
                            instances 1
                            catalogDbPod = containerInstance catalogDb
                        }
                    }
                    svcMedia = deploymentNode "Média" "Regroupement logique, pas un objet Kubernetes : le service et son stockage." "Microservice" {
                        mediaDep = deploymentNode "media" "Deux réplicas qui partagent le PVC media-videos, sondes readiness et liveness sur /health." "Deployment" {
                            instances 2
                            streamingPod = containerInstance media
                        }
                        mediaPvc = deploymentNode "media-videos" "Volume privé du Service Média, monté uniquement par le Deployment media." "PVC ReadWriteMany" {
                            mediaVol = containerInstance videoStore
                        }
                    }
                    rabbitSts = deploymentNode "rabbitmq" "StatefulSet avec son PersistentVolumeClaim." "StatefulSet + PVC" {
                        instances 1
                        brokerPod = containerInstance broker
                    }
                }
            }
            ingress -> spaPod "Route / vers la SPA" "HTTP"
            ingress -> gatewayPod "Route /api vers la passerelle" "HTTP"
            logstash -> brokerPod "Consomme la file de journaux, bornée (exchange stream321.logs)" "AMQP" "Async,NonImplemente"
            logstash -> elastic "Indexe les journaux" "HTTPS" "NonImplemente"
            grafana -> elastic "Recherche les journaux" "HTTPS" "NonImplemente"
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
            anchor gateway -> broker from top 27
        }

        filtered "tobe-c2" include "Evenements,Async" "tobe-c2-mom" "Stream321 - flux d'événements par le bus de messages (cible)"

        deployment stream321 "Production" "tobe-k8s" "Déploiement Kubernetes de Stream321 (cible)" {
            title "Stream321 - déploiement Kubernetes (Production)"
            subtitle "Namespace stream321 : Deployments sans état (sondes /health), StatefulSets avec PVC, Services ClusterIP ; Traefik est la seule entrée. Namespace observability : Prometheus et Grafana pour les métriques ; non implémentés : Logstash et Elasticsearch (journaux du bus), Tempo (traces OpenTelemetry), alertes Grafana sur seuils."
            include *
            maxCrossings 0
            labelWidth 20
            at config 100 1920
            at secret 100 2120
            at ingress 1510 1970
            at spaPod 790 1960
            at gatewayPod 1200 1640
            at authDbPod 370 950
            at authPod 550 1250
            at catalogPod 1200 1260
            at streamingPod 1830 1250
            at catalogDbPod 1020 960
            at mediaVol 1650 960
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
            anchor logstash -> brokerPod from left to right
            anchor logstash -> elastic from bottom 90 to top 90
            anchor grafana -> elastic from top 90 to bottom 90
            anchor grafana -> prometheus from bottom 90 to top 90
            anchor prometheus -> gatewayPod from left to right
            anchor prometheus -> brokerPod from left 20 to right 85
            via prometheus -> brokerPod 2160 1600 2160 650
            anchor prometheus -> ingress from bottom to right
            via prometheus -> ingress 2440 1970
            at tempo 2800 1640
            anchor grafana -> tempo from right to top 90
            via grafana -> tempo 2900 1300
            anchor gatewayPod -> tempo from bottom 5 to bottom
            via gatewayPod -> tempo 480 2160 2800 2160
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
                color #e65100
                thickness 2
            }
            relationship "NonImplemente" {
                color #78909c
                thickness 2
            }
        }
    }
}
