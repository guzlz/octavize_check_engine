# -*- coding: utf-8 -*-
"""v19.0.38.166.0 (2026-06-08, Lot B) — Backfill orderpoints fabrication magasin
sur les pièces de FABRICATION SIMPLE (engine.bom.is_simple_fabrication=True).

PROBLÈME : une pièce de fabrication simple (chemise / guide / vis usiné depuis
matière) sans point de commande n'a jamais de stock (jamais achetée, jamais
fabriquée d'avance). Quand le rectifieur la pose (wizard pièces optionnelles), le
picking magasin tire une quantité 0 (rien en stock, aucun réappro armé) → échec
muet. On arme donc un orderpoint sur la route Reconditionnement (fabrication
magasin) pour que le réappro tire un engine.refurbish.order (fab depuis matière),
PAS un achat.

Self-provisionné à l'install fraîche via
res.company._create_engine_stock_config -> _ensure_engine_simple_fab_orderpoints
(cf feedback_module_self_provision_install) ; cette migration ne fait que
BACKFILLER les bases EXISTANTES (staging) où le code arrive après coup.

Idempotent (orderpoint déjà présent → no-op, contrainte native unique
product/location/company) + défensif (try/except log par société). Aucune BOM
seedée : le catalogue is_simple_fabrication = data client. Sans effet sur le flux
nominal (poser un orderpoint n'arme qu'un besoin de réappro).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Company = env["res.company"]
    if "engine_workshop_enabled" not in Company._fields:
        _logger.info(
            "[38.166] engine_workshop_enabled absent — backfill orderpoints "
            "fabrication simple ignoré."
        )
        return
    companies = Company.search([("engine_workshop_enabled", "=", True)])
    if not companies:
        _logger.info("[38.166] Aucune société moteur — rien à backfiller.")
        return
    for company in companies:
        try:
            result = company._ensure_engine_simple_fab_orderpoints()
            _logger.info(
                "[38.166] Société %s : orderpoint(s) fabrication simple "
                "garanti(s) sur %s pièce(s).",
                company.name, len(result),
            )
        except Exception:  # noqa: BLE001
            _logger.exception(
                "[38.166] Backfill orderpoints fabrication simple ÉCHOUÉ pour "
                "la société %s — ignoré (non bloquant).",
                company.name,
            )
