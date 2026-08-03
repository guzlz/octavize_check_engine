"""v19.0.38.23.3 — Backfill : route + règle « fabrication magasin » (refurbish).

L'install FRAÎCHE crée la route via le post_init_hook (_create_engine_stock_config
→ _ensure_engine_refurbish_route). Ici on rejoue le même orchestrateur self-
provision sur les bases DÉJÀ installées (staging), de façon idempotente, pour
qu'elles aient aussi la route + la règle `action='refurbish'`.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Company = env["res.company"]
    if "engine_workshop_enabled" not in Company._fields:
        return
    companies = Company.search([])
    if not companies:
        return
    # Rejoue l'orchestrateur complet (locations + PT + route) — idempotent.
    companies._create_engine_stock_config()
    for company in companies.filtered("engine_workshop_enabled"):
        route = env["stock.route"].search([
            ("company_id", "=", company.id),
            ("name", "=", "Reconditionnement (fabrication magasin)"),
        ], limit=1)
        nrules = env["stock.rule"].search_count([
            ("route_id", "=", route.id), ("action", "=", "refurbish"),
        ]) if route else 0
        _logger.info(
            "[38.23.3] Société %s : route refurbish #%s (%s règle refurbish).",
            company.name, route.id if route else None, nrules)
