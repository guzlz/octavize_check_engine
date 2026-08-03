# -*- coding: utf-8 -*-
"""v19.0.37.10.0 (2026-06-02) — Inc 9 refonte page blanche : SEED du routing natif.

Bascule la génération des WO depuis les steps du process template vers le ROUTING
NATIF de la BOM moteur racine. Cette migration crée les `mrp.routing.workcenter`
(opérations) sur chaque BOM moteur ROOT en MIROIR EXACT des steps du process
template MATCHING (mêmes workcenters / control types / flags / DAG), en ajoutant
les champs op-natifs (engine_operation_type fab/rectif, subassembly, bank,
presence_rule). Le code (engine.dossier._ensure_diagnostic_production) bascule
alors automatiquement : si la BOM porte un routing → génération NATIVE (operation_id
+ DAG via blocked_by_operation_ids + conso via bom.line.operation_id) ; sinon
fallback legacy steps.

Idempotent : skip une BOM qui porte déjà un routing (operation_ids).

Validé headless (MCP) sur staging BOM 72 (M97.01) : 7 WO générés nativement avec
operation_id correct, DAG Démontage←Sablage←{Rectif×4}←Fab mappé au confirm,
move_raw assignés au WO Fab. Reste navigateur : RÉSULTAT physique conso Fab.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

# step_role → (engine_operation_type, engine_rectif_subassembly,
#              engine_rectif_bank, engine_presence_rule).
_ROLE_TO_OP = {
    "demontage": (False, False, False, False),
    "sablage": (False, False, False, False),
    "rectif_culasse_b1": ("rectif", "culasse", "gauche", False),
    "rectif_culasse_b2": ("rectif", "culasse", "droite", False),
    "rectif_bloc": ("rectif", "bloc", False, False),
    "rectif_vilo": ("rectif", "vilo", False, False),
    "rectif_autre": ("rectif", False, False, False),
    "fab_moteur": ("fab", False, False, "required_parts_present"),
}


def _get_env(cr):
    return api.Environment(cr, SUPERUSER_ID, {})


def _seed_routing_from_template(env, bom, tmpl):
    """Crée les ops du routing de `bom` en miroir des steps de `tmpl`, pose le DAG
    et l'assignation conso (bom.line.operation_id → op Fab). Retourne le nb d'ops."""
    Routing = env["mrp.routing.workcenter"]
    steps = tmpl.step_ids.filtered(
        lambda s: s.step_role in _ROLE_TO_OP and s.workcenter_id
    ).sorted("sequence")
    if not steps:
        return 0
    op_by_role = {}
    for step in steps:
        op_type, sub, bank, presence = _ROLE_TO_OP.get(step.step_role)
        vals = {
            "name": step.name or step.step_role,
            "bom_id": bom.id,
            "workcenter_id": step.workcenter_id.id,
            "sequence": step.sequence,
            "time_cycle_manual": step.duration_expected or 60.0,
            "engine_operation_type": op_type or False,
            "engine_rectif_subassembly": sub or False,
            "engine_rectif_bank": bank or False,
            "engine_presence_rule": presence or False,
            "engine_trigger_unbuild": step.engine_trigger_unbuild,
            "engine_control_type_id": step.engine_control_type_id.id or False,
            "engine_require_qc_to_finish": step.engine_require_qc_to_finish,
            "engine_scrap_replace_lots_at_finish": step.engine_scrap_replace_lots_at_finish,
            "engine_is_optional": step.is_optional,
            "engine_optional_activation": step.optional_activation or "verdict_rectif",
            "engine_optional_signal_code": step.optional_signal_code or False,
        }
        op = Routing.create(vals)
        op_by_role.setdefault(step.step_role, op)

    # DAG : Démontage ← Sablage ← {Rectif×N} ← Fab (miroir
    # _engine_create_carrier_workorders).
    demontage = op_by_role.get("demontage")
    sablage = op_by_role.get("sablage")
    rectifs = [op for role, op in op_by_role.items() if role.startswith("rectif")]
    fab = op_by_role.get("fab_moteur")
    if sablage and demontage:
        sablage.blocked_by_operation_ids = [(6, 0, [demontage.id])]
    if sablage:
        for r in rectifs:
            r.blocked_by_operation_ids = [(6, 0, [sablage.id])]
    if fab:
        blockers = [r.id for r in rectifs]
        if sablage:
            blockers.append(sablage.id)
        if blockers:
            fab.blocked_by_operation_ids = [(6, 0, blockers)]

    # Conso : toutes les lignes racine consommées par l'op Fab (l'orchestrateur
    # ré-assigne les move kit aux WO Rectif au Go).
    if fab and bom.bom_line_ids:
        bom.bom_line_ids.write({"operation_id": fab.id})
    bom.allow_operation_dependencies = True
    return len(op_by_role)


def migrate(cr, version):
    if not version:
        return
    env = _get_env(cr)
    companies = env["res.company"].search([("engine_workshop_enabled", "=", True)])
    Bom = env["mrp.bom"]
    for company in companies:
        tmpl = env["engine.process.template"].search([
            ("type_OF", "=", "MATCHING"),
            ("company_id", "=", company.id),
            ("active", "=", True),
        ], order="sequence, id", limit=1)
        if not tmpl:
            _logger.info(
                "[v37.10.0] Company %s : pas de template MATCHING → skip seed routing.",
                company.name,
            )
            continue
        boms = Bom.search([
            ("company_id", "=", company.id),
            ("type", "=", "normal"),
            ("active", "=", True),
            ("code", "ilike", "ROOT"),
        ])
        for bom in boms:
            if bom.operation_ids:
                _logger.info(
                    "[v37.10.0] BOM %s porte déjà un routing → skip (idempotent).",
                    bom.display_name,
                )
                continue
            n = _seed_routing_from_template(env, bom, tmpl)
            _logger.info(
                "[v37.10.0] BOM %s : %s op(s) de routing seedées (génération WO "
                "native activée).", bom.display_name, n,
            )
    _logger.info("[v37.10.0 migration] Terminé (seed routing natif).")
