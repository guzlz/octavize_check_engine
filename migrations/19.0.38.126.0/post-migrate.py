"""v19.0.38.126.0 — Reconstruit l'onglet Composants en ARBRE de nomenclature.

Avant : liste plate (feuilles checklist + toujours-remplacées). Désormais :
arbre worktree BOM (sous-ensembles assemblés + leurs feuilles, indentés) avec la
qté réelle sur le chariot en regard. On force le rebuild des composants des OF
actifs pour passer à la nouvelle structure. Idempotent.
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
            n += 1
        except Exception:  # noqa: BLE001
            _logger.exception(
                "[38.126] rebuild arbre composants échoué pour OF %s.", order.name,
            )
    _logger.info("[38.126] composants reconstruits en arbre pour %s OF.", n)
