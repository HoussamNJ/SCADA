# 05 — Conformité et audit

## 1. Matrice de correspondance : exigences → contrôles implémentés → preuves

### 1.1 Exigences du sujet (Projet final v2.0.0)

| Exigence | Contrôle implémenté | Preuve |
|---|---|---|
| ≥ 2 modalités, pertinence et limites justifiées | **visage** (SFace, modalité principale, vivacité) + **empreinte digitale** (RootSIFT + RANSAC). La voix, implémentée en v1, a été retirée avec l'accord de l'encadrant (clonage vocal temps réel, FRR 39 % en bruit industriel) | `app/biometrics/face.py`, `fingerprint.py` ; [03 §1](03-pipeline-biometrique.md) |
| Enrôlement, extraction, vérification 1:1, décision | API d'enrôlement et de step-up | `enrolment_service.py`, `stepup_service.py` ; `test_enrolment_requires_notice_then_activates` |
| 1:N facultatif, contrôlé, justifié | 1:N **limité à l'anti-doublon à l'enrôlement** | `_duplicate_check` ; `test_duplicate_identity_rejected` |
| Calcul de scores et décision | cosinus (visage), correspondances validées (empreinte), score fusionné, politique par niveau | `stepup_service`, `biometrics/fusion.py`, `decision/policy.py` ; `test_policy_matrix` |
| Fusion et évaluation de son apport | **fusion multimodale visage + empreinte** au niveau des scores (min-max + somme pondérée calibrée, plancher visage), comparée au visage seul, à l'empreinte seule et aux règles somme, max, min, ET, OU, avec séparation calibration / test ; **fusion multi-instance** (top-3) pour le visage | [fusion](evaluation/FUSION_RESULTATS.md) ; [évaluation §3](evaluation/RESULTATS.md) ; `test_multimodal_fusion_face_and_fingerprint` |
| Cycle de vie des références (enrôlement, consultation autorisée, mise à jour, révocation, suppression) | endpoints admin ; consultation limitée aux **métadonnées** | `routers/admin.py`, `lifecycle_service.py` ; `test_revocation_destroys_templates` |
| Authentification cryptographique complémentaire | clé ECDSA P-256 non exportable par poste, signature du défi et des échantillons | `security/workstation.py`, `frontend/js/workstation.js` ; `test_tampered_samples_break_signature` |
| RBAC | 4 rôles, permissions, séparation des tâches | `security/rbac.py`, `api/deps.py` ; `test_rbac` |
| Protection contre le rejeu | nonce à usage unique et TTL, `jti` consommé, horodatage, liaison aux paramètres | `test_critical_command_full_chain_and_replays` |
| Journalisation (enrôlement, tentatives, décisions, admin, révocations) | `audit.record` sur chaque évènement | `test_audit_trail_complete_and_intact` |
| Refus, erreurs d'acquisition, situations dégradées | codes d'erreur explicites, mode dégradé, verrouillage | `core/errors.py` ; `test_low_and_degraded_modes`, `test_lockout_after_failures` |
| Méthode alternative non biométrique | TOTP RFC 6238 (auto-enrôlement) : alternative en LOW, dégradé en HIGH, second facteur obligatoire en CRITICAL | `security/totp.py` ; `test_low_and_degraded_modes` |
| Séparation données brutes / descripteurs | bruts en mémoire uniquement ; descripteurs dans `vault.db` | `biometrics/samples.py`, `storage/vault.py` |
| Chiffrement des descripteurs au repos | AES-256-GCM + AAD | `security/crypto.py` ; `test_vault_encrypts_and_detects_tampering` |
| Protection des communications | TLS (PKI locale), HSTS, CSP | `scripts/gen_pki.py`, `run.py --https`, `main.py` ; `test_security_headers` |
| Politique de suppression et révocation | destruction à la révocation, rétention automatique | `lifecycle_service.py` (`revoke`, `run_retention`) |
| Journalisation des accès biométriques, auditabilité | journal chaîné HMAC + vérification | `storage/audit.py`, `GET /api/audit/verify` |
| Minimisation, pseudonymisation | vecteur moyen unique, `subject_id` UUID, rôles non biométriques | `storage/models.py`, `vault.py` |
| Loi 09-08, CNDP, RGPD | cf. §2 | note d'information `GET /api/privacy/notice` |
| Architecture modulaire, REST, séparation biométrie / sécurité / stockage / décision | monolithe structuré FastAPI | [02](02-architecture.md) |
| Métriques FAR, FRR, EER, analyse des seuils, biais, robustesse | `scripts/evaluate.py` (visage, LFW) et `scripts/evaluate_fusion.py` (empreinte FVC2002/2004 et fusion) ; biais démographique non mesurable sur LFW (limite documentée), dispersion par sujet mesurée | [évaluation](evaluation/RESULTATS.md), [fusion](evaluation/FUSION_RESULTATS.md) |
| Git, tests, CI recommandée | dépôt Git, 45 tests pytest | `tests/`, `.github/workflows/ci.yml` |

### 1.2 Conditions de la CNDP (délibération 478-2013) et du dossier de cadrage

| Exigence légale | Mise en œuvre | Preuve |
|---|---|---|
| Justifier l'insuffisance des alternatives | comparatif des méthodes | [01 §4](01-cas-usage.md) |
| Pas de donnée à l'état brut | extraction du descripteur puis abandon immédiat | `samples.py` (aucune écriture disque) ; `raw_samples_stored=False` dans l'audit |
| Authentification, pas identification | 1:1 ; 1:N limité à l'anti-doublon | `stepup_service._face` (gabarit du seul utilisateur) |
| Base centrale = exception justifiée | site très sensible ; base chiffrée et pseudonymisée ; carte à puce en perspective | [06](06-limites-perspectives.md) |
| Limiter aux personnes concernées | seuls `operator` et `shift_supervisor` sont enrôlables | `_precheck` → `biometrics_not_needed` |
| Suppression en fin d'habilitation | révocation, plus expiration d'habilitation entraînant la suspension | `revoke`, `clearance_expires_at` |
| Information des personnes | note versionnée, acquittement **bloquant** avant l'enrôlement, journalisé | `acknowledge_notice`, `notice_required` |
| Droits d'accès | page « Mes données » (identité, métadonnées des gabarits, évènements) | `GET /api/privacy/me` |
| Sécurité et confidentialité | AES-GCM, TLS, RBAC, journaux chaînés | ci-dessus |

## 2. Cadre légal et normatif applicable

| Texte / norme | Portée pour le projet | Position |
|---|---|---|
| **Loi 09-08** (protection des personnes physiques à l'égard des données personnelles) | données biométriques = **sensibles** (art. 1) ; autorisation préalable (art. 12) ; information (art. 5) ; droits d'accès, de rectification et d'opposition (art. 7-9) ; sécurité (art. 23) ; sanctions (art. 55 et s.) | conforme sur le plan technique ; **autorisation à demander** |
| **Délibération CNDP 478-2013** — contrôle d'accès biométrique | admissible pour une installation sensible à circulation restreinte et à enjeu majeur de sécurité | cas d'usage éligible |
| **Délibération CNDP D-97-2020** — moratoire reconnaissance faciale | **risque juridique principal** depuis le passage au visage seul (statut à vérifier) | usage 1:1 volontaire, non surveillance ; TOTP en alternative pour LOW/HIGH ; repli : empreinte *match-on-card* |
| **Loi 05-20** (cybersécurité) et DGSSI | station d'eau = infrastructure d'importance vitale ; contrôle d'accès renforcé, traçabilité | journal, MFA, séparation des tâches |
| **RGPD** (art. 9, 25, 32, 35) | applicable seulement si l'exploitant ou ses données relèvent de l'UE ; utilisé comme référentiel de bonnes pratiques (Privacy by Design, AIPD) | AIPD simplifiée réalisée |
| **ISO/IEC 27001 / 27002:2022** | 5.15 contrôle d'accès, 5.17 informations d'authentification, 5.18 droits d'accès, 8.2 droits privilégiés, 8.5 authentification sécurisée, 8.15 journalisation, 8.24 cryptographie, 5.34 vie privée | contrôles correspondants implémentés |
| **ISO/IEC 24745** — protection des informations biométriques | confidentialité, intégrité, renouvelabilité des références | confidentialité et intégrité : oui ; renouvelabilité : partielle (ré-enrôlement possible, gabarit non annulable) |
| **ISO/IEC 30107-1/-3** — détection d'attaque par présentation | méthode PAD et évaluation APCER/BPCER | PAD actif implémenté ; **évaluation 30107-3 non réalisée** |
| **ISO/IEC 19795-1** — évaluation des performances biométriques | protocole FAR/FRR/EER, FTE/FTA | suivi dans `scripts/evaluate.py` |
| **NIST SP 800-63B** | niveaux AAL, biométrie toujours liée à un authentificateur physique | biométrie liée à la clé du poste (AAL2+) |
| **IEC 62443-3-3** (cybersécurité industrielle) | SR 1.1 identification et authentification des humains, SR 1.2 dispositifs, SR 2.1 autorisation, SR 2.8 événements auditables, SR 3.1 intégrité des communications | couvert pour la couche HMI ; l'automate (PLC) reste hors périmètre |

## 3. Synthèse d'audit

**Points forts**
- Chaîne de confiance complète et **testée automatiquement** : 45 tests, dont les scénarios d'attaque (rejeu, injection, imposteur, photo statique, TOTP volé ou réutilisé, accès distant, élévation de privilèges, falsification du journal).
- Données biométriques jamais conservées brutes ; gabarits chiffrés, liés à leur titulaire et pseudonymisés.
- Imputabilité : chaque commande exécutée est journalisée avec la personne, les facteurs, les scores, le poste, les paramètres avant et après, le tout dans un journal chaîné vérifiable.
- Performances mesurées sur des jeux publics. L'apport de la fusion multi-instance est démontré (EER de 0,33 % à 0 %), ainsi que le piège de la règle « max ».
- Fusion visage + empreinte calibrée sur un pli et mesurée sur l'autre. Sur le pli de test : FAR de 0,066 % à 0,016 % par rapport au visage seul, à FRR égal (0,48 %). EER moyen de 0,37 % à 0,16 % sur 20 appariements. Le risque d'usurpation par fausse empreinte est mesuré (53,5 % sans plancher) et corrigé par le plancher visage (0,44 %).

**Écarts / risques résiduels**

| # | Risque résiduel | Gravité | Traitement recommandé |
|---|---|---|---|
| R1 | Clé maître sur disque (fichier 600) | élevée en production | KMS / HSM, rotation des clés (`key_id` prévu) |
| R2 | PAD actif seulement (pas de PAD passif, pas d'évaluation 30107-3) | moyenne | PAD passif (texture, profondeur, IR), campagne APCER/BPCER |
| R3 | Deepfake vidéo injecté (caméra virtuelle sur poste compromis) | moyenne (en hausse) | PAD passif, capteur IR / profondeur, attestation du poste et de la caméra |
| R4 | Évaluation sur données publiques non représentatives du site | moyenne | campagne interne (consentie) avec les webcams réelles |
| R5 | Base centrale de gabarits | moyenne (CNDP) | *match-on-card* (carte de l'opérateur) |
| R6 | Le chaînage du journal ne protège pas contre un attaquant détenant la clé maître | faible | ancrage périodique du hash de tête (WORM, horodatage qualifié RFC 3161) |
| R7 | Biais démographique du visage non mesuré | modérée | évaluation sur jeu équilibré (RFW/BFW), suivi des taux par groupe, alternative TOTP |
| R8 | Clé de poste enregistrée sans attestation matérielle | faible | WebAuthn / TPM avec attestation |
| R9 | Une seule modalité biométrique (écart au sujet) ; moratoire CNDP sur le visage | moyenne | TOTP obligatoire en CRITICAL ; empreinte *match-on-card* en seconde modalité si la CNDP l'exige |
