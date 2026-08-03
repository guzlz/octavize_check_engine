"""v19.0.35.0.35 (Augustin 2026-05-27) — Correction de l'heuristique
v35.0.34 + revert des bom_lines mal basculées.

v35.0.34 utilisait `'culasse' in product.display_name.lower()` pour
matcher les bom_lines à basculer vers l'op Rectif Culasse. Trop large :
la 'Pompe à huile culasse' (product 222) a été basculée à tort.

Bonne heuristique : matcher `product_tmpl_id.engine_rectif_mode ==
'culasse'`. Ce flag est posé délibérément sur les templates Kit Culasse
(id=232 'Kit Culasse Porsche'), c'est la marque officielle d'un produit
rectif culasse.

Cette migration :
1. Trouve toutes les bom_lines actuellement sur op Rectif Culasse dont
   le product n'a PAS engine_rectif_mode='culasse' → revert vers l'op
   Fabrication (workcenter_montage_moteur).
2. Bascule les bom_lines correctes (product avec rectif_mode='culasse')
   qui ne sont pas encore sur l'op Rectif Culasse → idempotent.
"""

import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})

    Tmpl = env["product.template"]
    if "engine_rectif_mode" not in Tmpl._fields:
        _logger.warning(
            "[v35.0.35] engine_rectif_mode absent sur product.template — skip."
        )
        return

    fab_wc = env.ref(
        "octavize_check_engine.workcenter_montage_moteur",
        raise_if_not_found=False,
    )
    Bom = env["mrp.bom"]
    boms = Bom.search([("is_engine_bom", "=", True)])
    total_reverted = 0
    total_forwarded = 0
    for bom in boms:
        op_rectif_culasse = bom.operation_ids.filtered(
            lambda o: o.engine_rectif_subassembly == "culasse"
        )[:1]
        op_fab = False
        if fab_wc:
            op_fab = bom.operation_ids.filtered(
                lambda o: o.workcenter_id == fab_wc
            )[:1]
        if not op_rectif_culasse:
            continue
        # 1. Revert bom_lines mal basculées vers Rectif Culasse.
        wrongly_on_rectif = bom.bom_line_ids.filtered(
            lambda l: (
                l.operation_id == op_rectif_culasse
                and l.product_id
                and l.product_id.product_tmpl_id.engine_rectif_mode != "culasse"
            )
        )
        if wrongly_on_rectif:
            wrongly_on_rectif.write({
                "operation_id": op_fab.id if op_fab else False,
            })
            total_reverted += len(wrongly_on_rectif)
            _logger.info(
                "[v35.0.35] BOM %s : %s bom_line(s) REVERTée(s) hors "
                "Rectif Culasse (heuristique v35.0.34 trop large) → op=%s "
                "— products=%s",
                bom.display_name,
                len(wrongly_on_rectif),
                op_fab.name if op_fab else "False",
                wrongly_on_rectif.mapped("product_id.display_name"),
            )
        # 2. Forward bom_lines correctes (product rectif_mode='culasse')
        # pas encore sur op Rectif Culasse.
        candidates = bom.bom_line_ids.filtered(
            lambda l: (
                l.product_id
                and l.product_id.product_tmpl_id.engine_rectif_mode == "culasse"
                and l.operation_id != op_rectif_culasse
            )
        )
        if candidates:
            candidates.write({"operation_id": op_rectif_culasse.id})
            total_forwarded += len(candidates)
            _logger.info(
                "[v35.0.35] BOM %s : %s bom_line(s) basculée(s) vers op "
                "Rectif Culasse — products=%s",
                bom.display_name,
                len(candidates),
                candidates.mapped("product_id.display_name"),
            )

    _logger.info(
        "[v35.0.35] Migration terminée — %s bom_lines revert + %s forward.",
        total_reverted, total_forwarded,
    )
