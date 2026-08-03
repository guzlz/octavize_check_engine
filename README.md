# Octavize CHECK ENGINE

Application Odoo 19 métier complète pour un atelier de reconditionnement
de moteurs (marque Porsche) : devis → réception → démontage/diagnostic
→ contrôle qualité → sablage → rectification → fabrication/assemblage
→ contrôle final → livraison → garantie.

## Pourquoi ce module

Le reconditionnement moteur est un métier de fabrication à l'unité,
avec traçabilité pièce par pièce, contrôle qualité à chaque étape et
plusieurs flux distincts (échange standard, réparation classique,
usinage de pièces isolées, intervention sous garantie) — un besoin que
ni le module Fabrication (`mrp`) ni le module Réparation (`repair`)
d'Odoo ne couvrent nativement pour ce niveau de granularité et de
suivi métier. Ce module remplace entièrement ces deux modules
génériques par un système de gestion d'atelier sur mesure : suivi de
dossier client de bout en bout, gammes de contrôle qualité
paramétrables, planning atelier, scan code-barres pour la traçabilité
des pièces, et génération automatique de certificats de garantie.

Cas d'usage : atelier de reconditionnement/remanufacturing moteur (ou
tout atelier de réparation complexe à l'unité avec exigences de
traçabilité et de contrôle qualité forte) qui a besoin d'un ERP taillé
pour son métier plutôt que d'un module Fabrication générique détourné
de son usage.

## Aperçu

_Captures d'écran à venir._

## Ce que fait le module

Le module a **abandonné `mrp` (Fabrication) et `repair`** au profit
d'un sous-système propriétaire (`engine.refurbish.*`, `engine.bom`,
`engine.workcenter`) qui réimplémente à la main ce dont l'atelier a
besoin, tout en gardant `stock`/`stock_barcode` natifs pour les
mouvements physiques.

**Modèles principaux :**

- **`engine.dossier`** (pivot central, ≈4400 lignes) : dossier client,
  4 types de flux (MATCHING = reconditionnement classique, ES = Échange
  Standard, USINAGE = pièces isolées, GARANTIE), machine à états à 23
  statuts avec guidage textuel contextuel ("quoi faire maintenant"),
  coûts agrégés, alertes préventives, détection automatique de blocage
  (cron horaire, 48h sans activité).
- **`engine.refurbish.order`** : OF de reconditionnement propriétaire,
  hiérarchie parent/enfant (OF principal + sous-OF de rectification
  par sous-ensemble), consomme/produit des `stock.move` natifs
  directement.
- **`engine.bom`** : nomenclature propriétaire (lignes normales
  trackées en série, ou "phantom" pour un kit éclaté au montage).
- **`engine.workcenter`** : poste de travail propriétaire (hérite de
  `resource.mixin`), double coût (machine + employé), zone de stock
  associée, routage automatique par type de flux desservi.
- **`engine.control.session`/`.template`/`.type`** : contrôle qualité
  paramétrable (remplace `quality.check`), verdicts par ligne agrégés
  au pire cas, snapshots de tolérances figés à la création.
- **`engine.stock.flow`** : point d'entrée unique pour tous les
  mouvements de stock atelier — invariant strict : aucun déplacement
  par écriture directe, tout passe par un `stock.picking` natif tracé.
  Isolation des pièces par client via l'owner de quant plutôt que par
  colis physiques.
- **`engine.guarantee.claim`** : réclamation garantie (RMA), regroupe
  plusieurs dossiers GARANTIE sur un même moteur.
- **`engine.dashboard`** : backend du tableau de bord atelier (frontend
  OWL conséquent dans `static/src/dashboard/`).

**Flux MATCHING (cas de référence)** : devis → acompte → réception
physique (wizard unifié, scan VIN) → démontage/décomposition → contrôle
valorisation (devis de réparation généré) → accord client → sablage →
magasin → rectification par sous-ensemble → préparation/assemblage
(chronométré) → contrôle final → livraison (avec certificat de garantie)
→ archivage. Le flux **ES** diverge : le dossier client s'arrête au
sablage, le moteur repris part en reconditionnement magasin découplé
avec bascule de propriétaire. Le flux **USINAGE** porte sur des pièces
isolées. Le flux **GARANTIE** peut être rattaché à une réclamation RMA.

**Scan et traçabilité** : `engine.scan.handler` dispatche les codes-
barres/QR (tablette `stock_barcode` ou popup backend) vers l'étape
configurée correspondante (`engine.scan.step`, éditable en UI).

## Impact sur l'instance

Application métier complète (`application: True`) : redéfinit
entièrement le flux de fabrication (abandon de `mrp`/`repair`),
consomme et produit des mouvements de stock natifs, et active le
groupe `stock.group_tracking_lot` sur tous les utilisateurs internes à
l'installation. Non conçu pour cohabiter avec une utilisation standard
de `mrp` sur la même instance.

## Plateforme et prérequis d'installation

Ce module nécessite **Odoo Enterprise** pour fonctionner, du fait des
dépendances suivantes : `documents`, `planning`, `timer`, `web_map`.

Autres dépendances (Community) : `base`, `mail`, `resource`, `hr`,
`sale_management`, `sale_stock`, `purchase`, `account`, `stock`,
`barcodes`, `stock_barcode`, `portal`.

- **`mrp` et `repair` sont explicitement absents et incompatibles**
  avec l'architecture actuelle.
- Configuration par société requise : activation `engine_workshop_enabled`,
  emplacements moteurs dédiés (réparation, reconditionné, livrable,
  rebut — `res.company.engine_location_rebut_id` doit être renseigné
  manuellement, sinon `UserError` explicite au moment du rebut), postes
  de travail créés paresseusement à la demande.
- Données de référence fournies (marque Porsche en seed, catégories
  produit, séquences, types de contrôle qualité, paliers de garantie) —
  installation "prête à l'emploi" pour un atelier Porsche ; une
  architecture multi-marque est prévue mais seule Porsche est
  réellement seedée à ce jour.

## Limites connues

- **Module en refonte active et permanente** : ~90 dossiers de
  migration entre les versions 19.0.32.0.0 et 19.0.38.283.0, avec des
  abandons de sous-systèmes entiers documentés en route (ancien système
  de "chariots"/`stock.package`, `mrp`/`repair`). Le modèle de données
  a beaucoup bougé récemment — installer dans un contexte différent de
  l'origine demande une vigilance particulière.
- Le jeu de démo (`demo/`) est incomplet : les commandes de démo ont
  été retirées (elles référençaient des external IDs CRM inexistants
  hors dépendance déclarée).
- `qrcode` (utilisé pour les QR de réception) n'est pas déclaré dans
  `external_dependencies.python` — le module peut échouer silencieusement
  sur un serveur où `qrcode` n'est pas installé.
- Aucun mode multi-marque réellement opérationnel dans les données
  malgré une architecture conçue pour l'accueillir.
- Tests présents (`tests/`, une dizaine de fichiers : acceptance,
  constructibilité, contrôle, emplacements, invariants, garde-fous
  rectif) mais couverture non mesurée.

## Réutilisation

Module très spécifique au métier (reconditionnement moteur Porsche) et
à Odoo Enterprise — publié à titre de démonstration d'architecture
(machine à états riche, sous-système de fabrication propriétaire,
contrôle qualité paramétrable, scan universel) plutôt que comme
composant directement réutilisable dans un autre contexte sans
adaptation substantielle.

## Licence

OEEL-1 (Odoo Enterprise Edition License v1.0) — voir [LICENSE](LICENSE).

Ce dépôt est publié à titre de portfolio/démonstration technique.
Il ne peut pas être installé sur une instance Odoo sans licence Odoo
Enterprise valide.
