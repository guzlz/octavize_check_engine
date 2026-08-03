# -*- coding: utf-8 -*-
"""v19.0.38.157.0 (2026-06-08) — Retrait des 7 wizards « chariot » dormants.

Lot 1 de la refonte « code mort chariot ». Les 7 wizards suivants (+ leurs
vues / actions / menus / ACL) sont entièrement supprimés du module :

  - engine.chariot.create.wizard
  - engine.chariot.assign.wizard
  - engine.chariot.transfer.wizard
  - engine.cart.to.warehouse.wizard (+ .line)
  - engine.sablage.cart.assignment.wizard (+ engine.sablage.cart.assignment.line)
  - engine.es.chariot.storage.wizard (+ .line)
  - engine.refurbish.fill.chariot.wizard (+ engine.refurbish.fill.subassembly /
    engine.refurbish.fill.line)

Aucun flux ne les appelle (code dormant). Les lanceurs UI (boutons header
stock.package, bouton « Remplir le chariot » de l'OF, action+menu « Chariots
(parc) ») sont retirés des vues dans le même commit.

Ce pre-migrate purge les enregistrements DB devenus STALE pour éviter qu'une
vue/action/menu résiduel ne casse la validation combinée à l'upgrade (piège
récurrent, cf feedback_odoo19_drop_field_stale_view). Pur SQL idempotent,
DELETE défensifs (suppriment 0 ligne si déjà absent).

NB : models/engine_chariot_transfer.py (extension stock.package qui porte la
primitive _engine_transfer_to_location) est CONSERVÉ — il est utilisé par
engine.stock.flow et un test d'invariant, pas seulement par le wizard supprimé.
"""
import logging

_logger = logging.getLogger(__name__)

MODULE = "octavize_check_engine"

# Modèles wizard supprimés (transients) — purge ir_model_access + ir_model.
WIZARD_MODELS = (
    "engine.chariot.create.wizard",
    "engine.chariot.assign.wizard",
    "engine.chariot.transfer.wizard",
    "engine.cart.to.warehouse.wizard",
    "engine.cart.to.warehouse.wizard.line",
    "engine.sablage.cart.assignment.wizard",
    "engine.sablage.cart.assignment.line",
    "engine.es.chariot.storage.wizard",
    "engine.es.chariot.storage.wizard.line",
    "engine.refurbish.fill.chariot.wizard",
    "engine.refurbish.fill.subassembly",
    "engine.refurbish.fill.line",
)

# xmlids des vues supprimées (form des wizards + list dédiée du pool de chariots).
VIEW_XMLIDS = (
    "view_engine_chariot_create_wizard_form",
    "view_engine_chariot_assign_wizard_form",
    "engine_chariot_transfer_wizard_form",
    "view_engine_cart_to_warehouse_wizard_form",
    "view_engine_sablage_cart_assignment_wizard_form",
    "view_engine_es_chariot_storage_wizard_form",
    "view_engine_fill_chariot_wizard_form",
    "view_engine_chariots_list",
)

# xmlids des actions act_window supprimées.
ACTION_XMLIDS = (
    "action_engine_chariot_create_wizard",
    "action_engine_chariot_assign_wizard",
    "action_engine_chariot_transfer_wizard",
    "action_engine_cart_to_warehouse_wizard",
    "action_engine_sablage_cart_assignment_wizard",
    "action_engine_es_chariot_storage_wizard",
    "action_engine_chariots",
)

# xmlids des menus supprimés.
MENU_XMLIDS = (
    "menu_engine_magasin_chariot_transfer",
    "menu_engine_chariots",
)


def migrate(cr, version):
    # 1) Vues stale (par xmlid) — par sécurité aussi par modèle wizard porté.
    cr.execute(
        """
        DELETE FROM ir_ui_view
         WHERE id IN (
            SELECT res_id FROM ir_model_data
             WHERE module = %s AND model = 'ir.ui.view' AND name IN %s
         )
            OR model IN %s
        """,
        (MODULE, VIEW_XMLIDS, WIZARD_MODELS),
    )

    # 2) Menus stale (par xmlid) AVANT les actions (FK action_id).
    cr.execute(
        """
        DELETE FROM ir_ui_menu
         WHERE id IN (
            SELECT res_id FROM ir_model_data
             WHERE module = %s AND model = 'ir.ui.menu' AND name IN %s
         )
        """,
        (MODULE, MENU_XMLIDS),
    )

    # 3) Actions act_window stale (par xmlid).
    cr.execute(
        """
        DELETE FROM ir_act_window
         WHERE id IN (
            SELECT res_id FROM ir_model_data
             WHERE module = %s AND model = 'ir.actions.act_window' AND name IN %s
         )
        """,
        (MODULE, ACTION_XMLIDS),
    )

    # 4) ACL des modèles wizard supprimés (par modèle technique).
    cr.execute(
        """
        DELETE FROM ir_model_access
         WHERE model_id IN (
            SELECT id FROM ir_model WHERE model IN %s
         )
        """,
        (WIZARD_MODELS,),
    )

    # 5) ir_model_data résiduels (vues + actions + menus + ACL + modèles).
    cr.execute(
        """
        DELETE FROM ir_model_data
         WHERE module = %s
           AND (
               (model = 'ir.ui.view' AND name IN %s)
            OR (model = 'ir.actions.act_window' AND name IN %s)
            OR (model = 'ir.ui.menu' AND name IN %s)
           )
        """,
        (MODULE, VIEW_XMLIDS, ACTION_XMLIDS, MENU_XMLIDS),
    )

    # 6) ir_model des modèles wizard supprimés (cascade ir_model_data du model +
    #    ir_model_fields). Laisse Odoo gérer la cascade FK standard.
    cr.execute("DELETE FROM ir_model WHERE model IN %s", (WIZARD_MODELS,))

    _logger.info(
        "[38.157] 7 wizards chariot purgés : %s vues, %s actions, %s menus, "
        "%s modèles.",
        len(VIEW_XMLIDS), len(ACTION_XMLIDS), len(MENU_XMLIDS),
        len(WIZARD_MODELS),
    )
