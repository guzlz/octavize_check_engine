"""v19.0.38.8.0 (drop mrp — étape B) — Retrait du sous-système bom_structure.

Le sous-système bom_structure (importé bjet_mrp_bom_structure LGPL-3, rebrand
oct_) ajoutait `oct_product_categ_id` sur mrp.bom.line + un onglet « BOM
Structure » sur le form mrp.bom (widget oct_bom_structure_tree). Il est retiré :
le widget + l'arbre vivent désormais sur engine.bom (RPC autonome
engine.bom.oct_get_bom_structure_data, sans la couche DDD bom_structure/).

On supprime les 2 vues stale AVANT le rebuild du registre. Sinon la validation
combinée du form mrp.bom hérité plante sur le champ `oct_product_categ_id`
disparu (piège classique vue stale → upgrade cassé, cf
feedback_odoo19_drop_field_stale_view, qui a piégé 3×).
"""

VIEW_XMLIDS = (
    "mrp_bom_form_view_oct_structure",
    "mrp_production_form_view_oct_structure",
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
        DELETE FROM ir_model_data
         WHERE module = 'octavize_check_engine'
           AND model = 'ir.ui.view'
           AND name IN %s
        """,
        (VIEW_XMLIDS,),
    )
