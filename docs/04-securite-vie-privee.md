# 04 — Sécurité et protection des données

## 1. Démarche

Le développement suit une démarche **Security by Design / Privacy by Design & by Default** :
1. Identification des biens essentiels : commandes du procédé, gabarits biométriques, journal.
2. Modélisation des menaces (STRIDE, plus les attaques biométriques de l'ISO/IEC 30107 et l'ISO/IEC 24745).
3. Choix des contre-mesures.
4. **Tests automatisés de chaque contre-mesure** (`tests/test_flow.py`, `tests/test_units.py`).
5. Analyse des risques résiduels.

## 2. Biens essentiels et objectifs de sécurité

| Bien | D | I | C | Traçabilité | Commentaire |
|---|---|---|---|---|---|
| Commandes CRITICAL du procédé | élevée | **critique** | — | **critique** | impact sanitaire |
| Gabarits biométriques | moyenne | élevée | **critique** | élevée | donnée sensible, non révocable « naturellement » |
| Journal d'audit | moyenne | **critique** | élevée | — | preuve en cas d'incident |
| Identifiants (mots de passe, TOTP) | — | élevée | élevée | élevée | |

## 3. Analyse des menaces et contre-mesures

### 3.1 STRIDE

| # | Menace | Scénario | Contre-mesure implémentée | Preuve (test) |
|---|---|---|---|---|
| S1 | **Usurpation** par identifiants volés depuis l'extérieur (Oldsmar) | l'attaquant se connecte avec le mot de passe de l'opérateur | biométrie obligatoire au-delà de READ, plus **signature ECDSA du poste** non exportable | `test_impostor_and_spoof_rejected` (`workstation_required`) |
| S2 | Usurpation par **présentation** d'une photo ou vidéo | photo de l'opérateur devant la caméra | défi de rotation aléatoire, images distinctes, identité constante ; TOTP en plus pour CRITICAL | `test_liveness`, `test_impostor_and_spoof_rejected` (photo statique) |
| S3 | Usurpation avec un **second facteur volé** | imposteur connaissant le code TOTP de la victime | le visage vivant reste exigé ; TOTP seul jamais suffisant en CRITICAL | `test_impostor_and_spoof_rejected`, `test_policy_matrix` |
| S4 | **Imposteur zéro effort** | collègue non habilité | comparaison 1:1, seuils à FAR ≤ 0,1 % (0,40) et ≈ 0,01 % (0,45 en CRITICAL), fusion multi-instance top-3 | `test_impostor_and_spoof_rejected` |
| S5 | **Prêt de compte / compte partagé** | deux personnes, un login | biométrie liée à la personne ; anti-doublon 1:N à l'enrôlement | `test_duplicate_identity_rejected` |
| T1 | **Altération** des échantillons en transit (injection) | un proxy remplace les images | TLS, plus signature du poste sur SHA-256(échantillons) | `test_tampered_samples_break_signature` |
| T2 | Altération des **paramètres** après validation | jeton obtenu pour chlore = 1,5, envoi de 2,9 | jeton lié à `params_hash` (*ce qui est validé est ce qui est exécuté*) | `test_critical_command_full_chain_and_replays` |
| T3 | Altération d'un **gabarit** en base / substitution entre identités | remplacement du gabarit de la victime par celui de l'attaquant | AES-GCM avec AAD = sujet\|modalité\|modèle ; tag invalide → refus | `test_vault_encrypts_and_detects_tampering`, `test_aead_roundtrip_and_owner_binding` |
| T4 | Altération du **journal** pour effacer une trace | suppression ou modification d'une ligne | chaînage HMAC avec clé dérivée, vérification par l'auditeur | `test_audit_chain_detects_tampering` |
| R1 | **Répudiation** (« ce n'est pas moi ») | | journal chaîné, facteurs (`amr`), scores, poste, paramètres avant/après | `test_audit_trail_complete_and_intact` |
| I1 | **Fuite** de la base biométrique | vol du fichier `vault.db` | chiffrement, pseudonymisation (UUID), séparation des bases, clé hors base | `test_vault_encrypts_and_detects_tampering` |
| I2 | Fuite d'images | | jamais persistés ; l'API n'expose que des métadonnées | `test_enrolment_requires_notice_then_activates` |
| D1 | **Déni de service** / force brute (mot de passe, TOTP) | | limitation de débit au login (20/min/IP), verrouillage après 5 échecs (un TOTP faux compte comme un échec), code TOTP à usage unique, taille des requêtes ≤ 12 Mo | `test_lockout_after_failures`, `test_low_and_degraded_modes` |
| D2 | Visage impossible (masque intégral, caméra en panne) | | LOW : TOTP ; HIGH : mode dégradé TOTP tracé ; CRITICAL : pas de dégradé (refus sûr) | `test_low_and_degraded_modes` |
| E1 | **Élévation de privilèges** | un opérateur tente une commande CRITICAL ; un admin pilote l'usine | RBAC + séparation des tâches ; pas d'auto-modification | `test_rbac`, `test_revocation_destroys_templates` |
| E2 | **Rejeu** de requêtes d'authentification | renvoi du même `verify` ou du même jeton | nonce à usage unique brûlé **avant** traitement, TTL de 120 s, `jti` consommé, contrôle de l'horodatage | `test_critical_command_full_chain_and_replays` |

### 3.2 Points d'attaque d'un système biométrique (modèle de Ratha / ISO/IEC 30107-1)

| Point | Attaque | Couverture |
|---|---|---|
| 1. Capteur | présentation (photo, vidéo, masque) | vivacité active (rotation aléatoire) ; TOTP en CRITICAL ; **partiel** face au masque 3D et au deepfake temps réel |
| 2. Capteur → extraction | injection d'images (caméra virtuelle, proxy) | signature du poste sur l'empreinte des images, TLS ; **partiel** si le poste lui-même est compromis |
| 3. Extraction | substitution du module | intégrité des modèles (SHA-256 épinglé) ; serveur maîtrisé |
| 4. Extraction → comparaison | injection de descripteurs | comparaison côté serveur uniquement ; aucune API n'accepte de descripteur |
| 5. Comparateur | forçage du score | côté serveur ; seuils dans la configuration |
| 6. Base de gabarits | vol, substitution | AES-GCM + AAD, pseudonymes, base séparée |
| 7. Base → comparateur | rejeu de gabarit | déchiffrement en mémoire, lié au sujet (AAD) |
| 8. Décision → application | contournement | jeton signé à usage unique lié à l'action et aux paramètres ; le SCADA n'exécute rien sans lui |

## 4. Protection des références biométriques et politique de conservation

- **Séparation stricte** :
  - les données brutes ne quittent pas la mémoire de la requête ;
  - les descripteurs sont chiffrés dans `vault.db` ;
  - l'identité est dans `identity.db` ;
  - le seul lien est un pseudonyme aléatoire (`subject_id`, UUIDv4).
- **Chiffrement au repos** : AES-256-GCM par gabarit, avec une clé dérivée par HKDF de la clé maître. Le champ `key_id` permet la rotation. SQLite est configuré en `secure_delete=ON` pour écraser les pages supprimées.
- **Minimisation** :
  - une seule modalité biométrique (la voix a été retirée) et un seul vecteur moyen de 128 flottants, sans les vues individuelles ;
  - les rôles administrateur et auditeur ne sont pas enrôlés ;
  - aucune image dans les journaux ; micro désactivé au niveau du navigateur (`Permissions-Policy`).
- **Révocation et suppression** : la révocation détruit immédiatement le gabarit et le secret TOTP, et ferme les sessions (`USER_REVOKED`, avec le nombre de gabarits détruits). L'effacement anonymise ensuite l'identité. Le journal conserve uniquement l'identifiant numérique, au titre de l'obligation de traçabilité de sécurité.
- **Rétention automatique** (`run_retention`, au démarrage et à la demande) :
  - défis : 24 h ;
  - jetons consommés : à expiration ;
  - sessions : 1 jour après expiration ;
  - audit : 365 jours.
- **Limite connue** : un gabarit SFace n'est pas « annulable » au sens de l'ISO/IEC 24745. Une protection de type *cancelable biometrics* ou *fuzzy vault* est une perspective. Le chiffrement avec une clé séparée en limite l'exposition.

## 5. Privacy by Design / by Default

| Principe | Mise en œuvre |
|---|---|
| Proactif | analyse des menaces avant le code ; tests de sécurité automatisés |
| **Protection par défaut** | biométrie exigée seulement là où le risque le justifie ; vérification 1:1 par défaut, 1:N limité à l'anti-doublon ; aucune conservation brute ; durées de conservation courtes |
| Intégrée à la conception | 3 bases séparées, pseudonymisation, AAD, séparation des tâches |
| Fonctionnalité complète | méthode alternative (TOTP) pour les personnes ne pouvant pas utiliser la biométrie ; mode dégradé |
| Sécurité de bout en bout | TLS, chiffrement, destruction à la révocation, purge |
| Visibilité / transparence | note d'information versionnée, acquittement journalisé **obligatoire avant l'enrôlement**, journal vérifiable, page « Mes données » (droit d'accès) |
| Respect de l'utilisateur | refus et erreurs expliqués ; aucun usage secondaire (pas de pointage) ; mesure des biais |

## 6. Analyse d'impact simplifiée (AIPD)

**Traitement** : authentification biométrique 1:1 des opérateurs pour les commandes sensibles du SCADA.
**Nécessité** : démontrée par le comparatif des alternatives et les incidents réels. **Proportionnalité** : population limitée (opérateurs habilités), 1:1, données minimales, alternative disponible.

| Risque pour les personnes | Source | Vraisemblance (brute → résiduelle) | Gravité | Mesures | Niveau résiduel |
|---|---|---|---|---|---|
| Accès illégitime aux gabarits (fuite) | attaquant, prestataire | moyenne → **faible** | importante (donnée non révocable) | chiffrement AES-GCM, clé séparée, pseudonymisation, base isolée | **faible** |
| Détournement de finalité (surveillance, pointage) | exploitant | moyenne → faible | importante | pas de 1:N, pas de collecte hors commande, journal accessible au DPO, finalité affichée | faible |
| Non-conformité au moratoire CNDP sur la reconnaissance faciale | juridique | moyenne | importante | 1:1 volontaire, population restreinte, aucune image conservée, alternative TOTP ; repli prévu (empreinte *match-on-card*) | **moyen** — à lever avec la CNDP avant tout déploiement |
| Faux rejet ou fausse acceptation discriminants (biais) | modèle | moyenne → moyenne | modérée | biais du visage **non mesuré** sur LFW (risque ouvert) ; dispersion par sujet mesurée ; alternative TOTP pour LOW/HIGH ; plan : jeu équilibré + campagne interne | **moyen** — suivi des taux par groupe et par personne en exploitation |
| Fausse imputation d'une commande à un innocent | usurpation | faible → très faible | importante | visage vivant au seuil renforcé + TOTP + poste ; journal chaîné probant | très faible |
| Perte de disponibilité (gabarit corrompu, modèle absent) | technique | faible | modérée | refus explicite, mode dégradé, ré-enrôlement | faible |
| Conservation excessive | organisation | moyenne → faible | modérée | purge automatique, destruction à la révocation | faible |

**Conclusion de l'AIPD** : les risques résiduels sont acceptables pour un prototype. Trois réserves s'appliquent : (1) l'autorisation CNDP préalable et la position de la CNDP sur le moratoire de la reconnaissance faciale ; (2) la mesure des biais démographiques ; (3) une évaluation PAD certifiée avant production.
