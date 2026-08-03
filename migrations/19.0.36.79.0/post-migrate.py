# -*- coding: utf-8 -*-
"""v19.0.36.79.0 (2026-05-31) — Nettoyage code/data mort.

Supprime les opérations routing rattachées à des BOM ARCHIVÉES (ex
BOM-M97.01-FLAT-ARCHIVED id 49 : ops 41 Diagnostique / 47 Réparation-sablage /
48 WO 3 Fabrication). Ces ops ne sont jamais instanciées (la BOM vivante est la
ROOT EVO2 id 72) → données mortes. Garde : on ne supprime que les ops sans
aucun workorder rattaché.

Idempotent.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Bom = env["mrp.bom"]
    Op = env["mrp.routing.workcenter"]

    archived = Bom.with_context(active_test=False).search([
        "|", ("active", "=", False), ("code", "ilike", "ARCHIVED"),
    ])
    if not archived:
        _logger.info("[79.0] aucune BOM archivée — rien à nettoyer.")
        return

    dead = Op.search([("bom_id", "in", archived.ids)]).filtered(
        lambda o: not o.workorder_ids
    )
    if dead:
        names = ", ".join("%s(%s)" % (o.name, o.id) for o in dead)
        dead.unlink()
        _logger.info("[79.0] %s op(s) routing morte(s) supprimée(s) : %s",
                     len(dead), names)
    else:
        _logger.info("[79.0] aucune op routing morte à supprimer.")
