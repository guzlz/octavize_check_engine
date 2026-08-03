"""v19.0.38.95.0 — Backfill composants attendus (OF confirmés sans composants).

Le fix code (write / _engine_ensure_operations) matérialise les composants pour
les nouveaux OF et dès que la BOM se pose. Cette passe rattrape les OF déjà
confirmés/en cours qui n'ont pas encore de composants (créés entre deux
déploiements). Idempotent (skip si déjà matérialisés).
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
            n += 1
        except Exception:  # noqa: BLE001 — un OF bancal ne bloque pas l'upgrade
            _logger.exception(
                "[38.95] backfill composants échoué pour OF %s.", order.name,
            )
    _logger.info("[38.95] composants matérialisés pour %s OF.", n)
