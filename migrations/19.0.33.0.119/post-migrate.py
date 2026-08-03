# -*- coding: utf-8 -*-
"""Post-migrate v19.0.33.0.119 — Recompute engine_unified_status.

Add du statut "pending_diagnosis" (⏳ À diagnostiquer) pour les quants
liés à un lot démonté du moteur mais sans verdict CQ encore validé.
Avant : ces quants étaient à tort marqués "★ Neuf" (trompeur côté UX).

Cette migration force le recompute sur tous les quants qui ont
actuellement engine_unified_status='new' ET dont le lot est lié à un
dossier engine (= pièce démontée). Ils basculeront vers
'pending_diagnosis' ou autre statut selon leur verdict CQ actuel.
"""

import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    # Tous les quants 'new' qui ont un lot lié à un engine.dossier (= pièces
    # démontées). Ces quants doivent passer à 'pending_diagnosis' (ou autre
    # selon verdict CQ existant) une fois recompute.
    quants = env["stock.quant"].search([
        ("engine_unified_status", "=", "new"),
        ("lot_id.engine_dossier_id", "!=", False),
    ])
    if not quants:
        _logger.info(
            "[v33.0.119 post] Aucun quant 'new' rattaché à un dossier engine. "
            "Recompute skip."
        )
        return

    _logger.info(
        "[v33.0.119 post] %s quants 'new' à recompute (rattachés à un "
        "dossier engine).",
        len(quants),
    )
    # Force le recompute du field stored compute.
    quants.invalidate_recordset(["engine_unified_status"])
    quants._compute_engine_unified_status()
    env.flush_all()

    # Stats après recompute.
    new_after = quants.filtered(lambda q: q.engine_unified_status == "new")
    pending = quants.filtered(
        lambda q: q.engine_unified_status == "pending_diagnosis"
    )
    _logger.info(
        "[v33.0.119 post] Recompute terminé. Répartition : %s pending_diagnosis, "
        "%s restés 'new' (anomalie), %s autres statuts.",
        len(pending), len(new_after),
        len(quants) - len(new_after) - len(pending),
    )
