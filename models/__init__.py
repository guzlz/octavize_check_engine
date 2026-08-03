# Monkey-patch Odoo natif pour bug _get_view_fields gantt.
# DOIT être importé en premier pour patcher la classe avant que les autres
# imports ne build des classes custom basées sur IrUiView.
from . import _gantt_fields_patch  # noqa: F401
from . import barcode_rule
from . import engine_dossier
from . import engine_dossier_es
from . import engine_dossier_piece
from . import engine_state_history
from . import engine_brand  # référentiel marque (Porsche, Maserati…) — pas le fournisseur
from . import engine_product
from . import product_category  # garde anti-suppression des catégories seedées
from . import product_template
from . import product_attribute_value  # v19.0.36.60.0 — hook auto-variante forfait
from . import product_template_constructible
from . import purchase_order
from . import res_company_magasin
from . import engine_scan_step
from . import engine_scan_handler
from . import sale_order
from . import engine_stock_picking
from . import stock_picking_type
from . import stock_traceability
from . import res_company
from . import sale_order_line
from . import stock_move
# v19.0.38.160.0 (Lot 3b drop chariots) — stock_move_line.py SUPPRIMÉ : il ne
# portait QUE la contrainte chariot USINAGE (_engine_check_usinage_chariot_dossier,
# lisait stock.package.chariot_type/dossier_id). Plus de chariot logiciel.
from . import stock_rule
from . import stock_orderpoint
from . import stock_location
from . import stock_forecasted
from . import stock_lot
from . import stock_quant
# v19.0.38.160.0 (Lot 3b drop chariots) — stock_package.py + stock_package_magasin.py
# SUPPRIMÉS : couche 100% chariot (stock.package custom + kanban chef d'orchestre).
# Isolation des pièces par OWNER natif (restrict_partner_id / owner_id). Plus de
# chariot logiciel.
from . import engine_warranty_tier
from . import engine_warranty_coverage  # v19.0.36.3.0 Sprint 2 — matrice M9
from . import engine_warranty_legacy  # v19.0.36.3.1 Sprint 2 — GAR-A1 + GAR-L1
from . import engine_guarantee_claim  # v19.0.38.169.0 Lot F — réclamations garantie (RMA)
from . import engine_report_color  # v19.0.36.6.0 Sprint 8 — charte couleurs
from . import engine_dossier_product_kind  # v19.0.36.7.0 Sprint 10 — multi-marque
from . import engine_dossier_costing  # v19.0.36.9.0 Sprint 5 — costing analytique
from . import engine_delay_config
# v19.0.36.0.0 (2026-05-29) — Refactor Phase 3, Sprint 0 : référentiels +
# modèles config admin (brand, plans de process, tracking policy,
# dispatch ES, réassort moteur). Cf total-seed-par-moteur §0/§7.
# v19.0.36.62.0 : engine.category + engine.brand droppés (référentiels inertes,
# jamais lus par la logique — natif > custom).
# v19.0.37.17.0 (cluster refonte) — engine_process_template / _step SUPPRIMÉS
# (génération WO 100% native depuis le routing ; seed self-contained
# mrp.bom._ENGINE_ROUTING_SPEC).
# v19.0.36.102.0 (2026-06-01) — Refonte Codex §A : orchestrateur du cycle atelier
# (extraction de la logique du launch wizard en AbstractModel appelable hors UI).
from . import engine_process_orchestrator
from . import account_move
from . import action_report
from . import documents_document
from . import ir_attachment
from . import engine_dashboard
from . import engine_dashboard_notification
from . import engine_dashboard_fabes7  # v19.0.36.13.2 Sprint 6 — FAB-ES-7 réassort (additif)
from . import engine_mat3_verif_activity  # v19.0.36.15.0 Sprint 1 — MAT-3 activité vérif
# v19.0.38.12.0 (drop mrp) : engine_es_owner_switch (greffe _inherit mrp.workorder)
# SUPPRIMÉ — la bascule owner ES sera re-greffée sur engine.refurbish.operation (F).
from . import engine_es_picking_block  # v19.0.36.18.0 Sprint 4 — ES-B3 picking dormant
from . import res_company_dashboard
from . import res_users_dashboard
from . import engine_document_template
from . import engine_document_generator
from . import engine_report_models
from . import engine_manual
from . import engine_control_type
from . import engine_control_template
from . import engine_control_session
from . import engine_quotation_default
from . import engine_usinage_process_config
# v19.0.33.0.2 — Helper _is_engine_company() (garde multi-company pour le custom v33).
# Le seed des 4 PT engine custom (v33.0.0) a été abandonné — on garde 1 seul PT
# "Cycle moteur" et le dispatch passe par dossier.type_OF (compute sur
# mrp.production.engine_workflow_code).
from . import res_company_engine_workflow_v33
# v19.0.33.0.54 — masque le menu CHECK ENGINE quand la company
# courante n'est pas engine-enabled (Flat Experts SAS / GmbH).
from . import ir_ui_menu_engine_company
# v19.0.38.193.0 (Inc I — refonte zones) — engine_chariot_transfer SUPPRIMÉ :
# primitive chariot-colis (stock.package._engine_transfer_to_location) abandonnée.
# Le chariot = transport physique identifié par la fiche OF ; le cloisonnement est
# porté par les ZONES de poste (engine.workcenter.location_id) + le verrou magasin.
# v19.0.36.102.0 (2026-06-01) — Refonte Codex §A : service engine.stock.flow,
# point d'entrée unique des mouvements stock (délègue à la primitive ci-dessus
# + transfert flux-agnostique + retour pièces NoGo). AbstractModel (pas de table).
from . import engine_stock_flow
# v19.0.38.0.0 (INC-1) — sous-système de reconditionnement parallèle au flux mrp
# (OF + opérations custom ; décomposition via stock.move natifs, pas d'unbuild).
from . import engine_workcenter
from . import engine_bom
from . import engine_refurbish_order
from . import engine_refurbish_operation
# v19.0.38.20.0 : planning_slot _inherit engine.refurbish.operation → DOIT être
# importé APRÈS le modèle de base (sinon "Model does not exist in registry" au
# build de la registry). Recâble le Gantt atelier (ex-pont mrp.workorder).
from . import planning_slot
