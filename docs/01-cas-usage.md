# 01 — Cas d'usage : authentification biométrique des opérateurs d'un SCADA de station d'eau

## 1. Contexte et finalité

Un SCADA (*Supervisory Control And Data Acquisition*) supervise et pilote les équipements physiques d'une station de traitement d'eau potable : pompes, vannes, dosage de réactifs, capteurs de qualité. L'eau brute traverse plusieurs étapes (captage, dégrillage, coagulation-floculation, décantation, filtration, désinfection, distribution). À chaque étape, le SCADA règle des consignes.

**Problème.** L'accès à ces systèmes repose souvent sur des comptes partagés ou des mots de passe, qui se prêtent et se volent. Une commande malveillante ou erronée agit sur le **monde physique**. En cas d'incident, on ne sait pas quelle **personne** a réellement agi. Les attaques d'Oldsmar (2021, accès distant TeamViewer partagé, soude ×111) et d'Aliquippa (2023, automate avec mot de passe par défaut) ont exploité exactement cette faiblesse : *le système faisait confiance à un accès, pas à une personne*.

**Finalité du traitement.** Garantir que chaque commande sensible du SCADA est exécutée **par l'opérateur habilité lui-même, présent au poste de la salle de contrôle**, avec un niveau d'exigence proportionné au risque de la commande. Le but est l'**imputabilité**.

**Ressources protégées.** Ce sont les commandes du SCADA, classées par criticité (table 2.1 du dossier de cadrage), implémentées dans `app/scada/plant.py` :

| Catégorie | Opération (action API) | Pourquoi c'est critique | Niveau |
|---|---|---|---|
| Dosage chimique | `dosing.set_setpoint` | rend l'eau toxique/corrosive ou supprime la désinfection | **CRITICAL** |
| Désinfection | `disinfection.set` | laisse passer des pathogènes vers le réseau | **CRITICAL** |
| Contournement | `bypass.set` | de l'eau non traitée part en distribution | **CRITICAL** |
| Distribution | `distribution.set` | envoie vers la ville une eau hors normes | **CRITICAL** |
| Surveillance | `sensor.set_enabled` | rend le système aveugle au danger | **CRITICAL** |
| Seuils | `alarm.set_threshold` | masque un dépassement réel | **HIGH** |
| Réglage simple | `pump.set_speed` (30–90 %) | impact limité et réversible | **LOW** |
| Consultation | `dashboard.read`, `history.export` | aucun effet physique | **READ** |

Les **limites d'ingénierie** (bornes des consignes) restent appliquées même pour un utilisateur authentifié : l'authentification ne remplace pas la sûreté de fonctionnement.

## 2. Acteurs

| Acteur | Rôle RBAC | Biométrie | Droits |
|---|---|---|---|
| Opérateur de quart | `operator` | visage (+ TOTP) | READ, LOW, HIGH |
| Chef de quart | `shift_supervisor` | visage + TOTP | READ, LOW, HIGH, **CRITICAL** |
| Administrateur sécurité | `security_admin` | **non** (minimisation) — mot de passe + TOTP | identités, enrôlement, révocation, postes, rétention. **Ne pilote pas l'usine, ne lit pas l'audit** |
| Auditeur / DPO | `auditor` | **non** — mot de passe + TOTP | lecture et vérification du journal, lecture du SCADA |
| Poste de contrôle (HMI) | — | — | authentificateur matériel (clé ECDSA non exportable) |
| Attaquant | — | — | distant (identifiants volés), interne non habilité, présentation frauduleuse (photo, vidéo) |

## 3. Niveaux de sensibilité et exigences d'authentification

La politique adaptative est codée dans `app/decision/policy.py` :

| Niveau | Facteurs requis (mode nominal) | Mode dégradé |
|---|---|---|
| READ | mot de passe (session) | — |
| LOW | mot de passe + signature du poste + **visage** (score fusionné ≥ 0,40) | TOTP (méthode alternative) |
| HIGH | mot de passe + poste + **visage avec vivacité** (défi de rotation aléatoire) | TOTP, marqué « dégradé » |
| CRITICAL | mot de passe + poste + **visage vivant au seuil renforcé (≥ 0,45) + code TOTP** | **aucun** |

**Une commande CRITICAL n'est jamais accessible sans le visage vivant de l'opérateur** : sinon l'imputabilité disparaît. Elle n'est jamais accessible non plus sans un second facteur indépendant (TOTP, possession) : la biométrie seule ne suffit pas pour les commandes à impact sanitaire.

## 4. Pourquoi la biométrie (et pas une alternative) ?

La question posée par le SCADA n'est pas « quel compte se connecte ? » mais « **cette personne précise, habilitée et présente, est-elle l'auteur de cette commande ?** ».

| Méthode | Lie à une personne ? | Résiste au vol ? | Résiste au prêt ? |
|---|---|---|---|
| Mot de passe / compte partagé | non | non | non |
| Badge / carte à puce | non | faible | non |
| OTP sur téléphone | non | moyen | non |
| Certificat sur clé USB | non | moyen | non |
| **Biométrie + vivacité + mot de passe + poste** | **oui** | **oui** | **oui** |

**Pourquoi le visage, et pourquoi une seule modalité ?**
- **Matériel déjà présent** (webcam du poste), sans contact : il est compatible avec les gants et le casque, ce qui n'est pas le cas de l'empreinte.
- La **voix a été retirée** après échange avec l'encadrant. Le clonage vocal en temps réel la rend obsolète comme facteur d'authentification en 2026, et elle échouait en milieu bruyant. Le détail est dans [03 §1.2](03-pipeline-biometrique.md).
- **Sécurité proportionnée** sans seconde biométrie : visage seul pour les commandes réversibles, visage vivant pour HIGH, puis visage vivant au seuil renforcé **et** TOTP pour CRITICAL. Tromper à la fois le défi de rotation aléatoire, le poste enregistré et le téléphone de l'opérateur est beaucoup plus difficile que tromper une seule biométrie.

**Nécessité et proportionnalité.**
- Seules les personnes qui pilotent l'usine sont enrôlées : l'administrateur et l'auditeur ne le sont pas.
- La vérification se fait en 1:1, jamais en identification de masse.
- Aucune donnée brute n'est conservée.
- La biométrie n'est exigée que pour les commandes à effet physique ; la consultation se fait par mot de passe.
- Une alternative non biométrique (TOTP) existe pour les situations où la biométrie est impossible.

## 5. Scénarios

### 5.1 Scénarios nominaux
1. **Enrôlement.** L'administrateur crée l'identité et remet la note d'information (enregistrée avec sa version). Il capture 5 vues de face. Le serveur contrôle la qualité et la cohérence, puis l'**absence de doublon (1:N)**. Il chiffre le gabarit et détruit les images. Le compte passe à « Actif ». L'opérateur active ensuite son TOTP dans « Mes données », ce qui est requis pour les commandes CRITICAL.
2. **Consultation.** Connexion par mot de passe, tableau de bord et export (READ).
3. **Commande LOW.** Le serveur émet un défi, l'opérateur montre son visage, le poste signe, la vérification 1:1 aboutit et la commande est exécutée.
4. **Commande CRITICAL.** Le serveur émet un défi lié aux **paramètres exacts** (ex. chlore = 1,5 mg/L). L'opérateur tourne la tête dans la direction tirée au sort et saisit son code TOTP. Le poste signe le défi et l'empreinte des images. Le serveur vérifie la signature, calcule le score (moyenne des 3 meilleures images de face), puis la vivacité. Il vérifie le TOTP et applique la politique CRITICAL (seuil 0,45). Il émet un jeton à usage unique de 120 s, et la commande est exécutée et journalisée.

### 5.2 Scénarios dégradés et refus
| Situation | Comportement |
|---|---|
| Visage non détecté, flou, mal éclairé, plusieurs personnes | erreur d'acquisition explicite (code `no_face`, `face_blurry`, `multiple_faces`…), non comptée comme échec d'authentification |
| Port d'un masque intégral, caméra en panne | LOW : TOTP (alternative) ; HIGH : mode dégradé TOTP, décision marquée `degraded` dans l'audit ; CRITICAL : refus, il faut faire appel à un chef de quart disponible |
| CRITICAL sans TOTP ou avec un TOTP faux / déjà utilisé | refus motivé, compteur d'échecs incrémenté |
| Score insuffisant / vivacité échouée | refus motivé, compteur d'échecs incrémenté |
| 5 échecs | compte verrouillé 15 min (`ACCOUNT_LOCKED`), déverrouillage par l'administrateur |
| Requête ne provenant pas d'un poste enregistré | refus (`workstation_required`) |
| Défi expiré ou déjà utilisé / jeton rejoué | refus (`replay_detected`), évènement `REPLAY_ATTEMPT` |
| Jeton utilisé pour d'autres paramètres | refus (`stepup_mismatch`) |
| Modèle biométrique indisponible | erreur 503 `service_degraded` ; seul le mode TOTP reste possible pour LOW/HIGH |
| Habilitation expirée | suspension automatique à la connexion |

## 6. Cycle de vie de l'identité numérique

```
 création ──► information 09-08 ──► enrôlement visage ──► ACTIF ◄──► SUSPENDU
 (pending)                          (1:N anti-doublon)      │        (temporaire, gabarit conservé)
                                                            ▼
                                               RÉVOQUÉ (fin d'habilitation : gabarit + TOTP détruits,
                                                        sessions fermées) ──► EFFACÉ (anonymisation)
```
Endpoints : `POST /api/admin/users`, `/notice`, `/enrol/face`, `/suspend`, `/reactivate`, `/unlock`, `/revoke`, `DELETE /api/admin/users/{id}`, `DELETE .../templates/{modalité}` (mise à jour / ré-enrôlement).

## 7. Données personnelles traitées

| Catégorie | Exemple | Localisation | Protection | Conservation |
|---|---|---|---|---|
| Identité professionnelle | identifiant, nom, rôle, habilitation | `identity.db` | accès RBAC | durée de l'emploi ; anonymisée après révocation + effacement |
| Authentifiants | hash bcrypt (coût 12), secret TOTP | `identity.db` | bcrypt ; TOTP chiffré AES-GCM | jusqu'à révocation |
| **Gabarits biométriques** (données sensibles) | vecteur 128-d (visage) | `vault.db` (base séparée) | AES-256-GCM, AAD = sujet/modalité/modèle ; indexés par **pseudonyme** (UUID) | durée de l'habilitation ; **destruction immédiate à la révocation** |
| Échantillons bruts | images | **mémoire du serveur uniquement** | jamais écrits sur disque | < 1 s (durée de la requête) |
| Journal d'audit | horodatage, action, décision, scores, IP | `audit.db` | chaînage HMAC | 365 jours (paramétrable) |
| Défis / jetons | nonce haché, jti | `identity.db` | — | 24 h |

## 8. Contraintes légales et éthiques (synthèse — détail dans [05-conformite-audit.md](05-conformite-audit.md))

- **Loi 09-08** : les données biométriques sont des données sensibles. Le traitement exige l'**autorisation préalable de la CNDP** et le respect des droits d'information, d'accès, de rectification et d'opposition.
- **Délibération CNDP n° 478-2013** (contrôle d'accès biométrique) : admissible pour une installation sensible à enjeu majeur de sécurité. Les conditions sont les suivantes : justifier l'insuffisance des alternatives, pas de donnée brute, authentification plutôt qu'identification, population limitée, suppression en fin d'habilitation, information des personnes.
- **Loi 05-20** (cybersécurité) : une station d'eau est une infrastructure d'importance vitale, soumise à un contrôle d'accès renforcé (DGSSI).
- **Point de vigilance majeur** : la CNDP a adopté un moratoire sur la reconnaissance faciale (délibération D-97-2020, prolongée ; statut à vérifier). Le système reposant désormais sur **le visage seul**, ce point est le **premier risque juridique du projet**. Les arguments à faire valoir sont les suivants :
  - vérification **1:1** volontaire et consciente (l'opérateur se présente lui-même), et non identification à distance ;
  - population restreinte d'opérateurs habilités ;
  - infrastructure d'importance vitale ;
  - aucune image conservée ;
  - alternative TOTP disponible pour LOW et HIGH.

  Le dispositif se présente comme un **contrôle d'accès aux postes de la salle de contrôle**, et non comme de la surveillance. Si le moratoire s'appliquait, la solution de repli serait l'empreinte digitale en *match-on-card* ([06](06-limites-perspectives.md)).
- **Éthique** : le biais démographique du visage **n'a pas pu être mesuré** sur LFW. C'est un risque ouvert, documenté dans l'évaluation, avec un plan de mesure. Une alternative non biométrique existe pour les personnes ne pouvant pas utiliser la biométrie. Il n'y a ni usage secondaire (pas de pointage, pas de suivi de productivité) ni identification à la volée.

> *Formulation retenue* : ce dispositif relève des traitements que la CNDP peut autoriser au titre de la délibération 478-2013, sous réserve d'une demande d'autorisation préalable et du respect des conditions de proportionnalité et de sécurité. Dans un cadre pédagogique, nous démontrons que l'architecture satisfait ces conditions ; l'autorisation effective relèverait de la CNDP lors d'un déploiement réel.
