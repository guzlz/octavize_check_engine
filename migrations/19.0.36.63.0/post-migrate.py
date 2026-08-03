# -*- coding: utf-8 -*-
"""v19.0.36.63.0 (2026-05-31) — Balayage colonne SQL orpheline.

Nettoyage cosmétique pur (aucun impact fonctionnel). La colonne
`mrp_workorder.engine_rectif_product_id` est un résidu : le champ Odoo
correspondant a été supprimé du modèle dès v33.0.57 (« fake compat retournant
toujours False »), mais la colonne SQL est restée en base. Plus aucun champ
ORM ne la pilote, aucun code ne la lit (cf audit 2026-05-31).

`engine_inter_wo_picking_id` (l'autre fake compat) a déjà été nettoyée — sa
colonne n'existe plus en base.

On supprime donc juste la colonne morte si elle existe encore (idempotent).
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        ALTER TABLE mrp_workorder
        DROP COLUMN IF EXISTS engine_rectif_product_id
    """)
    # Sécurité : nettoie aussi l'éventuel ir_model_fields orphelin (au cas où
    # un enregistrement de champ subsisterait sans colonne ni déclaration).
    cr.execute("""
        DELETE FROM ir_model_fields
         WHERE model = 'mrp.workorder'
           AND name IN ('engine_rectif_product_id', 'engine_inter_wo_picking_id')
    """)
    _logger.info("[63.0] colonne morte mrp_workorder.engine_rectif_product_id balayée.")
