// Stream321 - architecture ACTUELLE (as-is), modèle C4 au format c4rizer.
//
// Périmètre : branche `dev`, identique à `main` au 2026-12-08 (après les PR
// #64 et #65). Relevé dans le code, pas dans la documentation.
//
// Légende (tags) :
//   Violation  relation qui enfreint une règle de docs/ARCHITECTURE.md :
//              trait rouge épais.
//   Ecart      conteneur présent mais incomplet par rapport à la cible :
//              bordure rouge épaisse. Ce qui manque est écrit dans sa
//              description.
//   Async      relation asynchrone via le bus (AMQP) : trait pointillé orange.
//   Evenements conteneurs reliés au bus ; la vue filtrée asis-c2-mom garde ces
//              conteneurs et les relations Async.
//   Gateway, Broker, Database, Storage, WebApp : mêmes formes que la cible.
//
// Les positions reprennent celles de to-be/workspace.dsl : asis-c2 et tobe-c2
// se comparent côte à côte. Absents par rapport à la cible : le cache Redis de
// la passerelle, les journaux sur le bus (exchange stream321.logs), Logstash,
// Elasticsearch et Grafana.
//
// Détails non dessinés : la v1 (/api) est marquée dépréciée mais toujours
// routée ; /api/subtitles pointe vers un service qui n'existe pas ;
// services/catalog/app/media.py (ffmpeg, CATALOG_VIDEOS_DIR) n'est plus
// importé par personne ; le service Média vit encore dans services/upload.
//
// Valider et dessiner (depuis la racine du dépôt) :
//   c4rizer validate docs/architecture/as-is/workspace.dsl
//   c4rizer lint docs/architecture/as-is/workspace.dsl
//   c4rizer render docs/architecture/as-is/workspace.dsl -o docs/architecture/as-is/diagrams

workspace "Stream321 (as-is)" "Architecture actuelle de Stream321 : passerelle v1 et v2, trois microservices, RabbitMQ pour la saga d'upload, déploiement Kubernetes derrière Traefik avec Prometheus." {

    model {
        visitor = person "Visiteur" "Anonyme : parcourt, recherche et regarde des vidéos sans compte."
        member = person "Utilisateur inscrit" "Se connecte. L'écran des favoris existe, mais Auth n'a pas encore de route favoris."
        creator = person "Créateur" "Compte lié à une chaîne (channel_id). Peut téléverser par l'API v2 ; la SPA n'a pas encore de page d'upload."

        stream321 = softwareSystem "Stream321" "Plateforme de streaming vidéo." {
            spa = container "Application web" "SPA : accueil, recherche, lecteur, connexion, favoris. Appelle /api (v1), jamais /api/v2 ; pas d'upload." "React, TypeScript ; serveur Vite en dev, nginx dans Kubernetes" "WebApp,Ecart"
            gateway = container "API Gateway" "Route /api (v1) et /api/v2 vers Auth, Catalog, Média ; JWT et Range sur v2. Sans cache ni journaux." "Python 3.12, FastAPI, httpx, PyJWT" "Gateway,Ecart"
            auth = container "Service Auth" "Comptes et émission des JWT (Ed25519, claim channel_id). Ni favoris, ni video_refs, ni abonnement au bus." "Python 3.12, FastAPI, SQLAlchemy, Argon2id, PyJWT EdDSA" "Ecart"
            authDb = container "Base Auth" "Table users seulement." "MariaDB 11" "Database"
            catalog = container "Service Catalog" "Métadonnées, recherche, miniatures en base. Consomme video.uploaded ; publie published, removed, rejected." "Python 3.12, FastAPI, SQLAlchemy, aio-pika" "Evenements"
            catalogDb = container "Base Catalog" "Tables videos (miniature en colonne thumbnail_jpeg) et tags." "MariaDB 11" "Database"
            media = container "Service Média" "Code dans services/upload. Reçoit (202), crée la miniature, publie video.uploaded, sert les MP4 (206)." "Python 3.12, FastAPI, ffmpeg, aio-pika" "Evenements"
            broker = container "Bus de messages" "MOM : exchange stream321.events, une file durable par abonné. Pas encore d'exchange stream321.logs." "RabbitMQ 3 (AMQP 0-9-1)" "Broker,Evenements"
            videoStore = container "Stockage vidéo" "Fichiers MP4, privés au Service Média." "Volume media-videos (PVC dans Kubernetes)" "Storage"
        }

        visitor -> spa "Parcourt, recherche et regarde des vidéos" "HTTPS"
        member -> spa "Se connecte ; les favoris répondent 404" "HTTPS"
        creator -> spa "Se connecte ; aucun écran d'upload" "HTTPS"

        // Kubernetes : nginx sert la SPA, Traefik envoie /api à la passerelle.
        spa -> gateway "Appelle /api (v1) dans Kubernetes, jamais /api/v2" "JSON/HTTPS"
        // npm run dev : le proxy Vite envoie tout /api au Catalog (127.0.0.1:8002).
        spa -> catalog "En dev, le proxy Vite envoie tout /api au Catalog, sans passer par la passerelle" "JSON/HTTP" "Violation"

        gateway -> auth "Route /api/auth et /api/v2/auth" "JSON/HTTP"
        gateway -> catalog "Route /api/catalog et /api/v2/catalog" "JSON/HTTP"
        gateway -> media "Route /api/stream, /api/v2/stream/{id} (Range) et /api/v2/upload/videos (JWT requis)" "HTTP (multipart, Range 206)"

        auth -> authDb "Lit et écrit les comptes" "SQL (PyMySQL)"
        catalog -> catalogDb "Lit et écrit vidéos, miniatures et tags" "SQL (PyMySQL)"
        media -> videoStore "Écrit et lit les MP4" "Système de fichiers"

        media -> broker "Publie video.uploaded ; consomme video.rejected" "AMQP" "Async"
        catalog -> broker "Consomme video.uploaded ; publie video.published, video.removed et video.rejected" "AMQP" "Async"

        prod = deploymentEnvironment "Production" {
            cluster = deploymentNode "Cluster Kubernetes" "Cluster kind (deploy/kind). Services ClusterIP, sauf Traefik (LoadBalancer)." "Kubernetes" {
                obs = deploymentNode "observability" "Namespace d'observabilité : Prometheus seulement." "Namespace" {
                    prometheusSts = deploymentNode "prometheus" "StatefulSet avec son PersistentVolumeClaim." "StatefulSet + PVC" {
                        prometheus = infrastructureNode "Prometheus" "Découvre les pods par l'API Kubernetes et interroge /metrics de chacun (pull)." "Prometheus" "Observability"
                    }
                }
                ns = deploymentNode "stream321" "Namespace de l'application." "Namespace" {
                    config = infrastructureNode "ConfigMap stream321-config" "URL des services par le DNS du cluster, URL AMQP." "ConfigMap"
                    secret = infrastructureNode "Secret stream321-secrets" "Clés JWT Ed25519, identifiants MariaDB et RabbitMQ." "Secret"
                    ingress = infrastructureNode "Traefik" "Seule entrée externe (Service LoadBalancer), termine TLS." "Traefik 3, 2 réplicas"
                    spaDep = deploymentNode "spa" "nginx, sondes sur /." "Deployment" {
                        instances 2
                        spaPod = containerInstance spa
                    }
                    gatewayDep = deploymentNode "gateway" "Sondes readiness et liveness sur /health." "Deployment" {
                        instances 2
                        gatewayPod = containerInstance gateway
                    }
                    authDep = deploymentNode "auth" "Sondes readiness et liveness sur /health." "Deployment" {
                        instances 2
                        authPod = containerInstance auth
                    }
                    catalogDep = deploymentNode "catalog" "Sondes readiness et liveness sur /health ; aucun volume." "Deployment" {
                        instances 2
                        catalogPod = containerInstance catalog
                    }
                    mediaDep = deploymentNode "media" "Deux réplicas qui partagent le PVC media-videos." "Deployment" {
                        instances 2
                        mediaPod = containerInstance media
                    }
                    authDbSts = deploymentNode "auth-db" "StatefulSet avec son PersistentVolumeClaim." "StatefulSet + PVC" {
                        instances 1
                        authDbPod = containerInstance authDb
                    }
                    catalogDbSts = deploymentNode "catalog-db" "StatefulSet avec son PersistentVolumeClaim." "StatefulSet + PVC" {
                        instances 1
                        catalogDbPod = containerInstance catalogDb
                    }
                    rabbitSts = deploymentNode "rabbitmq" "StatefulSet avec son PersistentVolumeClaim." "StatefulSet + PVC" {
                        instances 1
                        brokerPod = containerInstance broker
                    }
                    mediaPvc = deploymentNode "media-videos" "Monté uniquement par le Deployment media." "PVC ReadWriteMany" {
                        mediaVol = containerInstance videoStore
                    }
                }
            }
            ingress -> spaPod "Route / vers la SPA" "HTTP"
            ingress -> gatewayPod "Route /api vers la passerelle" "HTTP"
            prometheus -> gatewayPod "Collecte /metrics" "HTTP (pull)"
        }
    }

    views {
        systemContext stream321 "asis-c1" "Contexte de Stream321, état actuel" {
            title "Stream321 - contexte système (as-is)"
            subtitle "Les trois profils existent ; favoris et upload n'ont pas encore d'écran qui fonctionne."
            include *
            technology off
        }

        container stream321 "asis-c2" "Conteneurs de Stream321, état actuel" {
            title "Stream321 - conteneurs (as-is)"
            subtitle "Rouge : violation (trait) ou conteneur incomplet (bordure). Orange pointillé : bus. Absents : cache Redis, journaux sur le bus, Auth sur le bus."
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
            subtitle "Namespace stream321 complet sauf Redis ; namespace observability limité à Prometheus (ni Grafana, ni Logstash, ni Elasticsearch)."
            include *
            exclude "relationship.tag==Violation"
            maxCrossings 0
            labelWidth 20
            at config 100 1920
            at secret 90 2120
            at ingress 1510 1970
            at spaPod 790 1960
            at gatewayPod 1130 1640
            at authDbPod 370 950
            at authPod 550 1250
            at catalogPod 1140 1260
            at mediaPod 1670 1250
            at catalogDbPod 960 960
            at mediaVol 1490 960
            at brokerPod 1190 600
            at prometheus 2440 1640
            anchor gatewayPod -> authPod to bottom
            anchor gatewayPod -> catalogPod to bottom
            anchor gatewayPod -> mediaPod to bottom
            size gatewayPod 1500 160
            size brokerPod 1400 140
            line gatewayPod -> mediaPod position 41
            anchor prometheus -> gatewayPod from left to right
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
