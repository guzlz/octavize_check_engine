# -*- coding: utf-8 -*-
"""v19.0.36.69.0 (2026-05-31) — Nettoyage BOM ROOT : retrait des opérations
moteur-level Démontage + Sablage (§8.1bis : ROOT = op Fab seule).

Le comportement de ces opérations (déclenche unbuild, type CQ, déplacements
chariot, scrap, gates) a été porté sur engine.process.template.step par la
migration 67.0, et tous les flux moteur (MATCHING / ES / GARANTIE) créent
désormais leurs WO Démontage/Sablage en WO=temps depuis les steps (bom=False),
plus depuis le routing ROOT (cf engine_dossier._ensure_diagnostic_production +
engine_production_launch_wizard). USINAGE a son propre flux pièces.

Donc op50 (engine_op_role=demontage) et op51 (engine_op_role=sablage) ne sont
plus utilisées : on les retire de la BOM ROOT. op52 (Fabrication, fab_moteur)
RESTE — l'OF Fab est le seul vrai OF de production (consomme les kits/feuilles,
produit le moteur).

Idempotent : si déjà retirées, ne fait rien.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Op = env["mrp.routing.workcenter"]
    # Garde v73 : engine_op_role retiré du modèle → migration historique, no-op.
    if "engine_op_role" not in Op._fields:
        _logger.info("[69.0] engine_op_role retiré (v73) — migration historique, no-op.")
        return
    ops = Op.search([("engine_op_role", "in", ("demontage", "sablage"))])
    if not ops:
        _logger.info("[69.0] Aucune op routing demontage/sablage — déjà nettoyé.")
        return
    # Défensif : détacher tout WO encore rattaché à ces ops avant suppression
    # (base normalement wipée avant deploy, mais on sécurise l'upgrade).
    wos = env["mrp.workorder"].search([("operation_id", "in", ops.ids)])
    if wos:
        wos.write({"operation_id": False})
        _logger.info("[69.0] %s WO détaché(s) des ops à retirer.", len(wos))
    names = ", ".join("%s(%s)" % (o.name, o.engine_op_role) for o in ops)
    ops.unlink()
    _logger.info(
        "[69.0] %s op(s) routing moteur-level retirée(s) de la BOM ROOT : %s. "
        "ROOT ne porte plus que l'op Fabrication.",
        len(ops), names,
    )
