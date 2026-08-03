# -*- coding: utf-8 -*-
"""v19.0.38.160.0 (2026-06-08) — Lot 3b (dernier) du retrait du code mort « chariot ».

Le Lot 3a a retiré les CHAMPS chariot du FLUX (engine.refurbish.*, engine.dossier,
stock.move, engine.stock.flow). CE LOT retire le RESTE :
  - le modèle stock.package custom lui-même (models/stock_package.py — TOUS les
    champs chariot : chariot_type, state, engine_lot_id, dossier_id,
    preparation_state, assembly_prep_started, engine_pending_arrival_dest_id,
    engine_magasin_arrived, rectif_expected_return_date + computes) ;
  - le modèle kanban « chef d'orchestre » (stock_package_magasin.py : magasin_stage) ;
  - le flag stock.package.type.engine_is_chariot ;
  - les pointeurs dossier→chariot résiduels (chariot_extraction_id) + le pointeur
    engine.control.session.package_id ;
  - les rapports/étiquette/fiche chariot + le type de colis « Chariot roulant » ;
  - les data chariot (séquence CHM-, règle barcode motor_chariot, scan steps chariot).

Ce pre-migrate purge DÉFENSIVEMENT les VUES STALE en DB qui référenceraient encore
un champ/bouton chariot supprimé, pour que `-u octavize_check_engine` passe (piège
récurrent, cf [[feedback_odoo19_drop_field_stale_view]]). Il purge aussi les
ir.model.data (vues/actions/menus) des reports chariot + du type de colis supprimés.

ATTENTION (calque EXACT du pre-migrate 38.159) : `arch_db` est un jsonb en v19 →
en `::text` les guillemets sont ÉCHAPPÉS (name=\"x\") donc un fragment `name="x"`
ne matche JAMAIS. On cible le token NU. Les commentaires de vue contenant ces
tokens ont été neutralisés dans les fichiers de vue GARDÉS (vérifié : aucun fichier
views/ courant ne porte un de ces tokens), donc pas de faux-purge du form courant.

Le DROP COLUMN défensif + l'archivage/suppression des packages chariot résiduels =
post-migrate.py (tourne APRÈS la synchro schéma). Pur SQL idempotent, DELETE
défensifs (0 ligne si déjà absent).
"""
import logging

_logger = logging.getLogger(__name__)

MODULE = "octavize_check_engine"

# Tokens NUS des champs/boutons chariot SUPPRIMÉS (vues stale éventuelles). Tous
# distincts des champs natifs/gardés → aucun faux-match.
STALE_ARCH_TOKENS = (
    "chariot_type",
    "preparation_state",
    "is_ready_for_assembly",
    "kit_culasse_ready",
    "kit_culasse_applicable",
    "assembly_prep_started",
    "engine_pending_arrival_dest_id",
    "engine_magasin_arrived",
    "engine_quants_summary",
    "engine_is_chariot",
    "action_send_to_fabrication",
    "action_scrap_replace_lots_now",
    "action_open_kit_culasse_preparation",
    "magasin_stage",
    "chariot_extraction_id",
    "chariot_es_id",
    "chariot_es_quant_ids",
    "chariot_ids",
)

# xmlid des ir.model.data des records XML chariot supprimés des fichiers de data
# (reports, type de colis, vues, actions, séquence, règle barcode, scan steps).
# Leur ir.model.data n'est plus rechargé (record retiré du fichier) : on purge le
# pointeur + le record cible. Idempotent.
STALE_XMLIDS = (
    # Étiquette / fiche chariot Zebra + A4 (reports supprimés)
    "action_chariot_label_zebra",
    "chariot_label_zebra",
    "paperformat_chariot_zebra_62x40",
    "action_chariot_fiche_a4",
    "chariot_fiche_a4",
    "paperformat_chariot_fiche_a4",
    # Type de colis « Chariot roulant »
    "engine_chariot_package_type",
    # Vues / action / vue-action « Chef d'orchestre » magasin
    "view_stock_package_kanban_chef_orchestre",
    "view_stock_package_search_chef_orchestre",
    "action_engine_magasin_chef_orchestre",
    "action_engine_magasin_chef_orchestre_view_kanban",
    # Extensions de vue stock.package 100% chariot
    "view_stock_package_list_engine",
    "view_stock_package_form_engine",
    "view_stock_package_search_engine",
    # Data chariot
    "seq_engine_chariot_barcode",
    "barcode_rule_motor_chariot",
    "scan_step_matching_open_chariot",
    "scan_step_matching_start_demontage",
    "scan_step_extraction_cart_to_warehouse",
)


def migrate(cr, version):
    # 1) Purge des VUES STALE par token nu (calque 38.159).
    purged_views = 0
    for token in STALE_ARCH_TOKENS:
        like = "%" + token + "%"
        cr.execute(
            """
            SELECT v.id FROM ir_ui_view v
             WHERE v.arch_db::text LIKE %s
               AND v.id IN (
                   SELECT res_id FROM ir_model_data
                    WHERE module = %s AND model = 'ir.ui.view'
               )
            """,
            (like, MODULE),
        )
        ids = tuple(r[0] for r in cr.fetchall())
        if not ids:
            _logger.info("[38.160] purge vues stale « %s » : 0 ligne(s).", token)
            continue
        cr.execute(
            "DELETE FROM ir_model_data WHERE model = 'ir.ui.view' AND res_id IN %s",
            (ids,),
        )
        cr.execute("DELETE FROM ir_ui_view WHERE id IN %s", (ids,))
        purged_views += len(ids)
        _logger.info(
            "[38.160] purge vues stale « %s » : %s vue(s) %s.",
            token, len(ids), list(ids),
        )

    # 2) Purge des ir.model.data + records cibles des XML chariot retirés des data.
    #    On résout d'abord (module, name) → (model, res_id), puis on supprime le
    #    record cible (vue/action/report/menu/seq/règle/scan step) et son pointeur.
    purged_data = 0
    MODEL_TABLE = {
        "ir.ui.view": "ir_ui_view",
        "ir.actions.report": "ir_act_report_xml",
        "ir.actions.act_window": "ir_act_window",
        "ir.actions.act_window.view": "ir_act_window_view",
        "ir.ui.menu": "ir_ui_menu",
        "report.paperformat": "report_paperformat",
        "stock.package.type": "stock_package_type",
        "ir.sequence": "ir_sequence",
        "barcode.rule": "barcode_rule",
        "engine.scan.step": "engine_scan_step",
    }
    for name in STALE_XMLIDS:
        cr.execute(
            "SELECT id, model, res_id FROM ir_model_data WHERE module = %s AND name = %s",
            (MODULE, name),
        )
        row = cr.fetchone()
        if not row:
            continue
        imd_id, model, res_id = row
        table = MODEL_TABLE.get(model)
        if table and res_id:
            try:
                cr.execute(
                    "DELETE FROM %s WHERE id = %%s" % table, (res_id,)
                )
            except Exception as exc:  # noqa: BLE001
                # FK/contrainte : on laisse l'ORM gérer au reload ; on purge au
                # moins le pointeur ir_model_data pour ne pas re-résoudre un xmlid
                # vers un record fantôme.
                _logger.info(
                    "[38.160] DELETE %s id=%s (xmlid %s) ignoré : %s",
                    table, res_id, name, exc,
                )
        cr.execute("DELETE FROM ir_model_data WHERE id = %s", (imd_id,))
        purged_data += 1
        _logger.info("[38.160] purge xmlid chariot « %s » (%s).", name, model)

    _logger.info(
        "[38.160] Lot 3b drop chariots : %s vue(s) stale + %s xmlid(s) chariot "
        "purgé(s). DROP COLUMN + archivage packages = post-migrate.",
        purged_views, purged_data,
    )
