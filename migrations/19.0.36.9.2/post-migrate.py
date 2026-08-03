# -*- coding: utf-8 -*-
"""v19.0.36.9.2 (2026-05-29) — Sprint 8 : auto_print bon de livraison (DLV-MOT).

Active le natif `auto_print_delivery_slip` sur le picking_type de livraison
moteur (DLV-MOT) des companies CHECK ENGINE : le bon de livraison s'imprime
automatiquement à la validation de l'expédition (revue Sprint 8 §3).

Conservateur : on n'active PAS auto_print_lot_labels ici — l'impression auto
des labels SN dépend de la reclassification tracking serial→none (Sprint 9) ;
l'activer maintenant spammerait des labels pour les pièces tracking=none. Sera
fait en Sprint 9 (produce serial/lot uniquement).

Idempotent (write-if-different). Détection company via engine_workshop_enabled.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID

    env = api.Environment(cr, SUPERUSER_ID, {})
    companies = env["res.company"].search([("engine_workshop_enabled", "=", True)])
    if not companies:
        return

    PT = env["stock.picking.type"].with_context(active_test=False)
    done = 0
    for company in companies:
        dlv = PT.search([
            ("company_id", "=", company.id),
            ("sequence_code", "=", "DLV-MOT"),
        ], limit=1)
        if not dlv:
            _logger.info("[S8] company %s : DLV-MOT introuvable — skip.", company.name)
            continue
        if not dlv.auto_print_delivery_slip:
            dlv.auto_print_delivery_slip = True
            done += 1
            _logger.info(
                "[S8] company %s : auto_print_delivery_slip activé sur DLV-MOT(%s).",
                company.name, dlv.id,
            )
    _logger.info("[S8] terminé — %s picking_type(s) configuré(s).", done)
