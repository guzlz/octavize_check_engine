"""v19.0.35.0.6 (Augustin 2026-05-26) — Pose engine_restrict_package_id
sur les move_raw des MO engine existantes (MATCHING/ES/USINAGE/GARANTIE
en cours).

Le field engine_restrict_package_id est nouveau (v35.0.6) : il restreint
l'action_assign d'un stock.move aux quants présents dans un chariot
précis. Pose automatique à la création MO engine via action_confirm
(cf mrp_production.py). Pour les MO déjà confirmées avant la v35.0.6,
on rattrape ici.

Mécanique : pour chaque MO engine non-cancel/done, on récupère le
chariot du dossier (matching/es/usinage/garantie) via
engine.dossier._engine_get_chariot() et on l'écrit sur tous les
move_raw qui ne l'ont pas déjà.

Idempotent : skip les moves déjà restreints au bon chariot.
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = _get_env(cr)

    engine_companies = env["res.company"].search([
        ("engine_workshop_enabled", "=", True),
    ])
    if not engine_companies:
        _logger.info(
            "[v35.0.6 migration] Pas de company avec engine_workshop_enabled "
            "→ skip.",
        )
        return

    productions = env["mrp.production"].search([
        ("company_id", "in", engine_companies.ids),
        ("dossier_id", "!=", False),
        ("state", "not in", ("done", "cancel")),
    ])
    if not productions:
        _logger.info("[v35.0.6 migration] Pas de MO engine éligibles.")
        return

    total_moves = 0
    for production in productions:
        dossier = production.dossier_id
        chariot = dossier._engine_get_chariot()
        if not chariot:
            _logger.info(
                "[v35.0.6 migration] MO %s : pas de chariot trouvé pour "
                "dossier %s (type_OF=%s) → skip.",
                production.name, dossier.ref, dossier.type_OF,
            )
            continue
        moves_to_restrict = production.move_raw_ids.filtered(
            lambda m: m.state not in ("cancel", "done")
            and m.engine_restrict_package_id != chariot
        )
        if moves_to_restrict:
            moves_to_restrict.write({
                "engine_restrict_package_id": chariot.id,
            })
            total_moves += len(moves_to_restrict)
            _logger.info(
                "[v35.0.6 migration] MO %s : %s move_raw restreints au "
                "chariot %s (dossier %s).",
                production.name, len(moves_to_restrict),
                chariot.name, dossier.ref,
            )

    _logger.info(
        "[v35.0.6 migration] Total : %s move_raw restreints sur %s MO engine.",
        total_moves, len(productions),
    )


def _get_env(cr):
    from odoo.api import Environment
    from odoo import SUPERUSER_ID

    return Environment(cr, SUPERUSER_ID, {})
