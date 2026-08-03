"""v19.0.38.9.0 (drop mrp — étape C) — Retrait des 7 vues custom mrp_*.xml.

Les vues custom qui étendaient/définissaient l'UI des modèles natifs mrp
(mrp.production / mrp.workorder / mrp.bom / mrp.workcenter / routing) sont
retirées du manifest : le flux atelier vit désormais sur engine.refurbish.* /
engine.bom / engine.workcenter. mrp continue de tourner sur ses vues NATIVES
jusqu'à son DROP complet (étape E).

On supprime explicitement les vues stale AVANT le rebuild du registre. Les
champs engine_* qu'elles affichaient existent encore (modèles mrp présents),
donc la validation combinée ne planterait pas — mais le nettoyage explicite
évite tout effet de bord de combinaison de vue stale (piège qui a piégé 3×, cf
feedback_odoo19_drop_field_stale_view).
"""

VIEW_XMLIDS = (
    "mrp_production_view_form_inherit_engine_control",
    "view_mrp_workorder_form",
    "mrp_production_workorder_form_view_inherit_engine_chariot",
    "mrp_workcenter_form_inherit_engine_rectif",
    "view_mrp_bom_form_engine_drop_chatter",
    "view_mrp_routing_workcenter_form_engine",
    "mrp_production_view_form",
    "views_mrp_production_view_search",
    "view_mrp_production_calendar_motor",
    # vue bom_structure orpheline (retirée du manifest en B, fichier supprimé en C).
    "mrp_bom_form_view_oct_structure",
    "mrp_production_form_view_oct_structure",
)
ACTION_XMLIDS = (
    "action_engine_rectif_workorders",
    "action_mrp_production_form",
)


def migrate(cr, version):
    cr.execute(
        """
        DELETE FROM ir_ui_view
         WHERE id IN (
            SELECT res_id FROM ir_model_data
             WHERE module = 'octavize_check_engine'
               AND model = 'ir.ui.view'
               AND name IN %s
         )
        """,
        (VIEW_XMLIDS,),
    )
    cr.execute(
        """
        DELETE FROM ir_act_window
         WHERE id IN (
            SELECT res_id FROM ir_model_data
             WHERE module = 'octavize_check_engine'
               AND model = 'ir.actions.act_window'
               AND name IN %s
         )
        """,
        (ACTION_XMLIDS,),
    )
    cr.execute(
        """
        DELETE FROM ir_model_data
         WHERE module = 'octavize_check_engine'
           AND name IN %s
        """,
        (VIEW_XMLIDS + ACTION_XMLIDS,),
    )
