"""v19.0.38.111.0 — Recalcule pre_of_id sur les commandes existantes.

pre_of_id est passé de M2o simple (posé par l'ère mrp, mort → toujours vide) à
computed+stored depuis l'OF du dossier (réactive les boutons Go/No-Go de la
commande). Odoo ne recalcule PAS les lignes existantes au changement de nature
d'un champ stocké → on force le recompute ici. Idempotent.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    orders = env["sale.order"].search([("dossier_id", "!=", False)])
    if not orders:
        _logger.info("[38.111] aucune commande avec dossier — rien à recalculer.")
        return
    orders._compute_pre_of_id()
    orders.flush_recordset(["pre_of_id"])
    linked = orders.filtered(lambda o: o.pre_of_id)
    _logger.info(
        "[38.111] pre_of_id recalculé : %s/%s commande(s) liées à un OF.",
        len(linked), len(orders),
    )
