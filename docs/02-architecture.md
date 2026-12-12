# 02 — Architecture et chaîne de confiance

## 1. Vue d'ensemble

Le backend est un **monolithe structuré** (FastAPI). Il est découpé en modules à responsabilité unique, avec les séparations demandées : *biométrie / sécurité / stockage / décision*.

```mermaid
flowchart LR
  subgraph Poste["Poste de contrôle (navigateur)"]
    CAM[Caméra] --> UI
    OTP[Application TOTP<br/>téléphone opérateur] -. code .-> UI
    KEY[(Clé ECDSA P-256<br/>non exportable<br/>IndexedDB)] --> UI[Frontend HTML/JS]
  end
  UI -- "HTTPS / TLS 1.3<br/>REST JSON" --> API
  subgraph Serveur["Backend SCADA-BioAuth"]
    API[app/api<br/>routeurs + RBAC] --> SVC[app/services<br/>auth · enrôlement · step-up · cycle de vie]
    SVC --> BIO[app/biometrics<br/>visage · vivacité · empreinte des images]
    SVC --> DEC[app/decision<br/>politique adaptative]
    SVC --> SEC[app/security<br/>AES-GCM · HKDF · JWT · TOTP · ECDSA]
    SVC --> STO[app/storage]
    SVC --> PLC[app/scada<br/>simulateur de la station]
    STO --> IDB[(identity.db<br/>identités, sessions,<br/>défis, postes)]
    STO --> VDB[(vault.db<br/>gabarits chiffrés<br/>pseudonymisés)]
    STO --> ADB[(audit.db<br/>journal chaîné HMAC)]
  end
  KMS[(Clé maître<br/>data/keys ou KMS/HSM)] -. HKDF .-> SEC
```

| Module | Responsabilité | Fichiers |
|---|---|---|
| `app/biometrics` | acquisition (décodage en mémoire), contrôle qualité, extraction, comparaison, vivacité, empreinte des images | `samples.py`, `face.py`, `liveness.py` |
| `app/decision` | politique par niveau de risque (facteurs → décision) | `policy.py` |
| `app/security` | clés (HKDF), AEAD, jetons, mots de passe, TOTP, signature du poste, RBAC | `crypto.py`, `tokens.py`, `passwords.py`, `totp.py`, `workstation.py`, `rbac.py` |
| `app/storage` | 3 bases séparées, coffre biométrique, journal chaîné | `db.py`, `models.py`, `vault.py`, `audit.py` |
| `app/services` | orchestration des cas d'utilisation, fusion multi-instance des scores (`stepup_service._face`) | `auth_service.py`, `enrolment_service.py`, `stepup_service.py`, `lifecycle_service.py` |
| `app/api` | API REST, validation (Pydantic), dépendances d'authentification | `routers/*.py`, `deps.py`, `schemas.py` |
| `app/scada` | station simulée, catalogue des commandes et de leur criticité | `plant.py` |

## 2. API REST (extrait — documentation complète sur `/api/docs`)

| Méthode & route | Rôle | Permission |
|---|---|---|
| `POST /api/auth/login` | mot de passe (+ TOTP pour admin/auditeur) → session | public, limité en débit |
| `POST /api/auth/totp/enrol` · `/confirm` | enrôlement du second facteur TOTP | authentifié |
| `POST /api/stepup/challenge` | défi lié à l'action et aux paramètres | permission du niveau de la commande |
| `POST /api/stepup/verify` | vérification 1:1 (fusion multi-images) + vivacité + TOTP + politique → jeton de renforcement | session + défi |
| `POST /api/scada/commands` (`X-StepUp-Token`) | exécution d'une commande | permission + jeton |
| `GET /api/scada/state` · `/catalog` · `/history.csv` | supervision | `scada:read` |
| `POST /api/admin/users` · `/{id}/notice` · `/enrol/face` | identités et enrôlement | `users:manage`, `bio:enrol` |
| `POST /api/admin/users/{id}/suspend` · `reactivate` · `unlock` · `revoke` · `DELETE` | cycle de vie | `users:manage`, `bio:revoke` |
| `POST /api/admin/workstations` · `/{id}/revoke` | postes de contrôle | `workstations:manage` |
| `GET /api/audit/events` · `/verify` · `/stats` | traçabilité | `audit:read`, `audit:verify` |
| `GET /api/privacy/notice` · `/me` | information et droit d'accès | public / authentifié |

## 3. Chaîne de confiance d'une commande CRITICAL

```mermaid
sequenceDiagram
  autonumber
  actor Op as Chef de quart
  participant HMI as Poste (navigateur + clé ECDSA)
  participant API as Backend
  participant V as Coffre (vault.db)
  participant A as Audit (audit.db)
  Op->>HMI: login + mot de passe
  HMI->>API: POST /auth/login
  API->>A: LOGIN success
  API-->>HMI: session JWT (amr=[pwd], 30 min, révocable)
  Op->>HMI: "Dosage chlore = 1,5"
  HMI->>API: POST /stepup/challenge {action, params}
  API->>API: RBAC (scada:critical) + validation des bornes
  API-->>HMI: challenge_id, nonce, direction aléatoire, otp_required, params_hash (TTL 120 s)
  Op->>HMI: tourne la tête + saisit le code TOTP
  HMI->>HMI: digest = SHA-256(images)<br/>sig = ECDSA(challenge|nonce|action|params_hash|user|ts|digest)
  HMI->>API: POST /stepup/verify {images, otp, ts, workstation_id, sig}
  API->>API: défi consommé (usage unique), horodatage ±60 s
  API->>API: vérif. signature du poste (clé publique enregistrée)
  API->>V: gabarit du SEUL utilisateur (1:1) — déchiffrement AES-GCM (AAD)
  API->>API: score = moyenne des 3 meilleures images de face, vivacité (lacet), TOTP, politique CRITICAL (seuil 0,45)
  API->>A: STEPUP success {facteurs, score, seuil, dégradé?}
  API-->>HMI: jeton step-up (act, params_hash, amr, jti, 120 s)
  HMI->>API: POST /scada/commands + X-StepUp-Token
  API->>API: jeton ↔ action+params, jti non consommé → consommé
  API->>A: COMMAND_EXECUTED {params, amr, avant/après}
  API-->>HMI: exécutée
```

Chaque maillon et ce qu'il garantit :

| Maillon | Garantie |
|---|---|
| Mot de passe (bcrypt) | connaissance ; ouvre une session révocable côté serveur |
| Signature ECDSA du poste | **possession** d'un poste de la salle de contrôle (contre l'accès distant), **intégrité** des échantillons, lien au défi |
| Nonce + TTL + usage unique | **anti-rejeu** des requêtes d'authentification |
| Visage + défi de rotation aléatoire | **inhérence** + présence vivante |
| Fusion multi-instance (top-3 des images) | score stable, robuste aux images ratées, sans laisser une image chanceuse décider |
| TOTP (CRITICAL) | **possession** d'un objet personnel (téléphone), indépendant du poste et du visage |
| Politique adaptative | décision proportionnée au risque |
| Jeton lié à `action + params_hash`, `jti` à usage unique | *ce qui est validé est ce qui est exécuté*, pas de réutilisation |
| Journal chaîné | **imputabilité** et preuve a posteriori |

## 4. Gestion des identités, authentification, autorisation

- **Identification** : identifiant unique par personne. Les comptes partagés sont impossibles : le contrôle 1:N anti-doublon à l'enrôlement empêche une même personne d'avoir deux identités.
- **Authentification** : multi-facteurs et adaptative (cf. [01-cas-usage.md §3](01-cas-usage.md)). Les références d'authentification (*AMR*) sont portées dans le jeton (`amr` : `pwd`, `device`, `face`, `face_live`, `face_strict_live`, `otp`). Rapprochement avec NIST SP 800-63B : la session READ correspond à AAL1 ; LOW et HIGH à AAL2 (facteur de possession, la clé du poste, + biométrie liée à cet authentificateur physique) ; CRITICAL va au-delà d'AAL2 avec deux facteurs de possession (poste + TOTP), une biométrie vivante et un seuil renforcé. Il reste en dessous d'AAL3, faute d'authentificateur matériel certifié.
- **Autorisation** : RBAC avec 4 rôles et permissions fines (`app/security/rbac.py`). **Séparation des tâches** :
  - l'administrateur sécurité ne peut ni piloter l'usine ni lire ou altérer le journal ;
  - l'auditeur ne peut rien modifier ;
  - un administrateur ne peut pas modifier son propre compte.
- **Sessions** : JWT HS256 de 30 min avec un identifiant de session (`sid`) vérifié côté serveur. La révocation est immédiate (déconnexion, suspension, révocation).

## 5. Mécanismes cryptographiques et PKI

| Usage | Mécanisme | Détail |
|---|---|---|
| Clé maître (KEK) | 256 bits aléatoires | `data/keys/master.key` (droits 600) ou variable d'environnement ; en production : KMS/HSM |
| Séparation des clés | **HKDF-SHA256** | une sous-clé par usage : `biometric-template`, `totp-secret`, `jwt-hs256`, `audit-chain` |
| Gabarits au repos | **AES-256-GCM** | nonce aléatoire de 96 bits ; **AAD = subject_id\|modalité\|version du modèle** : un gabarit ne peut être ni déplacé vers une autre identité ni réinterprété (tag invalide) ; `key_id` stocké pour la rotation |
| Secret TOTP | AES-256-GCM | AAD = identifiant utilisateur |
| Mots de passe | bcrypt, coût 12 | politique de 12 caractères minimum et 3 classes ; comparaison à temps constant, même pour un utilisateur inconnu |
| Jetons | JWT HS256 | `iss`, `aud`, `exp`, `nbf`, `jti`, `typ` vérifiés |
| Authentificateur du poste | **ECDSA P-256 / SHA-256** (WebCrypto, `extractable=false`) | clé publique SPKI enregistrée par l'administrateur, révocable ; signature IEEE-P1363 convertie en DER côté serveur |
| Méthode alternative | TOTP (RFC 6238, HMAC-SHA1, 30 s) | fenêtre ±1 pas, réutilisation d'un même code interdite |
| Journal | HMAC-SHA256 chaîné | `hash_n = HMAC(K_audit, hash_{n-1} ‖ JSON canonique)` |
| Transport | **TLS** (PKI locale) | CA racine ECDSA P-256 (5 ans) → certificat serveur (397 jours, SAN `localhost`) ; HSTS ; CSP stricte |
| Intégrité des modèles | SHA-256 épinglé | `scripts/download_models.py` refuse un modèle altéré (chaîne d'approvisionnement) |

**Option PKI retenue** : PKI interne à deux niveaux pour TLS, et clés de poste enregistrées par empreinte, sans certificat client. Évolution prévue : certificats de poste émis par l'AC interne (mTLS), ou carte à puce opérateur stockant le gabarit (*match-on-card*), conformément à la recommandation CNDP de privilégier le support individuel.

## 6. Flux de données et frontières de confiance

1. Les échantillons bruts naissent dans le navigateur. Ils transitent **une seule fois** en TLS, sont décodés **en mémoire**, transformés en descripteurs, puis abandonnés. Le micro n'est jamais sollicité (`Permissions-Policy: microphone=()`).
2. Les descripteurs ne sortent jamais du serveur. L'API n'expose que des **métadonnées** du gabarit (modalité, version, qualité, date).
3. `vault.db` ne contient ni nom ni identifiant. Une copie isolée du coffre est inexploitable : elle est chiffrée, et la clé est ailleurs.
4. Le journal ne contient aucune donnée biométrique : seulement des décisions et des scores.
