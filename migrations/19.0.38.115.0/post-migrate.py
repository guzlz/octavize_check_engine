"""v19.0.38.115.0 — Recalcule preparation_state des chariots en cours.

La colonne magasin (preparation_state) dérive désormais de la LOCALISATION
physique du chariot (transfert réel) au lieu du flag engine_magasin_arrived.
preparation_state est stocké → Odoo ne le recalcule pas tout seul au changement
de logique pour les enregistrements existants. On force le recompute pour que les
chariots déjà transférés (ex. déjà au magasin) basculent dans la bonne colonne.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    chariots = env["stock.package"].search([
        ("chariot_type", "!=", False),
        ("state", "=", "in_use"),
    ])
    if not chariots:
        return
    chariots._compute_preparation_state()
    chariots.flush_recordset(["preparation_state"])
    _logger.info(
        "[38.115] preparation_state recalculé pour %s chariot(s).",
        len(chariots),
    )
