"""v19.0.38.98.0 — Rebuild des composants pour inclure les pièces TOUJOURS
REMPLACÉES (joints, visserie, consommables) dans l'onglet « Composants ».

Avant : seules les pièces à verdict (checklist CQ) étaient matérialisées. Les
pièces always_replace (jamais soumises à verdict) étaient écartées → l'onglet ne
montrait pas la liste COMPLÈTE des pièces attendues au montage. On reconstruit
les composants des OF actifs (force=True) pour y ajouter ces pièces avec un
statut figé « À remplacer ». Idempotent.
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
        try:
            order._engine_ensure_components(force=True)
        except Exception:  # noqa: BLE001 — un OF bancal ne doit pas bloquer l'upgrade
            _logger.exception(
                "[38.98] rebuild composants échoué pour OF %s.", order.name,
            )
            continue
        n += 1
    _logger.info("[38.98] composants reconstruits pour %s OF.", n)
