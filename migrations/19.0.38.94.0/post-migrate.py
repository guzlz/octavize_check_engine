"""v19.0.38.94.0 — Soin des OF portant une nomenclature périmée (variante devinée).

Contexte : l'OF de reconditionnement est créé à la PLANIF réception, avant que la
variante moteur exacte soit connue → le code devinait la 1ʳᵉ variante du type
(ex. EVO 2) et lui attachait sa BOM. À la réception physique, la variante réelle
(ex. EVO 1, parfois SANS recette propre) était posée, mais `bom_id` restait sur la
BOM EVO 2 devinée (`_engine_resolve_bom_and_operations` faisait `if not bom: return`).
Résultat : OF avec ops EVO 2 sur un moteur EVO 1, réception passée à tort.

Le fix code (re-résolution + purge, v94.0) ne s'applique qu'aux nouvelles
réceptions. Ce script soigne les OF actifs déjà en base : on re-résout chacun
contre sa variante réelle. `_engine_resolve_bom_and_operations` est idempotent
(no-op si la BOM est déjà la bonne ; ne touche que les opérations non démarrées).
Les OF dont la variante n'a pas de recette voient leur `bom_id` purgé → démontage
bloqué (gate `_engine_start_blocking_reason`) jusqu'à création de la BOM.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    orders = env["engine.refurbish.order"].search([
        ("state", "not in", ("done", "cancel")),
    ])
    healed = 0
    for order in orders:
        before = order.bom_id
        try:
            order._engine_resolve_bom_and_operations()
        except Exception:  # noqa: BLE001 — un OF bancal ne doit pas bloquer l'upgrade
            _logger.exception(
                "[38.94] re-résolution BOM échouée pour OF %s.", order.name,
            )
            continue
        if order.bom_id != before:
            healed += 1
            _logger.info(
                "[38.94] OF %s : BOM re-résolue %s → %s (variante %s).",
                order.name,
                before.display_name or "—",
                order.bom_id.display_name or "—",
                order.refurbished_product_id.display_name,
            )
    _logger.info(
        "[38.94] %s/%s OF actifs soignés (BOM périmée re-résolue).",
        healed, len(orders),
    )
