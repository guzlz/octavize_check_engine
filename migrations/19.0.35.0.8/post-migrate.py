"""v19.0.35.0.8 (Augustin 2026-05-26) — Re-assignation des move_raw des
MO engine en cours avec contrainte chariot.

Contexte : avant v35.0.8, engine_restrict_package_id était posé APRÈS
super().action_confirm() dans mrp.production.action_confirm. Or le natif
super() déclenche _action_assign() pour les move at_confirm (notre PT 88
"Cycle moteur") AVANT que notre filter package_id soit actif. Conséquence :
les move_lines initiales étaient réservées depuis tout le warehouse
(racine v35), pas depuis le chariot du dossier.

Cette migration force la re-réservation pour toutes les MO engine en
cours :
1. Pose engine_restrict_package_id = chariot du dossier (idempotent).
2. _do_unreserve() sur les move_raw non-done.
3. _action_assign() pour re-réserver avec notre filter actif.

Si la pièce n'est pas sur le chariot → move reste non réservé →
state reservation incomplet → WO Fab blocked → workflow magasin doit
compléter le chariot via wizard prépa.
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
        return

    productions = env["mrp.production"].search([
        ("company_id", "in", engine_companies.ids),
        ("dossier_id", "!=", False),
        ("state", "not in", ("done", "cancel")),
    ])
    if not productions:
        return

    total_moves_restricted = 0
    total_moves_reassigned = 0
    for production in productions:
        dossier = production.dossier_id
        chariot = dossier._engine_get_chariot()
        if not chariot:
            continue
        # 1. Pose idempotente
        raw_to_restrict = production.move_raw_ids.filtered(
            lambda m: m.state not in ("cancel", "done")
            and m.engine_restrict_package_id != chariot
        )
        if raw_to_restrict:
            raw_to_restrict.write({
                "engine_restrict_package_id": chariot.id,
            })
            total_moves_restricted += len(raw_to_restrict)
        # 2. Re-réservation
        raw_to_reassign = production.move_raw_ids.filtered(
            lambda m: m.state not in ("cancel", "done")
        )
        if raw_to_reassign:
            try:
                raw_to_reassign._do_unreserve()
                raw_to_reassign._action_assign()
                total_moves_reassigned += len(raw_to_reassign)
                _logger.info(
                    "[v35.0.8 migration] MO %s : %s move_raw "
                    "unreserve + reassign (chariot %s).",
                    production.name, len(raw_to_reassign), chariot.name,
                )
            except Exception:  # noqa: BLE001
                _logger.exception(
                    "[v35.0.8 migration] MO %s : reassign échoué",
                    production.name,
                )

    _logger.info(
        "[v35.0.8 migration] Total : %s move_raw restreints, %s reassignés.",
        total_moves_restricted, total_moves_reassigned,
    )


def _get_env(cr):
    from odoo.api import Environment
    from odoo import SUPERUSER_ID

    return Environment(cr, SUPERUSER_ID, {})
