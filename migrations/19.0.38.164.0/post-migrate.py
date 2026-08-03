# -*- coding: utf-8 -*-
"""v19.0.38.164.0 (2026-06-08, Lot 3B-2) — Backfill route refurbish sur les
sous-ensembles sérialisés rectifiables.

Fondation des futurs sous-OF de rectification (Culasse-asm B1 386 / B2 387 /
Short-bloc 983) : ces sous-ensembles n'ont aucune route refurbish sur le staging
(`route_ids=[]`). On la pose pour que, plus tard, un besoin (MTO au Go client /
MTS via orderpoint) puisse tirer un engine.refurbish.order dessus. CE LOT ne crée
AUCUN sous-OF — il pose seulement la route (pré-requis dormant).

Self-provisionné à l'install fraîche via
res.company._create_engine_stock_config -> _ensure_refurbish_route_on_subassemblies
(cf feedback_module_self_provision_install) ; cette migration ne fait que
BACKFILLER les bases EXISTANTES (staging) où le code arrive après coup.

Idempotent (route déjà présente → no-op) + défensif (try/except log par société).
Sans effet sur le flux inline : poser une route ne déclenche rien tant qu'aucun
besoin ne la sollicite — et 386/387/983 n'ont aucun orderpoint (vérifié staging).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Company = env["res.company"]
    if "engine_workshop_enabled" not in Company._fields:
        _logger.info(
            "[38.164] engine_workshop_enabled absent — backfill route "
            "sous-ensembles ignoré."
        )
        return
    companies = Company.search([("engine_workshop_enabled", "=", True)])
    if not companies:
        _logger.info("[38.164] Aucune société moteur — rien à backfiller.")
        return
    for company in companies:
        try:
            touched = company._ensure_refurbish_route_on_subassemblies()
            _logger.info(
                "[38.164] Société %s : route refurbish posée sur %s "
                "sous-ensemble(s).",
                company.name, len(touched),
            )
        except Exception:  # noqa: BLE001
            _logger.exception(
                "[38.164] Backfill route sous-ensembles ÉCHOUÉ pour la société "
                "%s — ignoré (non bloquant).",
                company.name,
            )
