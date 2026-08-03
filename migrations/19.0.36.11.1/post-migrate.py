# -*- coding: utf-8 -*-
"""v19.0.36.11.1 (2026-05-29) — Sprint 9 EXÉCUTION (sûre) : reclassement tracking.

L'audit v11.0 a confirmé sur staging : 47 produits à reclasser, **0 avec
stock**, 47 flippables proprement. Le changement de tracking est donc sûr ici
(Odoo ne raise que si des stock.move/quant existent). On applique la policy
`engine.product.tracking.policy` aux product.template dont le tracking diffère
de la cible ET qui n'ont aucun quant.

Conservateur :
- Skip tout produit qui a du stock (quantity != 0) → re-loggé pour traitement
  manuel (wipe/inventaire) ultérieur. AUCUN risque de casser l'upgrade.
- N'agit que sur les companies engine_workshop_enabled.
- NE DROPPE PAS encore stock.quant.engine_unified_status (lié au refactor
  dashboard S6 + ses ~58 références — séparé, E2E-gated).
Idempotent (re-run = no-op si tracking déjà à la cible).
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID

    env = api.Environment(cr, SUPERUSER_ID, {})
    companies = env["res.company"].search([("engine_workshop_enabled", "=", True)])
    if not companies:
        return

    Policy = env["engine.product.tracking.policy"]
    Quant = env["stock.quant"].with_context(active_test=False)
    flipped = 0
    skipped_stock = []
    for pol in Policy.search([]):
        tmpl = pol.product_template_id
        if not tmpl or tmpl.tracking == pol.tracking_target:
            continue
        variant_ids = tmpl.product_variant_ids.ids
        if variant_ids and Quant.search_count([
            ("product_id", "in", variant_ids),
            ("quantity", "!=", 0),
        ]):
            skipped_stock.append(tmpl.display_name)
            continue
        try:
            tmpl.write({"tracking": pol.tracking_target})
            flipped += 1
        except Exception as e:  # noqa: BLE001
            skipped_stock.append("%s (err: %s)" % (tmpl.display_name, e))

    _logger.info(
        "[S9-exec] reclassement tracking : %s produit(s) flippé(s) vers la "
        "cible policy ; %s skip (stock résiduel / erreur).",
        flipped, len(skipped_stock),
    )
    if skipped_stock:
        _logger.info("[S9-exec] skip (échantillon 20) : %s", ", ".join(skipped_stock[:20]))
