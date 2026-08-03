{
    "name": "Octavize CHECK ENGINE",
    "summary": "Application atelier moteur reconditionné (Porsche) — réception, démontage, métrologie, sablage, rectification, fabrication, livraison.",
    "version": "19.0.38.283.0",
    "category": "Manufacturing",
    "author": "Augustin Lizé — Octavize",
    "support": "augustin@octavize.fr",
    "website": "https://octavize.fr",
    "maintainer": "Octavize · Augustin Lizé · 06 95 48 04 06 · augustin@octavize.fr",
    "license": "OEEL-1",
    "depends": [
        "base",
        "mail",
        # v19.0.38.1.0 (INC-2 refonte) — resource + hr explicites : le sous-système
        # custom (engine.workcenter via resource.mixin, coût employé) en dépend
        # directement. Étaient transitifs via mrp ; explicités pour survivre au
        # DROP de mrp en fin de refonte (cf feedback_refonte_zero_mrp_build_own).
        "resource",
        "hr",
        "sale_management",
        "sale_stock",
        "purchase",
        "account",
        # v19.0.38.17.0 (drop mrp — étape E) : "mrp" + "mrp_workorder" RETIRÉS.
        # Tout le reconditionnement vit sur engine.refurbish.* / engine.bom /
        # engine.workcenter (drop-in propriétaire). mrp est désinstallé de
        # l'instance après ce déploiement.
        "stock",
        # v19.0.38.19.0 : "repair" RETIRÉ — dépendance vestigiale. repair.order
        # abandonné depuis v3.23 (rectif = engine.refurbish.operation /
        # engine.control.*). Zéro usage réel (vérifié : aucun _inherit / env /
        # ACL / vue / picking type repair_operation) → permet de désinstaller
        # repair + satellites (l10n_din5008_repair, purchase_repair) sans CHKEN.
        "barcodes",
        # v19.0.38.231.0 (Augustin — scan OPÉRATIONNEL, hybride) — `stock_barcode`
        # RÉACTIVÉ. Historique : retiré en v38.200 (scan = navigation custom dans le
        # dashboard) ; mais l'inventaire physique au scan + le scan sur les transferts
        # internes sont précisément ce que `stock_barcode` fait nativement et bien.
        # Décision : on RÉINTÈGRE le natif comme MOTEUR de scan (scan-transfert via
        # stock.picking.action_open_picking_client_action ; scan-inventaire via
        # stock_barcode.stock_barcode_inventory_client_action), PILOTÉ depuis le
        # dashboard, et on GARDE le scan custom du dashboard pour la NAVIGATION
        # (VIN/OF/lot → écran). Les deux cohabitent (écrans distincts, abonnements
        # par composant au bus `barcode`). cf [[project_scan_integration]].
        "stock_barcode",
        "documents",
        "portal",
        "planning",
        # v19.0.38.26.0 — module natif `timer` (web+mail) : chrono Démarrer/Pause/
        # Reprendre/Terminer + widget timer_start_field (compteur live) sur les
        # opérations refurbish. Remplace le timer mrp.workorder (parti au drop mrp).
        "timer",
        # v19.0.38.118.0 — `web_map` (natif, auto_install) : on réutilise SA lib
        # Leaflet (/web_map/static/lib/leaflet/*) pour la carte choroplèthe Europe
        # des ventes (BI), chargée à la demande sans couche de tuiles. Dépendance
        # explicite = garantit la présence de l'asset (self-provision install).
        "web_map",
    ],
    "data": [
        "security/engine_motor_security.xml",
        # engine_groups.xml definit les groupes referencés par engine_magasin_security.xml.
        # Doit charger AVANT engine_magasin_security.xml.
        "security/engine_groups.xml",
        "security/engine_magasin_security.xml",
        "security/ir.model.access.csv",
        "data/engine_reception_sequence.xml",
        "data/engine_stock_data.xml",
        # v19.0.38.160.0 (Lot 3b drop chariots) — data/engine_chariot_package_type_data.xml
        # SUPPRIMÉ (type de colis « Chariot roulant ») : plus de chariot logiciel.
        # v19.0.32.0.0 : picking type "Scrap dossier moteur" créé
        # dynamiquement en post-migrate (binding company CHKEN auto-détecté).
        # Pas seedé en XML car warehouse_id doit pointer sur WH CHKEN
        # (sans XML ID stable, seul accessible via search par company).
        "data/product_categories.xml",
        # v19.0.38.81.0 — référentiel marque moteur (engine.brand) + seed Porsche.
        "data/engine_brand_data.xml",
        "data/engine_service_products.xml",
        "data/engine_company_defaults.xml",
        "data/engine_dossier_sequences.xml",
        # v19.0.38.0.0 (INC-1) — séquence OF reconditionnement parallèle.
        "data/engine_refurbish_sequence.xml",
        # v19.0.31.0.21 (2026-05-23) : data/engine_of_sequences.xml DROP.
        # Les 5 séquences engine.of.* (matching/es/usinage/garantie/assemblage)
        # sont remplacées par la séquence unique du PT 88 'Cycle moteur'
        # (prefix 'OF/CHKN/') + injection de l'abréviation type_OF dans le
        # name via _apply_engine_type_naming. Cf migration 19.0.31.0.21.
        "data/engine_warranty_tier_data.xml",
        # v62.0 — engine.brand + engine.category droppés (référentiels inertes).
        # v19.0.38.13.0 (drop mrp) : data/engine_mrp_data.xml SUPPRIMÉ. Les 6
        # postes legacy (créés SUR Flat Experts company 1, hors scope !)
        # doublonnaient les postes refurbish CHKEN (DEM/SABL/RECT/ASSY créés lazy
        # par res.company._get_engine_workcenter). engine.workcenter = postes
        # CHKEN lazy, configurables en UI. Migration 38.13.0 purge les 6 doublons.
        "data/engine_barcode_nomenclature.xml",
        "data/engine_subassembly_sequences.xml",
        # v19.0.31.0.20 (2026-05-23) : data/engine_type_of_workorder_exclusion_data.xml
        # DROP. Le filtrage par type_OF vit maintenant directement sur l'op
        # routing via les 5 booleans applicable_for_* (mrp.routing.workcenter).
        # Migration data : migrations/19.0.31.0.20/post-migrate.py.
        "data/engine_scan_step_data.xml",
        "data/engine_cron_data.xml",
        "data/engine_blocked_cron.xml",
        "data/engine_delay_config_data.xml",
        # v6 (2026-05-27) : views/engine_delay_config_views.xml déplacé après
        # engine_motor_menu.xml (qui crée le parent menu_engine_config_of_warranty).
        "data/engine_magasin_cron_data.xml",
        "data/engine_magasin_config_data.xml",
        # v19.0.38.232.0 — outil « Générer codes-barres manquants » (menu Action produits).
        "data/engine_barcode_actions.xml",
        # v19.0.38.234.0 — QR label moteur (reports/engine_motor_qr_label.xml)
        # SUPPRIMÉ : remplacé par une languette code-barres sur la fiche réception
        # + le PDF condensé de réception (fiche + code-barres + fiche OF) ci-dessous.
        # v19.0.38.252.0 — RÈGLE rapports PDF : tout QWeb custom passe par
        # web.external_layout (html_container « nu » = accents en mojibake,
        # vécu fiche OF ; un override meta-charset de web.minimal_layout a été
        # essayé et NE corrige PAS → retiré, vue purgée en DB staging).
        "reports/engine_motor_reception_report.xml",
        "reports/engine_reception_bundle_report.xml",
        "reports/engine_usinage_reception_report.xml",
        "reports/engine_usinage_delivery_report.xml",
        "reports/engine_warranty_report.xml",
        "reports/engine_warranty_intervention_report.xml",
        # v19.0.38.198.0 (Inc J — refonte zones) — fiche OF imprimable (identité
        # chariot physique : code-barre = réf OF + pièces attendues).
        "reports/engine_of_fiche_report.xml",
        # v19.0.38.160.0 (Lot 3b drop chariots) — engine_chariot_label_zebra_report.xml
        # + engine_chariot_fiche_a4_report.xml SUPPRIMÉS (étiquette/fiche A4 chariot).
        # Le paperformat Zebra 62x40 est désormais défini dans le rapport ci-dessous.
        "reports/engine_subassembly_label_zebra_report.xml",
        # v19.0.38.251.0 — reports/engine_lot_labels_sheet.xml SUPPRIMÉ (planche
        # custom v38.230, codes-barres non rendus sous wkhtmltopdf) : étiquettes
        # pièces sériées = rapport NATIF stock.action_report_lot_label (R3),
        # bouton « Étiquettes pièces » sur l'OF.
        "reports/engine_overflow_parts_report.xml",
        # v3.25-a (2026-05-15) : rapport QWeb générique pour les 6 contrôles
        # qualité (Valorisation, CQ post sablage, Rectif Vilo/Culasse/Bloc,
        # CQ Final). Remplace 10 anciens rapports liés à quality.check natif.
        "reports/engine_control_session_report.xml",
        # v38.135 (2026-06-08) : 6 rapports CQ dédiés (1:1 par type de
        # contrôle) — diagnostic à verdict / rectification / conformité.
        # Doit charger avant data/engine_document_templates_data.xml qui
        # référence leurs ir.actions.report.
        "reports/engine_cq_reports.xml",
        # v3.25-a (2026-05-15) : seed engine.document.template chargé plus bas
        # car il référence les xml_ids de engine_control_type_data.xml.
        # engine_documents_menu chargé en bas (pointe vers menu_engine_configuration créé par engine_motor_menu).
        "views/engine_document_template_views.xml",
        "views/engine_dossier_documents_views.xml",
        "wizard/print_qr_wizard_views.xml",
        "wizard/engine_warranty_open_wizard_views.xml",
        "wizard/es_early_delivery_confirm_wizard_views.xml",
        "wizard/engine_send_to_rectification_wizard_views.xml",
        "wizard/engine_warranty_problem_wizard_views.xml",
        "wizard/engine_warranty_certificate_emit_wizard_views.xml",
        "wizard/engine_attach_document_wizard_views.xml",
        "wizard/engine_reconstruction_wizard_views.xml",
        "wizard/engine_overflow_declare_wizard_views.xml",
        "wizard/engine_unified_reception_wizard_views.xml",
        "wizard/engine_plan_reception_wizard_views.xml",
        "wizard/engine_assembly_preparation_wizard_views.xml",
        # v19.0.38.85.0 — wizard d'ajout de pièces optionnelles (chemises) au rectif.
        "wizard/engine_add_optional_part_wizard_views.xml",
        "wizard/engine_usinage_reception_wizard_views.xml",
        "wizard/engine_usinage_finalize_wizard_views.xml",
        # v19.0.37.5.0 (Inc 8 refonte page blanche, P9) — wizard maintenance
        # multi-BOM porté de K-Ren (change.bom.batch).
        "views/engine_dossier_views.xml",
        # v19.0.31.0.6 (2026-05-21) : views/engine_rectif_operation_views.xml
        # dropé en Phase E (modèle engine.rectif.operation supprimé, tout
        # est porté par mrp.workorder). Cf serene-forging-metcalfe.md.
        "views/stock_picking_type_engine_views.xml",
        "views/engine_dossier_es_views.xml",
        "views/engine_motor_views.xml",
        "views/engine_state_history_views.xml",
        "views/engine_product_views.xml",
        "views/engine_scan_step_views.xml",
        # v19.0.38.9.0 (drop mrp — étape C) : les 7 vues custom mrp_*.xml
        # (workorder control/form/chariot, workcenter, bom, routing, production)
        # sont retirées — le flux passe sur engine.refurbish.* / engine.bom /
        # engine.workcenter. mrp tourne sur ses vues natives jusqu'au DROP (étape E).
        "views/engine_stock_picking_views.xml",
        "views/engine_stock_move_views.xml",
        "views/sale_order_views.xml",
        "views/account_move_engine_views.xml",
        "views/engine_config_views.xml",
        # v19.0.38.15.0 (drop mrp) : engine_bom_views.xml retiré (était 100%
        # UI mrp.bom — alert + colonnes diagnostic/stabilot). La recette custom
        # a sa vue dédiée engine_bom_recipe_views.xml (engine.bom).
        # Menus chargés après les actions, dans l'ordre des dépendances.
        # Dashboard action chargée AVANT engine_motor_menu pour résoudre
        # action_engine_dashboard_atelier référencée par menu_engine_root.
        "views/engine_dashboard_atelier_views.xml",
        "views/engine_motor_menu.xml",        # crée menu_engine_root + menu_engine_configuration + sous-parents v6
        # v19.0.38.0.0 (INC-1) — vues + menu OF reconditionnement (parallèle mrp).
        # Après engine_motor_menu.xml (menu sous menu_engine_root).
        "views/engine_refurbish_order_views.xml",
        # v19.0.38.22.9 — emplacements recond portés par le type d'opération (PT refurbish).
        "views/stock_picking_type_views.xml",
        # v19.0.38.1.0 (INC-2) — postes de travail custom (engine.workcenter).
        "views/engine_workcenter_views.xml",
        # v19.0.38.2.0 (INC-2b) — nomenclature custom (engine.bom).
        "views/engine_bom_recipe_views.xml",
        # v6 (2026-05-27) : engine_delay_config_views chargé ici car référence
        # menu_engine_config_of_warranty créé dans engine_motor_menu.xml.
        "views/engine_delay_config_views.xml",
        "views/engine_documents_menu.xml",    # pointe vers menu_engine_configuration
        # v19.0.31.0.20 (2026-05-23) : views/engine_type_of_workorder_exclusion_views.xml DROP.
        # Menu Configuration > Atelier > "Exclusions WO par type d'OF" supprimé.
        # Config maintenant dans BOM > Opérations via les 5 booleans applicable_for_*.
        "views/engine_dossier_menus.xml",     # crée menu_engine_dossiers
        # v19.0.38.160.0 (Lot 3b drop chariots) — views/stock_package_views.xml
        # SUPPRIMÉE : extensions list/form/search 100% chariot (chariot_type, state,
        # engine_lot_id, dossier_id sur stock.package). Plus de chariot logiciel.
        "views/engine_referentiel_views.xml",
        "views/stock_location_engine_views.xml",
        "reports/engine_manual_report.xml",
        "views/engine_manual_views.xml",
        # v19.0.38.20.0 : vues planning RECABLÉES sur engine.refurbish.operation
        # (Gantt atelier + action_planning_atelier_gantt). Pont planning.slot ↔
        # operation reconnecté. Chargées après planning (dépendance) pour
        # l'inherit_id ref="planning.planning_view_gantt".
        "views/planning_slot_engine_views.xml",
        "views/planning_atelier_views.xml",
        "views/engine_dashboard_atelier_menu.xml",
        "views/engine_magasin_views.xml",
        "views/engine_magasin_kanban_views.xml",
        # v19.0.38.160.0 (Lot 3b drop chariots) — engine_magasin_chef_orchestre_views.xml
        # SUPPRIMÉE : Kanban « Chef d'orchestre » 100% chariot (magasin_stage sur
        # stock.package). Le dashboard magasin OWL couvre déjà le suivi pièces.
        # Ordre : data type (seed) -> session views (actions) -> template views -> menu.
        "data/engine_control_type_data.xml",
        # v3.25-a (2026-05-15) : seed engine.document.template (chargé après
        # engine_control_type_data.xml car référence les xml_ids des 7 types
        # via ref('control_type_*')).
        "data/engine_document_templates_data.xml",
        "views/engine_control_session_views.xml",
        "views/engine_control_template_views.xml",
        "views/engine_control_menu.xml",
        # engine_control_type_views.xml chargé APRÈS engine_control_menu pour
        # résoudre menu_engine_control parent.
        "views/engine_control_type_views.xml",
        "data/engine_control_templates_data.xml",
        "views/engine_quotation_default_views.xml",
        "data/engine_quotation_default_data.xml",
        # v19.0.33.0.109 — Process Usinage configurable par série moteur.
        # Charge APRÈS engine_motor_menu / engine_control_menu (parent
        # menu_engine_configuration). Le fichier data des configs est seedé
        # par post-migrate 19.0.33.0.109 (idempotent), pas par XML, car il
        # référence des templates dynamiques.
        "views/engine_usinage_process_config_views.xml",
        # v19.0.32.0.23 (2026-05-24) : refonte navbar V3 — drop des menus
        # navbar qui doublonnent le dashboard OWL (10 sub-views par acteur)
        # et création de 2 onglets complémentaires : Magasin (Suivi de stock
        # + Fournisseurs/Rectifieurs) et Référentiels (consultation master).
        # Chargé en DERNIER pour pouvoir référencer tous les parents
        # (menu_engine_root + menu_engine_configuration) et toutes les
        # actions définies plus haut (action_engine_motor, etc.).
        "views/engine_navbar_v3_menus.xml",
        # v19.0.38.81.0 — marques moteur (menu sous menu_engine_config_catalogue,
        # créé dans engine_motor_menu.xml) + rôle catalogue sur le form catégorie.
        "views/engine_brand_views.xml",
        # v19.0.36.0.0 (2026-05-29) — Refactor Phase 3, Sprint 0 : vues + menus
        # Réglages des modèles config (Marques, Catégories, Plans de process,
        # Tracking produits, Dispatch ES, Réassort moteurs, Helper seed BOMs).
        # Chargé en dernier : référence menu_engine_configuration (Réglages).
        "views/engine_refactor_2026_config_views.xml",
        # v19.0.36.3.0 (2026-05-29) — Sprint 2 : matrice couverture garantie M9
        # (vue + menu sous Garantie M9, puis seed Start/Power). Chargé après
        # engine_delay_config_views.xml (parent menu_engine_config_of_warranty).
        "views/engine_warranty_coverage_views.xml",
        "data/engine_warranty_coverage_data.xml",
        # v19.0.38.169.0 (Lot F) — réclamations garantie (RMA). Vue + menu
        # sous Réglages > OF & garantie (parent menu_engine_config_of_warranty,
        # créé dans engine_motor_menu.xml).
        "views/engine_guarantee_claim_views.xml",
        # v19.0.36.6.0 (2026-05-29) — Sprint 8 : charte couleurs process.
        "views/engine_report_color_views.xml",
        "data/engine_report_color_data.xml",
    ],
    "demo": [
        "demo/engine_demo_partners.xml",
        "demo/engine_demo_motors.xml",
        "demo/engine_demo_state_history.xml",
        # v19.0.37.33.0 : engine_demo_sale_orders.xml RETIRÉ — il référence des
        # xmlids inexistants (tmpl_m97 / demo_crm_lead_*) + un champ crm hors
        # depends → crash "External ID not found" sur toute base demo-enabled
        # (sandbox de formation). À réécrire proprement avant de le réactiver.
    ],
    "assets": {
        "web.assets_backend": [
            "octavize_check_engine/static/src/components/**/*",
            # bom_structure_tree (bjet LGPL-3, rebrand oct_) — couvert par
            # components/**/* ci-dessus, plus le patch sur web.Notebook :
            "octavize_check_engine/static/src/core/**/*",
            "octavize_check_engine/static/src/dashboard/scss/**/*",
            "octavize_check_engine/static/src/dashboard/js/**/*",
            "octavize_check_engine/static/src/dashboard/xml/**/*",
            "octavize_check_engine/static/src/css/**/*",
            # v19.0.38.17.0 (drop mrp — étape E) : patch shopfloor (tablette mrp)
            # retiré du bundle — il importait le composant mrp.MrpDisplayRecord
            # qui disparaît à l'uninstall mrp (sinon bundle JS cassé). La tablette
            # opérateur sera rebâtie sur engine.refurbish.operation en F.
        ],
    },
    "external_dependencies": {
        # v19.0.36.42.0 (2026-05-30) — retrait de "barcode" : la lib python
        # python-barcode n'est jamais importée par le module (les occurrences
        # "barcode" sont le modèle natif barcode.rule ou des variables locales).
        # Bloquait l'upgrade sur le serveur reconstruit (metadata absente).
        # qrcode (réception) est installé et fonctionne sans déclaration.
        "python": [],
    },
    "post_init_hook": "_post_init_engine_core",
    "installable": True,
    "application": True,
}
