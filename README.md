<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.svg">
    <img src="docs/assets/logo-light.svg" alt="SCADA-BioAuth" width="380">
  </picture>
</p>

<p align="center"><b>Authentification biométrique pour un SCADA de station d'eau</b></p>

---

> Projet final — Module *Confiance numérique et accès biométrique* — ENSET Mohammedia
> Cas d'usage : **authentification adaptative des opérateurs avant toute commande sensible sur le SCADA d'une station de traitement d'eau potable.**

*3 h du matin. Le curseur du taux de soude monte tout seul à l'écran : quelqu'un est connecté avec le compte d'un opérateur qui dort chez lui. Avec ce système, la commande n'aurait jamais été exécutée.*

Le système lie chaque commande critique à **une personne précise, présente et habilitée**, avec un niveau d'exigence proportionné au risque de la commande :

| Niveau | Exemples de commandes | Exigence |
|---|---|---|
| **READ** | consulter le tableau de bord, exporter l'historique | mot de passe |
| **LOW** | vitesse d'une pompe (plage sûre) | mot de passe + poste + visage ≥ 0,40, **fusion visage + empreinte**, empreinte digitale ou TOTP |
| **HIGH** | seuils d'alarme qualité | mot de passe + poste + visage **avec vivacité**, seul ou **fusionné avec l'empreinte**. En mode dégradé journalisé, TOTP seul ou empreinte digitale + TOTP |
| **CRITICAL** | dosage chimique, désinfection, bypass, distribution, capteurs | mot de passe + poste + **fusion visage + empreinte obligatoire** (score fusionné ≥ 0,56, visage vivant ≥ 0,40) + **code TOTP** ; aucun mode dégradé |

> La première version combinait visage et voix. Après échange avec l'encadrant, la reconnaissance vocale a été retirée. Le système est multimodal **visage + empreinte digitale**, avec une **fusion au niveau des scores** calibrée et évaluée ([docs/evaluation/FUSION_RESULTATS.md](docs/evaluation/FUSION_RESULTATS.md)). Le visage reste la modalité principale (vivacité, fusion multi-instance, seuil renforcé), et le TOTP est obligatoire en CRITICAL. Le détail est dans [docs/03-pipeline-biometrique.md](docs/03-pipeline-biometrique.md).

---

## 1. Fonctionnalités

- **Biométrie faciale** : YuNet (détection, 5 points) + SFace (vecteur 128-d), **vérification 1:1** uniquement. Le 1:N ne sert qu'au contrôle anti-doublon à l'enrôlement.
- **Empreinte digitale** par import d'un scan PNG ou BMP, avec descripteurs RootSIFT et validation géométrique des correspondances. Le serveur conserve le gabarit chiffré et refuse pendant 24 h un fichier déjà utilisé. La vérification de vivacité est propre au parcours facial.
- **Fusion multimodale visage + empreinte** (`app/biometrics/fusion.py`) : normalisation min-max, puis somme pondérée calibrée (w visage = 0,55). Un plancher visage empêche une fausse empreinte de passer avec n'importe quel visage, et le seuil CRITICAL exige les deux modalités. Sur le pli de test (LFW × FVC2002/2004) : FAR de 0,066 % (visage seul) à 0,016 % à FRR égal (0,48 %) ; EER moyen de 0,37 % à 0,16 % sur 20 appariements.
- **Fusion multi-instance au niveau des scores** : chaque défi capture une rafale de 10 images. Le score retenu est la **moyenne des 3 meilleures images de face**. Sur LFW, l'EER passe de 0,33 % (une image) à 0 %. Prendre la meilleure image seule triplerait au contraire le FAR (voir [l'évaluation](docs/evaluation/RESULTATS.md)).
- **Détection de vivacité active** : le serveur tire au hasard une rotation de tête (gauche ou droite). Le serveur vérifie ensuite la trajectoire du lacet, que les images sont toutes distinctes et que la même identité est présente sur toute la rafale.
- **Authentification cryptographique complémentaire** : chaque poste de contrôle possède une clé **ECDSA P-256 non exportable** (WebCrypto). Elle signe le défi, les paramètres de la commande et l'empreinte SHA-256 des images. Un attaquant distant muni d'identifiants volés ne peut donc pas commander l'usine (scénario Oldsmar).
- **Second facteur TOTP** (RFC 6238) : obligatoire pour les commandes CRITICAL, alternative pour LOW et mode dégradé pour HIGH. Un même code ne peut pas être réutilisé. Un code faux compte comme un échec (pas de force brute sans verrouillage).
- **Anti-rejeu** : nonce à usage unique d'une durée de vie de 120 s, lié à l'utilisateur, à la session, à l'action et aux **paramètres exacts**. Le jeton de renforcement est lui aussi à usage unique (`jti` consommé). L'horodatage est contrôlé.
- **RBAC avec séparation des tâches** : 4 rôles (opérateur, chef de quart, administrateur sécurité, auditeur/DPO). L'administrateur ne peut ni piloter l'usine ni lire l'audit.
- **Protection des données biométriques** : aucune image n'est conservée. Le gabarit est chiffré **AES-256-GCM** avec une AAD qui le lie à son titulaire. **3 bases séparées** : identité / coffre biométrique pseudonymisé / audit.
- **Journal d'audit infalsifiable** : chaînage HMAC-SHA256, avec une vérification en un clic par l'auditeur.
- **Cycle de vie complet** : création, information préalable (loi 09-08), enrôlement, suspension, réactivation, révocation (destruction immédiate du gabarit), effacement, rétention automatique.
- **Situations dégradées** : erreurs d'acquisition explicites (pas de visage, flou, plusieurs visages…), mode dégradé avec TOTP, verrouillage après 5 échecs.
- **TLS** avec PKI locale (CA + certificat serveur), en-têtes de sécurité (CSP stricte, HSTS, micro désactivé par `Permissions-Policy`…), limitation de débit.

## 2. Architecture

```
┌─────────────── Navigateur du poste de contrôle (frontend HTML/JS) ───────────────┐
│ caméra (images en mémoire) · clé ECDSA non exportable (IndexedDB) · saisie TOTP  │
└──────────────────────────────────────┬───────────────────────────────────────────┘
                                       │ HTTPS (TLS, PKI locale) · API REST JSON
┌──────────────────────────────────────▼───────────────────────────────────────────┐
│ app/api        routeurs REST, dépendances d'authentification, RBAC, schémas      │
│ app/services   orchestration : auth, enrôlement, step-up, cycle de vie           │
│ ├─ app/biometrics  BIOMÉTRIE : visage, vivacité, décodage, empreinte des images  │
│ ├─ app/decision    DÉCISION : politique adaptative par niveau de risque          │
│ ├─ app/security    SÉCURITÉ : AES-GCM/HKDF, JWT, TOTP, ECDSA poste, RBAC         │
│ ├─ app/storage     STOCKAGE : identity.db · vault.db (chiffré) · audit.db (chaîné)│
│ └─ app/scada       simulateur de la station (catalogue des commandes + criticité)│
└──────────────────────────────────────────────────────────────────────────────────┘
```

Détails : [docs/02-architecture.md](docs/02-architecture.md). La documentation interactive de l'API est servie à `/api/docs` (OpenAPI).

## 3. Installation (Windows / Linux / macOS)

Prérequis : **Python 3.11+** (testé avec 3.14) et une webcam pour la démonstration.

```bash
python -m venv .venv
# Windows : .venv\Scripts\activate     Linux/macOS : source .venv/bin/activate
pip install -r requirements.txt
python scripts/download_models.py      # ~38 Mo, empreintes SHA-256 vérifiées
```

Aucun compilateur n'est nécessaire : pas de dlib, l'inférence passe par OpenCV DNN, sur CPU.

## 4. Lancement

```bash
python run.py                    # http://localhost:8000  (localhost = contexte sécurisé : caméra + WebCrypto OK)
python run.py --port 8765        # si le port 8000 est déjà pris (Windows le réserve parfois)
# ou en HTTPS avec la PKI locale :
python scripts/gen_pki.py
certutil -user -addstore Root data\pki\ca.crt   # (Windows) faire confiance à la CA de démo
python run.py --https            # https://localhost:8443
```

Au **premier démarrage**, le mot de passe du compte `secadmin` est affiché **une seule fois** dans la console. Il doit être changé à la première connexion.

Comptes de démonstration (optionnel) :

```bash
python scripts/seed_demo.py      # cq.youssef (chef de quart), op.amina (opératrice), audit.salma (auditrice)
                                 # mot de passe : Demo-Passw0rd!2026
```

## 5. Démonstration pas à pas (soutenance)

1. **`secadmin`** → *Identités & enrôlement*.
   - Cliquez *Enregistrer ce navigateur* pour en faire le poste de contrôle `HMI-SALLE-01`. La clé privée est générée dans le navigateur et ne peut pas être exportée.
   - Cliquez *Enrôler* sur `cq.youssef`. Remettez la note d'information (09-08), puis capturez 5 vues de face. Le compte passe à « Actif ».
   - Importez aussi un scan d'empreinte de `cq.youssef` (*Empreinte digitale*) : la fusion visage + empreinte est **obligatoire** pour les commandes CRITICAL. Sans empreinte, le défi CRITICAL est refusé (`fusion_enrolment_required`).
   - Côté serveur, seul un gabarit chiffré est conservé, jamais d'image.
2. **`cq.youssef`** (chef de quart) → *Mes données* → *Authentificateur TOTP* → *Configurer*. Scannez le QR avec une application d'authentification, puis confirmez. C'est obligatoire pour les commandes CRITICAL.
3. **`cq.youssef`** → *Supervision SCADA* :
   - *Régler la vitesse d'une pompe* (**LOW**) : le visage suffit.
   - *Modifier un seuil d'alarme* (**HIGH**) : visage avec défi de rotation (gauche ou droite, tirée au hasard).
   - *Modifier la consigne de dosage* (**CRITICAL**) : méthode « Visage + empreinte » imposée, défi visage + nouveau scan d'empreinte + code TOTP. Le score fusionné s'affiche face au seuil de 0,56, le défi est signé par le poste, puis la commande est exécutée.
4. **Attaques à montrer** :
   - photo imprimée ou visage immobile → *vivacité refusée* ;
   - autre personne → score sous le seuil, refus, puis verrouillage après 5 échecs ;
   - visage correct mais sans TOTP sur une commande CRITICAL → refus ;
   - visage seul (sans empreinte) sur une commande CRITICAL → refus : la fusion est obligatoire ;
   - même mot de passe depuis un autre navigateur, non enregistré comme poste → *« la requête ne provient pas d'un poste de contrôle enregistré »* ;
   - `op.amina` (opératrice) tente une commande CRITICAL → refusée par le RBAC.
5. **Mode dégradé** (HIGH) : cochez *Mode dégradé : visage indisponible* et saisissez le TOTP. La décision est accordée et marquée « dégradée » dans l'audit. Ce mode n'existe pas en CRITICAL.
6. **`audit.salma`** → *Audit*.
   - Tous les évènements sont visibles, puis *Vérifier la chaîne* → intègre.
   - La falsification se détecte : modifiez une ligne de `data/audit.db` avec un éditeur SQLite, puis relancez la vérification → *« chaîne rompue à l'évènement #n »*.
7. **Révocation** (`secadmin`) → *Révoquer* : le gabarit et le secret TOTP sont détruits immédiatement et les sessions fermées.

### Démonstration avec une empreinte digitale

Dans **Identités & enrôlement**, ouvre le compte, fais acquitter la note d’information, puis importe un premier scan dans **Empreinte digitale**. Le premier gabarit active le compte. Tu peux aussi ajouter cette modalité à un compte déjà enrôlé par visage.

Dans **Supervision SCADA**, ouvre une commande LOW ou HIGH et choisis **Empreinte digitale**. Importe une autre capture du même doigt, puis clique sur **Signer et vérifier**. Pour HIGH, saisis également le code TOTP. Utilise des scans distincts à chaque essai. Pour un essai sans capteur, le [projet de référence](https://github.com/Hamza-Elbk/biometry_scada/blob/main/TESTER.md) propose un générateur d’images synthétiques.

## 6. Tests et évaluation

```bash
pip install -r requirements-dev.txt
pytest -q                                   # 45 tests : chaîne de confiance complète (rejeu, usurpation, photo, RBAC, fusion…)
python scripts/evaluate.py --lfw <dossier LFW>   # visage : FAR/FRR/EER, seuils, fusion multi-instance, robustesse
python scripts/evaluate_fusion.py --lfw <dossier LFW> --fvc <dossier des zip FVC>   # empreinte + fusion multimodale
```

Les résultats sont détaillés dans [docs/evaluation/RESULTATS.md](docs/evaluation/RESULTATS.md) (visage) et [docs/evaluation/FUSION_RESULTATS.md](docs/evaluation/FUSION_RESULTATS.md) (empreinte et fusion). Les zip FVC attendus sont `fvc2002_DB1_B.zip` … `fvc2004_DB3_B.zip`.

## 7. Documentation (base du rapport final)

| Document | Contenu |
|---|---|
| [01 — Cas d'usage](docs/01-cas-usage.md) | contexte, acteurs, scénarios normaux/dégradés, niveaux de sensibilité, justification de la biométrie, cycle de vie, données et conservation |
| [02 — Architecture et chaîne de confiance](docs/02-architecture.md) | composants, flux, séquence step-up, identités, cryptographie et PKI |
| [03 — Pipeline biométrique](docs/03-pipeline-biometrique.md) | choix des modalités, acquisition, prétraitement, extraction, comparaison, fusion multi-instance et multimodale, décision |
| [04 — Sécurité et vie privée](docs/04-securite-vie-privee.md) | menaces (STRIDE + attaques biométriques), contre-mesures, Privacy by Design, AIPD simplifiée |
| [Évaluation](docs/evaluation/RESULTATS.md) | protocole, FAR/FRR/EER, seuils, fusion, robustesse, dispersion, tests de sécurité |
| [Évaluation de la fusion](docs/evaluation/FUSION_RESULTATS.md) | empreinte seule, fusion visage + empreinte, comparaison des règles, usurpation, robustesse, graphiques |
| [05 — Conformité et audit](docs/05-conformite-audit.md) | matrice exigences → contrôles → preuves, cadre légal et normatif, risques résiduels |
| [06 — Limites et perspectives](docs/06-limites-perspectives.md) | limites et améliorations avant un déploiement réel |

## 8. Arborescence

```
app/            backend (FastAPI) — biometrics / decision / security / storage / scada / services / api
frontend/       interface web (HTML + JS natif, CSP stricte, aucune dépendance CDN)
scripts/        download_models · gen_pki · seed_demo · evaluate
tests/          tests unitaires et de bout en bout (pytest)
docs/           dossier technique et résultats d'évaluation
models/         modèles pré-entraînés (téléchargés, non versionnés)
data/           bases SQLite, clé maître, PKI (générés, non versionnés)
```

## 9. Avertissement

Il s'agit d'un prototype pédagogique. Le simulateur SCADA utilise des valeurs fictives. Un déploiement réel nécessiterait une **autorisation préalable de la CNDP** (délibération 478-2013) et la prise en compte du **moratoire CNDP sur la reconnaissance faciale** (D-97-2020, statut à vérifier). Il faudrait aussi une clé maître dans un HSM, une PKI d'entreprise et une évaluation PAD certifiée (ISO/IEC 30107-3). Voir [docs/06-limites-perspectives.md](docs/06-limites-perspectives.md).

*Modèles tiers : YuNet (MIT) et SFace (Apache-2.0), tous deux issus d'OpenCV Zoo.*
