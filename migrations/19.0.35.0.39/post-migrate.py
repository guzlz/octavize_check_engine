"""v19.0.35.0.39 (Augustin 2026-05-27) — Réinstaure la validation magasin
manuelle au finish du sablage.

Décision : le magasin va chercher le chariot à la sortie du sablage.
Le chariot reste donc à Zone Sablage avec engine_pending_arrival_dest_id
posé (= 'À réceptionner' col 1 dashboard magasin) jusqu'au clic
'Valider l'arrivée' du magasinier.

Idempotent : pose engine_require_manual_validation_at_finish=True sur
toutes les ops Sablage (workcenter Sablage avec engine_workflow_code)
qui ne l'ont pas déjà.
"""

import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})

    sanding_wc = env.ref(
        "octavize_check_engine.workcenter_motor_sanding",
        raise_if_not_found=False,
    )
    if not sanding_wc:
        _logger.warning(
            "[v35.0.39] workcenter_motor_sanding introuvable — skip."
        )
        return

    ops = env["mrp.routing.workcenter"].search([
        ("workcenter_id", "=", sanding_wc.id),
        ("engine_require_manual_validation_at_finish", "=", False),
    ])
    if not ops:
        _logger.info(
            "[v35.0.39] Toutes les ops Sablage ont déjà la validation "
            "manuelle activée — skip."
        )
        return
    ops.write({"engine_require_manual_validation_at_finish": True})
    _logger.info(
        "[v35.0.39] %s op(s) Sablage mises à validation magasin manuelle "
        "au finish — ids=%s",
        len(ops), ops.ids,
    )
