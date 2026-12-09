// Stream321 - architecture ACTUELLE (as-is), modèle C4 au format c4rizer.
//
// Périmètre : branche `feature/final-stretch` au 2026-12-08 (fin de la
// migration, étapes 15 et 16 abandonnées par décision PO). Relevé dans le
// code et vérifié sur un cluster kind (.claude/fleet/kind-report.md, hors dépôt).
//
// Légende (tags) :
//   Async      relation asynchrone via le bus (AMQP) : trait pointillé orange.
//   Evenements conteneurs reliés au bus ; la vue filtrée asis-c2-mom garde ces
//              conteneurs et les relations Async.
//   Gateway, Broker, Database, Storage, WebApp : mêmes formes que la cible.
//
// Les positions reprennent celles de to-be/workspace.dsl : asis-c2 et tobe-c2
// se comparent côte à côte. Aucun écart connu à la cible ;
// scripts/check_architecture.py détecte les écarts connus à chaque PR.
//
// Valider et dessiner (depuis la racine du dépôt) :
//   c4rizer validate docs/architecture/as-is/workspace.dsl
//   c4rizer lint docs/architecture/as-is/workspace.dsl
//   c4rizer render docs/architecture/as-is/workspace.dsl -o docs/architecture/as-is/diagrams

workspace "Stream321 (as-is)" "Architecture actuelle de Stream321 : passerelle /api/v2 seule, trois microservices reliés par RabbitMQ, déploiement Kubernetes derrière Traefik avec Prometheus et Grafana." {

    model {
        visitor = person "Visiteur" "Anonyme : parcourt, recherche et regarde des vidéos sans compte."
        member = person "Utilisateur inscrit" "Se connecte et gère ses vidéos favorites."
        creator = person "Créateur" "Compte lié à une chaîne (channel_id) ; téléverse des vidéos."

        stream321 = softwareSystem "Stream321" "Plateforme de streaming vidéo." {
            spa = container "Application web" "SPA : accueil, recherche, lecteur, connexion, favoris, upload. N'appelle que /api/v2." "React, TypeScript, servie par nginx" "WebApp"
            gateway = container "API Gateway" "Point d'entrée unique : /api/v2 vers Auth, Catalog et Média (JWT validé, corps relayés en flux)." "Python 3.12, FastAPI, httpx, PyJWT" "Gateway"
            group "Auth" {
                auth = container "Service Auth" "Comptes, JWT (Ed25519), favoris ; garde video_refs, copie locale des vidéos tenue par le bus." "Python 3.12, FastAPI, SQLAlchemy, PyJWT EdDSA, aio-pika" "Evenements"
                authDb = container "Base Auth" "Tables users, favorites, video_refs et processed_events." "MariaDB 11" "Database"
            }
            group "Catalog" {
                catalog = container "Service Catalog" "Métadonnées, recherche, miniatures en base. Consomme video.uploaded ; publie published, removed, rejected." "Python 3.12, FastAPI, SQLAlchemy, aio-pika" "Evenements"
                catalogDb = container "Base Catalog" "Tables videos (miniature en colonne thumbnail_jpeg), tags et processed_events." "MariaDB 11" "Database"
            }
            group "Média" {
                media = container "Service Média" "Code dans services/upload. Reçoit (202), réencode en HLS, publie video.uploaded, sert le flux HLS." "Python 3.12, FastAPI, ffmpeg, aio-pika" "Evenements"
                videoStore = container "Stockage vidéo" "Dossiers HLS (playlists et segments), privés au Service Média." "Volume media-videos (PVC dans Kubernetes)" "Storage"
            }
            broker = container "Bus de messages" "MOM : exchange stream321.events, une file durable par abonné. Journaux sur la sortie standard des pods." "RabbitMQ 3 (AMQP 0-9-1)" "Broker,Evenements"
        }

        visitor -> spa "Parcourt, recherche et regarde des vidéos" "HTTPS"
        member -> spa "Se connecte et gère ses favoris" "HTTPS"
        creator -> spa "Téléverse des vidéos" "HTTPS"

        spa -> gateway "Appelle l'API /api/v2" "JSON/HTTPS"

        gateway -> auth "Route /api/v2/auth (comptes, favoris)" "JSON/HTTP"
        gateway -> catalog "Route /api/v2/catalog (lecture publique)" "JSON/HTTP"
        gateway -> media "Route /api/v2/upload/videos (JWT requis) et /api/v2/stream/{id}/... (playlists et segments HLS)" "HTTP (multipart, HLS)"

        auth -> authDb "Lit et écrit comptes, favoris et video_refs" "SQL (PyMySQL)"
        catalog -> catalogDb "Lit et écrit vidéos, miniatures et tags" "SQL (PyMySQL)"
        media -> videoStore "Écrit et lit les fichiers HLS" "Système de fichiers"

        media -> broker "Publie video.uploaded ; consomme video.rejected" "AMQP" "Async"
        catalog -> broker "Consomme video.uploaded ; publie video.published, video.removed et video.rejected" "AMQP" "Async"
        auth -> broker "Consomme video.published et video.removed" "AMQP" "Async"

        prod = deploymentEnvironment "Production" {
            cluster = deploymentNode "Cluster Kubernetes" "Base k8s/ (l'overlay deploy/kind réduit Traefik et Média à 1 réplica, PVC RWO). Services ClusterIP, sauf Traefik." "Kubernetes" {
                obs = deploymentNode "observability" "Namespace d'observabilité : Prometheus et Grafana." "Namespace" {
                    grafanaDep = deploymentNode "grafana" "Pod sans état, sans volume : source de données et tableaux de bord fournis par ConfigMap." "Deployment" {
                        grafana = infrastructureNode "Grafana" "Tableaux de bord des métriques ; lit Prometheus seul. Accès par port-forward." "Grafana" "Observability"
                    }
                    prometheusSts = deploymentNode "prometheus" "StatefulSet avec son PersistentVolumeClaim." "StatefulSet + PVC" {
                        prometheus = infrastructureNode "Prometheus" "Découvre les pods par l'API Kubernetes et interroge /metrics de chacun (pull)." "Prometheus" "Observability"
                    }
                }
                ns = deploymentNode "stream321" "Namespace de l'application." "Namespace" {
                    config = infrastructureNode "ConfigMap stream321-config" "URL des services par le DNS du cluster et réglages JWT de la passerelle." "ConfigMap"
                    secret = infrastructureNode "Secret stream321-secrets" "Clés JWT Ed25519, identifiants MariaDB et RabbitMQ." "Secret"
                    ingress = infrastructureNode "Traefik" "Seule entrée externe (Service LoadBalancer), termine TLS." "Traefik 3, 2 réplicas"
                    spaDep = deploymentNode "spa" "nginx, sondes sur /health." "Deployment" {
                        instances 2
                        spaPod = containerInstance spa
                    }
                    gatewayDep = deploymentNode "gateway" "Sondes readiness et liveness sur /health." "Deployment" {
                        instances 2
                        gatewayPod = containerInstance gateway
                    }
                    svcAuth = deploymentNode "Auth" "Regroupement logique, pas un objet Kubernetes : le service et son stockage." "Microservice" {
                        authDep = deploymentNode "auth" "Sondes readiness et liveness sur /health." "Deployment" {
                            instances 2
                            authPod = containerInstance auth
                        }
                        authDbSts = deploymentNode "auth-db" "StatefulSet avec son PersistentVolumeClaim." "StatefulSet + PVC" {
                            instances 1
                            authDbPod = containerInstance authDb
                        }
                    }
                    svcCatalog = deploymentNode "Catalog" "Regroupement logique, pas un objet Kubernetes : le service et son stockage." "Microservice" {
                        catalogDep = deploymentNode "catalog" "Sondes readiness et liveness sur /health ; aucun volume." "Deployment" {
                            instances 2
                            catalogPod = containerInstance catalog
                        }
                        catalogDbSts = deploymentNode "catalog-db" "StatefulSet avec son PersistentVolumeClaim." "StatefulSet + PVC" {
                            instances 1
                            catalogDbPod = containerInstance catalogDb
                        }
                    }
                    svcMedia = deploymentNode "Média" "Regroupement logique, pas un objet Kubernetes : le service et son stockage." "Microservice" {
                        mediaDep = deploymentNode "media" "Deux réplicas qui partagent le PVC media-videos." "Deployment" {
                            instances 2
                            mediaPod = containerInstance media
                        }
                        mediaPvc = deploymentNode "media-videos" "Monté uniquement par le Deployment media." "PVC ReadWriteMany" {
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
            grafana -> prometheus "Interroge les métriques" "HTTP (PromQL)"
            prometheus -> gatewayPod "Collecte /metrics" "HTTP (pull)"
            prometheus -> ingress "Collecte /metrics" "HTTP (pull)"
            prometheus -> brokerPod "Collecte /metrics (files, messages en attente)" "HTTP (pull)"
        }
    }

    views {
        systemContext stream321 "asis-c1" "Contexte de Stream321, état actuel" {
            title "Stream321 - contexte système (as-is)"
            subtitle "Les trois profils d'utilisateurs et la plateforme ; aucun système externe."
            include *
            technology off
        }

        container stream321 "asis-c2" "Conteneurs de Stream321, état actuel" {
            title "Stream321 - conteneurs (as-is)"
            subtitle "Passerelle /api/v2 unique, aucun appel direct entre services, événements via RabbitMQ (pointillés). Conforme à la cible."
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
            anchor gateway -> auth to bottom
            anchor gateway -> catalog to bottom
            anchor gateway -> media to bottom
            size gateway 1500 160
            size broker 1400 140
            line gateway -> media position 41
        }

        filtered "asis-c2" include "Evenements,Async" "asis-c2-mom" "Stream321 - flux d'événements par le bus de messages (as-is)"

        deployment stream321 "Production" "asis-k8s" "Déploiement Kubernetes de Stream321, état actuel" {
            title "Stream321 - déploiement Kubernetes (as-is)"
            subtitle "Namespace stream321 : Deployments sans état, StatefulSets avec PVC, Services ClusterIP ; Traefik seule entrée. Namespace observability : Prometheus et Grafana."
            include *
            maxCrossings 0
            labelWidth 20
            at config 100 1920
            at secret 90 2120
            at ingress 1510 1970
            at spaPod 790 1960
            at gatewayPod 1200 1640
            at authDbPod 370 950
            at authPod 550 1250
            at catalogPod 1200 1260
            at mediaPod 1830 1250
            at catalogDbPod 1020 960
            at mediaVol 1650 960
            at brokerPod 1250 600
            at grafana 2440 1300
            at prometheus 2440 1640
            anchor gatewayPod -> authPod to bottom
            anchor gatewayPod -> catalogPod to bottom
            anchor gatewayPod -> mediaPod to bottom
            size gatewayPod 1600 160
            size brokerPod 1500 140
            line gatewayPod -> mediaPod position 41
            anchor grafana -> prometheus from bottom 90 to top 90
            anchor prometheus -> gatewayPod from left to right
            anchor prometheus -> brokerPod from left 20 to right 85
            via prometheus -> brokerPod 2160 1600 2160 650
            anchor prometheus -> ingress from bottom to right
            via prometheus -> ingress 2440 1970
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
            element "Ecart" {
                stroke #c62828
                strokeWidth 5
            }
            element "Infrastructure Node" {
                background #e8f0e0
                color #1b1b1b
            }
            element "Observability" {
                background #455a64
                color #ffffff
            }
            relationship "Relationship" {
                routing Orthogonal
            }
            relationship "Async" {
                style dashed
                color #e65100
                thickness 2
            }
            relationship "Violation" {
                color #c62828
                thickness 3
            }
        }
    }
}
