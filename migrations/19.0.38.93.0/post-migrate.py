"""v19.0.38.93.0 — Backfill des composants attendus (onglet « Composants »).

Le modèle engine.refurbish.component matérialise les composants attendus de la
BOM dès la confirmation. Pour que les OF DÉJÀ confirmés/en cours (créés avant ce
déploiement) affichent l'onglet rempli sans devoir les re-confirmer, on les
matérialise ici. Idempotent (ne recrée pas si déjà présents).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    orders = env["engine.refurbish.order"].search([
        ("state", "in", ("confirmed", "in_progress")),
        ("bom_id", "!=", False),
    ])
    n = 0
    for order in orders:
        if order.component_ids:
            continue
        try:
            order._engine_ensure_components()
        except Exception:  # noqa: BLE001 — un OF bancal ne doit pas bloquer l'upgrade
            _logger.exception(
                "[38.93] backfill composants échoué pour OF %s.", order.name,
            )
            continue
        n += 1
    _logger.info("[38.93] composants matérialisés pour %s OF.", n)
