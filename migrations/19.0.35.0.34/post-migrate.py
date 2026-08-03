"""v19.0.35.0.34 (Augustin 2026-05-27) — Bascule des bom_lines des sous-BOM
Culasse vers l'op routing Rectif Culasse.

Contexte : le rectifieur culasse pré-assemble la culasse au moment de la
rectif (montage soupapes/ressorts/guides/sièges dans la culasse). Donc le
kit culasse (les 26 leaves par banque) doit être consommé par le WO Rectif
Culasse, pas par le WO Fab final.

Mécanique Odoo native (mrp_production.py:1317) :
    operation = bom_line.operation_id.id or
                line_data['parent_line'] and line_data['parent_line'].operation_id.id

Quand on explose la cascade phantom, chaque leaf hérite de l'operation_id
de la parent_line (= la bom_line dans la BOM ROOT qui pointe vers la
sous-BOM phantom). Donc pour propager aux 26+26 leaves Culasse B1/B2, il
suffit de modifier les 2 bom_lines de la BOM ROOT qui pointent vers les
Culasses B1 et B2 — pas besoin de toucher les sous-BOM elles-mêmes.

Idempotent : skip les bom_lines déjà migrées.

Périmètre : toutes les BOM ROOT engine (is_engine_bom=True) dont le routing
a une op Rectif Culasse (engine_rectif_subassembly='culasse'). Pour chacune,
matche les bom_lines dont le product contient 'culasse' dans son nom et
bascule leur operation_id vers l'op Rectif Culasse.
"""

import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})

    if "engine_rectif_subassembly" not in env["mrp.routing.workcenter"]._fields:
        _logger.warning(
            "[v35.0.34] engine_rectif_subassembly absent — skip migration."
        )
        return

    Bom = env["mrp.bom"]
    boms = Bom.search([("is_engine_bom", "=", True)])
    total_updated = 0
    for bom in boms:
        op_rectif_culasse = bom.operation_ids.filtered(
            lambda o: o.engine_rectif_subassembly == "culasse"
        )[:1]
        if not op_rectif_culasse:
            _logger.info(
                "[v35.0.34] BOM %s : pas d'op Rectif Culasse — skip.",
                bom.display_name,
            )
            continue
        candidates = bom.bom_line_ids.filtered(
            lambda l: (
                l.product_id
                and "culasse" in (l.product_id.display_name or "").lower()
                and l.operation_id != op_rectif_culasse
            )
        )
        if not candidates:
            continue
        candidates.write({"operation_id": op_rectif_culasse.id})
        total_updated += len(candidates)
        _logger.info(
            "[v35.0.34] BOM %s : %s bom_line(s) basculée(s) vers op Rectif "
            "Culasse %s — products=%s",
            bom.display_name,
            len(candidates),
            op_rectif_culasse.name,
            candidates.mapped("product_id.display_name"),
        )

    _logger.info(
        "[v35.0.34] Migration terminée — %s bom_lines basculées au total.",
        total_updated,
    )
