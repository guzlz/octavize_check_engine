# -*- coding: utf-8 -*-
"""v19.0.36.11.0 (2026-05-29) — Sprint 9 : PRÉPARATION migration tracking (NON destructif).

⚠ La partie destructive de S9 (reclassement product.template.tracking
serial→none + DROP stock.quant.engine_unified_status) N'EST PAS exécutée ici
volontairement :
  - Changer `tracking` sur un produit qui a déjà des stock.move/quant fait
    raiser Odoo (« vous ne pouvez pas changer le suivi… ») → casse l'upgrade,
    donc tout le module, sur une DB qui contient des dossiers en cours.
  - Dropper `engine_unified_status` (~58 références dans 8 fichiers + 1 vue +
    le dashboard 6489 lignes) doit se faire AVEC le refactor du dashboard
    (Sprint 6) et la migration data des quants, en boucle E2E navigateur.

Ce post-migrate fait UNIQUEMENT la part sûre et réversible : un AUDIT logué de
ce qui sera reclassé (lecture seule), à partir de la policy déjà seedée
(engine.product.tracking.policy, 93 records). Il produit dans le log la liste
des produits dont le tracking diffère de la cible ET qui ont du stock — ces
cas exigeront un wipe/inventaire préalable (R8 staging openbar) avant le
reclassement effectif.

Quand la DB sera en état de test propre (dossiers annulés), l'application
effective se fera dans une version ultérieure dédiée (S9 exécution), validée
E2E. Cf [[project_refactor_progress_2026_05_29]] §RESTE.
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
    policies = Policy.search([])
    to_change = 0
    blocked_with_stock = 0
    safe_to_flip = []
    for pol in policies:
        tmpl = pol.product_template_id
        if not tmpl:
            continue
        if tmpl.tracking == pol.tracking_target:
            continue
        to_change += 1
        variant_ids = tmpl.product_variant_ids.ids
        has_stock = bool(variant_ids) and Quant.search_count([
            ("product_id", "in", variant_ids),
            ("quantity", "!=", 0),
        ])
        if has_stock:
            blocked_with_stock += 1
        else:
            safe_to_flip.append(tmpl.display_name)

    _logger.info(
        "[S9-prep] AUDIT tracking : %s produit(s) à reclasser (policy != état), "
        "dont %s AVEC stock (reclassement bloqué tant que stock présent), "
        "%s sans stock (flippables proprement). Reclassement effectif + drop "
        "engine_unified_status = version S9 dédiée, après wipe DB test + E2E.",
        to_change, blocked_with_stock, len(safe_to_flip),
    )
    if safe_to_flip:
        _logger.info(
            "[S9-prep] flippables sans stock (échantillon 20) : %s",
            ", ".join(safe_to_flip[:20]),
        )
