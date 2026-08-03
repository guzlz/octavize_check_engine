"""v19.0.38.279.0 — Charte couleurs : 5e flux Fabrication magasin (violet).

Le seed `engine_report_color_data.xml` ajoute le record `report_color_magasin_batch`
(MAGASIN_BATCH = #8E44AD). Comme les 4 couleurs d'origine, il est créé avec
company_id = self.env.company = company 1 (Flat Experts, admin par défaut) au
chargement du data XML, alors que la company atelier réelle est CHKEN (company 3,
engine_workshop_enabled=True). `_hex_for_type` / `_color_map` cherchent
company_id in (engine_company, False) → sans re-ciblage, la couleur fab magasin
serait introuvable pour CHKEN (fab magasin sans bordure colorée).

Rejoue le re-ciblage de la migration 19.0.36.40.0 (idempotent) : toute
engine.report.color hors company atelier → company atelier. Gère la contrainte
unique(type_OF, company_id) : si la cible a déjà cette couleur, archive le doublon.

Détection company via engine_workshop_enabled (jamais par nom). Réversible.
"""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    engine_companies = env["res.company"].search(
        [("engine_workshop_enabled", "=", True)]
    )
    if not engine_companies:
        return
    target = engine_companies[0]
    Color = env["engine.report.color"].with_context(active_test=False)
    misplaced = Color.search([("company_id", "not in", engine_companies.ids)])
    moved = archived = 0
    for rec in misplaced:
        exists = Color.search([
            ("type_OF", "=", rec.type_OF),
            ("company_id", "=", target.id),
            ("id", "!=", rec.id),
        ], limit=1)
        if exists:
            rec.active = False
            archived += 1
        else:
            rec.company_id = target.id
            moved += 1
    _logger.info(
        "[v279 charte] re-ciblage couleurs : %s déplacée(s), %s archivée(s), "
        "cible=%s (CHKEN). Fab magasin violet incluse.",
        moved, archived, target.id,
    )
    return True
