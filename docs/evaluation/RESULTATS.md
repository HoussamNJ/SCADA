# Évaluation et validation

Résultats reproductibles :

```bash
python scripts/evaluate.py --lfw <LFW>
```

Le script produit `results.json`, `scores.npz` et les figures de ce dossier, en environ 1 minute sur CPU (graine aléatoire 42).

Ce document porte sur le **visage**. L'empreinte digitale et la **fusion multimodale visage + empreinte** sont évaluées dans [FUSION_RESULTATS.md](FUSION_RESULTATS.md) (`scripts/evaluate_fusion.py`, LFW × FVC2002/2004).

## 1. Protocole biométrique (inspiré de l'ISO/IEC 19795-1)

| | Visage |
|---|---|
| Jeu de données | **LFW** (Labeled Faces in the Wild) : photos de presse non contraintes (pose, éclairage, expression, âge) |
| Sujets | 150 identités (≥ 5 photos, ordre alphabétique) |
| Enrôlement | **3** photos → gabarit moyen normalisé L2 (identique à la production) |
| Sondes | jusqu'à 6 photos par sujet, distinctes de celles de l'enrôlement |
| Comparaisons (1 image) | **610 authentiques / 90 890 imposteurs** (chaque sonde contre chacun des 150 gabarits) |
| Moteur | le code de production (`app/biometrics/face.py` : YuNet + SFace) |
| Échecs d'acquisition (FTA) | 0 % sur les images nominales ; 0,3 % avec occultation du bas du visage |

**Fusion multi-instance.** Le système n'utilise qu'une modalité. La fusion évaluée combine **plusieurs images du même visage** au niveau des scores (ISO/IEC TR 24722 : *multi-instance*). Chaque groupe d'images d'un sujet est comparé à tous les gabarits, et les scores du groupe sont combinés :

| Règle | Définition |
|---|---|
| Moyenne de k | moyenne des scores de k images |
| **Top-3 sur 6 (production)** | moyenne des 3 meilleurs scores parmi 6 images. C'est la règle de `stepup_service._face` (`MULTI_FRAME_TOP_K = 3`) |
| Max sur 6 | meilleur score parmi 6 images (règle naïve, utilisée dans la première version) |

## 2. Résultats : une image (référence)

| EER | Seuil à l'EER | d′ | FRR à FAR = 0,1 % | FRR à FAR = 0,01 % | Score imposteur max |
|---|---|---|---|---|---|
| **0,33 %** | 0,343 | 7,2 | 0,49 % (seuil 0,379) | 0,98 % (seuil 0,448) | 0,489 |

| Seuil configuré | Usage | FAR | FRR |
|---|---|---|---|
| **0,40** (`FACE_THRESHOLD`) | LOW / HIGH | **0,039 %** (35 / 90 890) | **0,49 %** |
| **0,45** (`FACE_THRESHOLD_CRITICAL`) | CRITICAL | **0,009 %** (8 / 90 890) | **1,15 %** |

![Distributions des scores](distributions.png)

## 3. Apport de la fusion multi-instance

![Courbes DET](det.png)

| Règle | Authentiques / imposteurs | EER | d′ | FAR / FRR à 0,40 | FAR / FRR à 0,45 |
|---|---|---|---|---|---|
| 1 image | 610 / 90 890 | 0,33 % | 7,2 | 0,039 % / 0,49 % | 0,009 % / 1,15 % |
| Moyenne de 2 | 1 164 / 173 436 | 0,01 % | 8,3 | 0,013 % / 0,34 % | 0,003 % / 0,69 % |
| Moyenne de 3 | 1 343 / 200 107 | **0,00 %** | 8,8 | 0,013 % / **0 %** | 0,001 % / 0,45 % |
| **Top-3 sur 6 (production)** | 59 / 8 791 | **0,00 %** | **9,9** | 0,034 % / **0 %** | 0,011 % / **0 %** |
| Max sur 6 | 59 / 8 791 | 0,00 % | 9,6 | **0,102 %** / 0 % | 0,034 % / 0 % |

Ce que montre le tableau :
- **Moyenner plusieurs images réduit le bruit d'une image isolée** (pose, flou, expression). La séparation des distributions passe de d′ = 7,2 à d′ = 8,8 avec 3 images. Le FRR tombe à 0 % au seuil standard, sans hausse du FAR.
- **La règle « max » est un piège.** Elle donne les meilleurs scores aux authentiques, mais aussi aux imposteurs : à seuil égal, le FAR est **3 fois plus élevé** qu'avec la règle de production. La première version du code utilisait cette règle, d'où son remplacement.
- La **règle de production (top-3 sur 6)** combine les deux avantages. Les 3 meilleures images éliminent celles qui sont ratées (tête tournée, flou de mouvement), et la moyenne empêche qu'une image chanceuse décide seule. C'est la meilleure séparation mesurée (d′ = 9,9), avec 0 % de faux rejets aux deux seuils.
- **Réserve** : seuls 59 sujets ont 6 sondes ou plus, ce qui donne 8 791 comparaisons d'imposteurs. La résolution du FAR est donc d'environ 10⁻⁴. Dans la rafale réelle, les images se suivent à quelques centaines de millisecondes : elles sont **plus corrélées** que des photos LFW distinctes. Le gain réel est donc **inférieur** à celui mesuré ici. Il reste positif, puisqu'il élimine les images floues ou tournées.

## 4. Analyse des seuils

![FAR/FRR en fonction du seuil](thresholds.png)

| Seuil | FAR (1 image) | FRR (1 image) | FAR (top-3 sur 6) | FRR (top-3 sur 6) |
|---|---|---|---|---|
| 0,30 | 1,25 % | 0,16 % | 1,68 % | 0 % |
| 0,34 | 0,36 % | 0,33 % | 0,43 % | 0 % |
| 0,38 | 0,092 % | 0,49 % | 0,068 % | 0 % |
| **0,40 (LOW / HIGH)** | **0,039 %** | **0,49 %** | **0,034 %** | **0 %** |
| 0,42 | 0,019 % | 0,49 % | 0,023 % | 0 % |
| 0,44 | 0,013 % | 0,82 % | 0,011 % | 0 % |
| **0,45 (CRITICAL)** | **0,009 %** | **1,15 %** | **0,011 %** | **0 %** |
| 0,48 | 0,001 % | 1,48 % | 0 % | 0 % |
| 0,50 | 0 % | 1,97 % | 0 % | 0 % |
| 0,56 | 0 % | 4,10 % | 0 % | 1,69 % |

Justification des seuils :
- Pour une infrastructure vitale, on vise un **FAR ≤ 0,1 %** (un imposteur accepté pour mille tentatives au plus). Le seuil **0,40** donne un FAR de 0,04 %, soit 2,5 fois mieux que cet objectif, avec moins de 0,5 % de faux rejets.
- Pour **CRITICAL**, le seuil **0,45** divise le FAR par 4 environ (FAR ≈ 10⁻⁴) pour un FRR encore faible. Il n'est pas le seul verrou : le **TOTP obligatoire** ajoute un facteur de possession indépendant. Un imposteur doit à la fois franchir 0,45 avec un visage vivant, détenir le téléphone de l'opérateur et utiliser un poste enregistré.
- Le seuil **1:N anti-doublon** (0,55) est nettement plus élevé que les seuils 1:1. Une recherche dans N gabarits multiplie en effet par environ N la probabilité d'une fausse correspondance. Aucun imposteur ne dépasse 0,49 sur LFW.

## 5. Robustesse (seuil 0,40, sondes dégradées, gabarits propres, 1 image)

| Dégradation | FTA | EER | FAR | FRR |
|---|---|---|---|---|
| Nominal | 0 % | 0,33 % | 0,039 % | 0,49 % |
| Flou gaussien σ = 2,5 | 0 % | 0,49 % | 0,026 % | 2,1 % |
| Sous-exposition γ = 2,2 | 0 % | 0,66 % | 0,026 % | 1,6 % |
| JPEG qualité 10 | 0 % | 0,98 % | 0,033 % | 3,0 % |
| Occultation du bas du visage (masque) | 0,3 % | 0,70 % | 0,035 % | 1,8 % |

Les dégradations font surtout **monter le FRR**, et pas le FAR : le système échoue « du côté sûr ». En production, la fusion multi-instance et la possibilité de relancer un défi absorbent l'essentiel de ces faux rejets. Si le visage est vraiment impossible (masque intégral, caméra en panne), le mode dégradé TOTP est disponible pour HIGH. Il est journalisé, et volontairement absent pour CRITICAL.

## 6. Dispersion par sujet et biais

| Indicateur (seuil 0,40, 1 image) | Valeur |
|---|---|
| Score authentique moyen par sujet : médiane / 5e centile | 0,740 / 0,629 |
| Sujets ayant au moins un faux rejet | 3 sur 150 |
| Pire sujet | FRR 50 % (la moitié de ses sondes rejetées) |
| Sujets dont au moins une sonde dépasse 0,40 contre un autre gabarit | 24 sur 150 (35 fausses acceptations au total) |

Les erreurs ne sont **pas réparties uniformément**. Quelques sujets concentrent les faux rejets (*goats*, dans la terminologie de Doddington), et les fausses acceptations se concentrent sur quelques paires de visages proches. C'est un argument pour le suivi des taux d'erreur **par personne** en exploitation : un opérateur souvent rejeté doit être ré-enrôlé, ou avoir un seuil individualisé.

**Biais démographique : non mesuré.** LFW ne fournit pas d'attributs démographiques fiables, et sa population est déséquilibrée (majorité d'hommes à peau claire). Il faut donc considérer ce biais comme un **risque ouvert**. La littérature (NIST FRVT, partie 3) documente des écarts de FAR et de FRR selon l'origine et le sexe pour la plupart des modèles. Le traitement est décrit en [04 §6](../04-securite-vie-privee.md) et [06](../06-limites-perspectives.md) :
- évaluation sur un jeu équilibré (de type RFW / BFW) ;
- campagne interne sur la population réelle ;
- suivi du FRR par groupe ;
- alternative TOTP.

## 7. Tests de sécurité

### 7.1 Tests automatisés (`pytest -q` : 45 réussis)

| Test | Attaque / exigence vérifiée | Résultat |
|---|---|---|
| `test_critical_command_full_chain_and_replays` | CRITICAL sans TOTP (refusé), puis avec TOTP (accordé, seuil 0,45, facteurs `face_strict_live` + `otp` + `device`) ; rejeu du défi ; rejeu du jeton ; jeton utilisé pour d'autres paramètres ; commande sans jeton | bloqués (409 / 403 / 401) |
| `test_impostor_and_spoof_rejected` | imposteur muni d'un TOTP valide volé ; TOTP seul en CRITICAL ; **photo statique** de l'opérateur légitime en CRITICAL et en HIGH ; requête sans preuve du poste (identifiants volés à distance) | refusés (la photo : correspondance OK mais vivacité KO) |
| `test_cut_off_face_cannot_match` | utilisateur légitime, visage partiellement hors champ sur toutes les images de face ; une seule image correcte | 422 `acquisition_failed` (aucun score calculé) |
| `test_tampered_samples_break_signature` | injection d'une image après signature | 401 `bad_signature` |
| `test_duplicate_identity_rejected` | double identité (1:N à l'enrôlement) | 409 |
| `test_enrolment_requires_notice_then_activates` | information 09-08 obligatoire ; activation dès le gabarit visage ; gabarit exposé en métadonnées seulement | conforme |
| `test_low_and_degraded_modes` | LOW visage ; HIGH visage vivant ; HIGH en mode dégradé TOTP (marqué `degraded`) ; **réutilisation d'un code TOTP** | conforme ; code réutilisé refusé et compté comme échec |
| `test_rbac` | opérateur → CRITICAL ; opérateur → admin/audit ; admin → SCADA/audit | 403 |
| `test_lockout_after_failures` | 5 échecs biométriques | 423 verrouillé |
| `test_revocation_destroys_templates` | révocation : gabarit détruit, connexion refusée ; auto-révocation de l'admin | conforme |
| `test_initial_password_must_be_changed` | mot de passe initial | actions privilégiées bloquées |
| `test_audit_chain_detects_tampering` | modification d'une ligne du journal | rupture détectée à la ligne exacte |
| `test_vault_encrypts_and_detects_tampering` / `test_aead_roundtrip_and_owner_binding` | gabarit en clair ? altération ? déplacement vers une autre identité ? | chiffré ; tag GCM invalide |
| `test_multimodal_fusion_face_and_fingerprint` | fusion visage + empreinte : LOW accordé par `multimodal` seul (pas de facteurs `face`/`fingerprint` séparés) ; signature couvrant les images mais pas l'empreinte ; HIGH avec vivacité ; **visage d'un imposteur + empreinte authentique** ; CRITICAL sans TOTP | conforme ; signature incomplète 401 ; imposteur et CRITICAL sans TOTP refusés |
| `test_fingerprint_alternative_replay_and_risk_policy` | empreinte seule : enrôlement après la note d'information, signature du poste manquante, LOW accordé, rejeu du même scan, HIGH sans TOTP, HIGH en mode dégradé avec TOTP | 401 ; rejeu 409 ; HIGH sans TOTP refusé ; HIGH + TOTP accordé et marqué `degraded` |
| `test_fusion_rule_normalises_and_weights`, `test_calibrated_fusion_needs_both_modalities_at_critical` | règle de fusion (bornes, poids, monotonie) ; seuil CRITICAL calibré > max(w, 1 − w) : aucune modalité seule ne suffit | conforme |
| `test_policy_matrix` (21 cas) | politique adaptative, dont « jamais de CRITICAL avec TOTP seul » et « jamais de CRITICAL sans TOTP » | conforme |
| `test_otp_required_only_for_critical`, `test_samples_digest_binds_order_and_content` | exigence TOTP par niveau ; l'empreinte signée dépend de l'ordre et du contenu des images | conforme |
| `test_liveness` | photo (aucune rotation), mauvaise direction, images dupliquées, séries désordonnées (pas de retour, rotation avant la face, deux sens, deux excursions, rotation sur une seule image) | refusés |
| `test_security_headers` | CSP, X-Frame-Options | présents |

### 7.2 Test d'intégration avec le vrai moteur (API complète, vraie signature ECDSA)

Enrôlement avec 5 photos LFW, puis step-up avec 8 *autres* photos LFW envoyées comme une rafale :

| Scénario | Résultat observé |
|---|---|
| Enrôlement (5 photos) | accepté, cohérence 0,753, compte actif |
| LOW, visage authentique | score fusionné (top-3) **0,894**, **accordé** |
| LOW, visage d'une autre personne | score 0,138, **refusé** |
| HIGH, série de photos distinctes de la victime | correspondance OK, **vivacité refusée** (trajectoire non conforme) |
| CRITICAL, la même série + TOTP valide | **refusé** (pas de `face_strict_live`) |

**Attaque par série de photos distinctes.** C'est une faiblesse trouvée pendant ce test, puis corrigée. La première version du contrôle de vivacité ne regardait que l'*ensemble* des valeurs de lacet. Une série de photos de la victime (poses variées, ordre quelconque) le franchissait souvent. Mesure sur 64 séries de 8 photos LFW (40 personnes) × 2 directions = 128 tentatives :

| Règle de vivacité | Séries acceptées |
|---|---|
| Ensemble des lacets (v1 : face + rotation + amplitude) | **67 / 128 (52,3 %)** |
| + trajectoire temporelle (face → une rotation maintenue → retour, jamais dans l'autre sens) | **2 / 128 (1,6 %)** |
| règle finale : trajectoire mesurée par rapport à la pose de repos de l'utilisateur | **1 / 128 (0,8 %)** ; rafales de 10 photos : 1 / 96 (1,0 %) |

**Faux rejet d'un utilisateur réel (test webcam).** La première version de la règle de trajectoire a rejeté un utilisateur légitime qui avait bien tourné la tête. Lacets mesurés pour le défi « droite » : `+0,06 +0,08 +0,09 +0,08 −0,07 −0,32 +0,02 +0,11`. Deux causes : (1) la pose de repos n'est pas à 0 mais à +0,07 environ (webcam décentrée) ; (2) la rotation, tardive (temps de réaction), n'apparaissait que sur les 2 dernières images d'une fenêtre de 4. Corrections : la rotation est mesurée par rapport à la pose de repos (médiane des 2 premières images), et la fenêtre de rotation passe à 6 images sur environ 2 s, avec une consigne affichée en continu. Cette séquence réelle est désormais un test de non-régression (`test_liveness`).

Le risque résiduel (série choisie et ordonnée par l'attaquant, puis injectée) relève du PAD passif ([06](../06-limites-perspectives.md)). En CRITICAL, il faudrait aussi voler le TOTP et passer par un poste enregistré.

Tests réalisés sur la version multimodale précédente, avec un moteur visage et une chaîne cryptographique identiques : un second compte enrôlé avec le même visage donne **409 duplicate_identity** ; l'administrateur qui consulte l'état SCADA reçoit 403 ; le certificat TLS est validé par la CA locale, avec HSTS et CSP présents.

### 7.3 Contrôle « visage entier »

Le détecteur réajuste sa boîte à la partie visible d'un visage coupé, donc le contrôle s'appuie sur les points caractéristiques. Mesures sur LFW (moteur réel) :
- visages de face complets signalés à tort comme coupés : **0 / 291** ;
- visages dont on retire le haut : signalés dès que 15 à 25 % du visage manque. Sans ce contrôle, leurs scores chutent jusqu'à 0,14 à 0,61 : des descripteurs dégradés ne sont plus notés.

### 7.4 Vérifications d'interopérabilité navigateur ↔ serveur
- L'empreinte des images calculée en JS (WebCrypto) est **identique** à celle de Python, vérifiée à nouveau après le passage au visage seul (`52d0c29f…` pour le même jeu d'images).
- La signature ECDSA WebCrypto (format P1363) est vérifiée par le serveur.
- La clé privée générée avec `extractable=false` est confirmée **non exportable**.

## 8. Limites de l'évaluation
- Données publiques **non représentatives** du site : photos de presse, dégradations simulées, aucun vrai masque ni vrai casque.
- Les sondes LFW sont des photos indépendantes, alors que la rafale réelle contient des images corrélées. Le gain de la fusion multi-instance est donc **surestimé** ici.
- La taille des échantillons limite la résolution du FAR (≈ 10⁻⁵ pour une image, 10⁻⁴ pour le top-3) : un FAR mesuré de 0 n'est pas un FAR nul.
- **Biais démographique non mesuré** (§6).
- La **vivacité n'est pas évaluée selon l'ISO/IEC 30107-3** (APCER/BPCER sur un vrai jeu d'attaques). Elle est validée par les tests, une mesure sur des séries de photos LFW (§7.2) et des attaques avec photos statiques. Le **BPCER** (rejet d'un vrai utilisateur vivant par le contrôle de trajectoire) reste à mesurer avec la webcam réelle.
- Avant un déploiement, il faut mener une campagne interne avec les webcams réelles de la salle de contrôle, sur la population d'opérateurs (avec consentement), puis recalibrer les seuils.
