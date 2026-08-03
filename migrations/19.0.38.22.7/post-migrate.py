"""v19.0.38.22.7 — seed du type d'opération natif « Reconditionnement ».

Crée (idempotent) le stock.picking.type code 'refurbish' pour chaque compagnie
moteur (engine_workshop_enabled=True), afin qu'il apparaisse immédiatement dans
Inventaire ▸ Types d'opérations — c'est l'ancre de l'OF engine.refurbish.order,
remplaçant le PT `mrp_operation` « Cycle moteur » disparu au drop mrp.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Company = env["res.company"]
    if "engine_workshop_enabled" not in Company._fields:
        return
    for company in Company.search([("engine_workshop_enabled", "=", True)]):
        pt = company._get_engine_refurbish_picking_type()
        if pt:
            _logger.info(
                "[38.22.7] PT « Reconditionnement » #%s (sequence_code=%s) "
                "seedé pour %s.", pt.id, pt.sequence_code, company.name,
            )
