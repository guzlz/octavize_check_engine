# -*- coding: utf-8 -*-
"""Post-migrate v19.0.33.0.107 — Seed engine.routing.workcenter.type_config.

Augustin 2026-05-25 : nouveau model `engine.routing.workcenter.type_config`
qui stocke 1 record par opération × type_OF (Matching/ES/Garantie/Usinage).

Migration : pour chaque mrp.routing.workcenter existante, créer 4 records :
- MATCHING : applicable=True + tous les fields engine_* copiés (la config
  actuelle est celle de Matching, on la reporte intégralement).
- ES : applicable selon workcenter (True pour VALO/SAND, False sinon),
  fields engine_* copiés en seed (le user ajustera ensuite).
- GARANTIE : applicable=True + fields copiés (workflow proche Matching).
- USINAGE : applicable=False par défaut (WO créés manuellement par
  engine.dossier._ensure_usinage_production).
"""

import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)

ES_APPLICABLE_CODES = ("VALO", "SAND")


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    TypeConfig = env["engine.routing.workcenter.type_config"]
    ops = env["mrp.routing.workcenter"].search([])
    _logger.info(
        "[v33.0.107 seed] %s mrp.routing.workcenter à initialiser.",
        len(ops),
    )

    seeded = 0
    for op in ops:
        existing = {
            cfg.type_OF: cfg for cfg in op.engine_type_config_ids
        }
        wc_code = (op.workcenter_id.code or "").upper() if op.workcenter_id else ""
        es_applicable = wc_code in ES_APPLICABLE_CODES

        common_fields = {
            "has_picking_before": op.engine_has_picking_before,
            "picking_before_src_id": op.engine_picking_before_src.id or False,
            "picking_before_dest_id": op.engine_picking_before_dest.id or False,
            "has_picking_after": op.engine_has_picking_after,
            "picking_after_src_id": op.engine_picking_after_src.id or False,
            "picking_after_dest_id": op.engine_picking_after_dest.id or False,
            "require_magasin_validation": op.engine_require_magasin_validation,
            "trigger_unbuild": op.engine_trigger_unbuild,
            "control_type_id": op.engine_control_type_id.id or False,
            "require_qc_to_finish": op.engine_require_qc_to_finish,
            "is_rectif_op": op.engine_is_rectif_op,
            "rectif_subassembly": op.engine_rectif_subassembly or False,
            "scrap_replace_lots_at_finish": op.engine_scrap_replace_lots_at_finish,
            "check_replace_lots_at_start": op.engine_check_replace_lots_at_start,
        }

        for type_of, applicable_default in (
            ("MATCHING", True),
            ("ES", es_applicable),
            ("GARANTIE", True),
            ("USINAGE", False),
        ):
            if type_of in existing:
                continue  # déjà seedé (idempotent)
            vals = {
                "routing_workcenter_id": op.id,
                "type_OF": type_of,
                "applicable": applicable_default,
            }
            vals.update(common_fields)
            TypeConfig.create(vals)
            seeded += 1

    _logger.info(
        "[v33.0.107 seed] %s engine.routing.workcenter.type_config créés.",
        seeded,
    )
