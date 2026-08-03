# -*- coding: utf-8 -*-
"""v19.0.37.36.0 (purge multi-OF) — DROP COLUMN parent_assembly_production_id.

Le champ mrp.production.parent_assembly_production_id (lien faible multi-OF)
est supprimé du modèle : il n'était écrit que par _do_action_create_rectif_mos
(supprimé dans cette version) et n'était jamais lu. On droppe la colonne
orpheline en pre-migrate (avant rechargement des modèles sans le champ).
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute(
        "ALTER TABLE mrp_production DROP COLUMN IF EXISTS parent_assembly_production_id"
    )
    _logger.info(
        "[37.36.0] colonne mrp_production.parent_assembly_production_id droppée (purge multi-OF)."
    )
