# -*- coding: utf-8 -*-
"""v19.0.38.25.0 — Backfill : seed des étapes de scan atelier (réception magasin)
sur les bases DÉJÀ installées (staging). En install fraîche prod, le
post_init_hook (_create_engine_stock_config → _ensure_engine_scan_steps_for_company)
s'en charge automatiquement. Cf feedback_module_self_provision_install.

Câble le maillon « le magasinier scanne le QR du chariot à son arrivée au
magasin (après sablage) → valide le transfert pending sablage→magasin + prise en
charge ». Avant : engine.scan.step = 0 enregistrement → un scan ne déclenchait
rien.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    companies = env["res.company"].search([("engine_workshop_enabled", "=", True)])
    for company in companies:
        try:
            step = company._ensure_engine_scan_steps_for_company()
            _logger.info(
                "[v38.25.0] scan.step réception magasin seedé pour %s : %s",
                company.name, step.name if step else "(no-op)",
            )
        except Exception:  # noqa: BLE001
            _logger.exception(
                "[v38.25.0] échec seed scan.step réception magasin (société %s)",
                company.name,
            )
