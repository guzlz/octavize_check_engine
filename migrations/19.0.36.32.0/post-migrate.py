# -*- coding: utf-8 -*-
"""v19.0.36.32.0 (2026-05-29) — S1-C : drop colonnes 7 champs routing v34-deprecated.

engine_has_picking_before/after + engine_picking_before/after_src/dest +
engine_require_magasin_validation ont été supprimés du modèle
mrp.routing.workcenter (remplacés dès v34 par engine_chariot_dest_at_start/
finish). Cette migration retire les colonnes SQL orphelines. Idempotente.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    for col in (
        "engine_has_picking_before",
        "engine_has_picking_after",
        "engine_picking_before_src",
        "engine_picking_before_dest",
        "engine_picking_after_src",
        "engine_picking_after_dest",
        "engine_require_magasin_validation",
    ):
        cr.execute(
            "ALTER TABLE mrp_routing_workcenter DROP COLUMN IF EXISTS %s" % col
        )
    _logger.info("[S1-C v32] 7 colonnes routing v34-deprecated droppées (si présentes).")
