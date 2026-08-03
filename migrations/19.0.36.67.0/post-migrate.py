# -*- coding: utf-8 -*-
"""v19.0.36.67.0 (2026-05-31) — Incrément 2a : porter le comportement d'activité
sur engine.process.template.step (additif, sans effet runtime).

Décision Augustin 2026-05-31 + §8.1bis : le comportement d'une opération moteur
(déclenche unbuild, type CQ, déplacements chariot, gates, scrap) doit vivre sur
le STEP du process template (le workcenter redevient une ressource pure), parce
que le même workcenter fait des choses différentes selon le process.

Cette migration COPIE les valeurs déjà portées par les 3 op routing moteur-level
(engine_op_role demontage/sablage/fab_moteur sur la BOM ROOT) vers les steps
correspondants de TOUS les plans de process. Purement additif : les champs sont
peuplés mais pas encore lus par les helpers WO (ce sera l'incrément 2b). Le flux
runtime est inchangé tant que 2b n'est pas déployé.

Idempotent : réécrit les mêmes valeurs si relancé.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

# step_role (engine.process.template.step) → engine_op_role (mrp.routing.workcenter)
_ROLE_TO_OP_ROLE = {
    "demontage": "demontage",
    "sablage": "sablage",
    "fab_moteur": "fab_moteur",
}

_M2O_FIELDS = (
    "engine_control_type_id",
    "engine_chariot_dest_at_start",
    "engine_chariot_dest_at_finish",
)
_BOOL_FIELDS = (
    "engine_trigger_unbuild",
    "engine_require_qc_to_finish",
    "engine_require_manual_validation_at_finish",
    "engine_scrap_replace_lots_at_finish",
    "engine_check_replace_lots_at_start",
)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Step = env["engine.process.template.step"]
    Op = env["mrp.routing.workcenter"]

    # Garde v73 : engine_op_role / engine_trigger_unbuild / scrap retirés du
    # modèle → cette migration de copie est historique, no-op si champs absents.
    if "engine_op_role" not in Op._fields:
        _logger.info("[67.0] champs source retirés (v73) — migration historique, no-op.")
        return

    # Résout l'op routing porteuse du comportement pour chaque rôle moteur-level.
    op_by_role = {}
    for step_role, op_role in _ROLE_TO_OP_ROLE.items():
        op = Op.search([("engine_op_role", "=", op_role)], limit=1)
        if op:
            op_by_role[step_role] = op

    if not op_by_role:
        _logger.warning(
            "[67.0] Aucune op routing avec engine_op_role — rien à copier "
            "vers les steps."
        )
        return

    steps = Step.search([("step_role", "in", list(_ROLE_TO_OP_ROLE))])
    migrated = 0
    for step in steps:
        op = op_by_role.get(step.step_role)
        if not op:
            continue
        vals = {}
        for f in _M2O_FIELDS:
            vals[f] = op[f].id or False
        for f in _BOOL_FIELDS:
            vals[f] = bool(op[f])
        vals["workcenter_id"] = op.workcenter_id.id or False
        vals["duration_expected"] = op.time_cycle_manual or 60.0
        step.write(vals)
        migrated += 1
        _logger.info(
            "[67.0] step %s (rôle %s) ← op %s : workcenter=%s, unbuild=%s, "
            "CQ=%s, chariot %s→%s.",
            step.name, step.step_role, op.name,
            op.workcenter_id.display_name, vals["engine_trigger_unbuild"],
            op.engine_control_type_id.display_name or "—",
            op.engine_chariot_dest_at_start.display_name or "—",
            op.engine_chariot_dest_at_finish.display_name or "—",
        )

    _logger.info("[67.0] %s step(s) peuplé(s) depuis les op routing.", migrated)
