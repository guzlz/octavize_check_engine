# -*- coding: utf-8 -*-
"""v19.0.36.5.0 (2026-05-29) — Sprint 4 ES-H1 : seed politique dispatch ES.

Le modèle engine.es.dispatch.policy existe (Sprint 0) ; son champ
location_dest_id a été corrigé (product.category → stock.location) en
v19.0.36.5.0. Ce post-migrate seede les règles de base verdict × catégorie
pièce → emplacement pool magasin :
  keep|repair + Culasse → B (CULASSE A RECTIFIER)
  keep|repair + Bloc    → D (BLOC A RECTIFIER)
  keep|repair + Vilo    → F (VILEBREQUIN - CARTER PALIER)

Catégories pièce via xml_id (category_engine_head/block/crankshaft).
Locations via fragment de nom dans le pool Magasin moteur de la company.
Idempotent (skip si règle déjà présente). Détection company
engine_workshop_enabled. Admin affine ensuite via Réglages > Politique dispatch ES.
"""
import logging

_logger = logging.getLogger(__name__)

# (xml_id catégorie pièce, fragment nom location) — ordre = priorité d'affichage.
_RULES = [
    ("octavize_check_engine.category_engine_head", "B - CULASSE"),
    ("octavize_check_engine.category_engine_block", "D - BLOC"),
    ("octavize_check_engine.category_engine_crankshaft", "F - VILEBREQUIN"),
]
_VERDICTS = ("keep", "repair")


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID

    env = api.Environment(cr, SUPERUSER_ID, {})
    companies = env["res.company"].search([("engine_workshop_enabled", "=", True)])
    if not companies:
        return

    Policy = env["engine.es.dispatch.policy"]
    Location = env["stock.location"].with_context(active_test=False)
    done = 0
    for company in companies:
        seq = 10
        for xid, loc_fragment in _RULES:
            categ = env.ref(xid, raise_if_not_found=False)
            if not categ:
                _logger.warning("[ES-H1] catégorie %s introuvable — skip.", xid)
                continue
            loc = Location.search([
                ("complete_name", "like", loc_fragment),
                ("company_id", "in", [company.id, False]),
            ], limit=1)
            if not loc:
                _logger.warning(
                    "[ES-H1] location '%s' introuvable (company %s) — skip.",
                    loc_fragment, company.name,
                )
                continue
            for verdict in _VERDICTS:
                exists = Policy.search([
                    ("verdict", "=", verdict),
                    ("product_category_id", "=", categ.id),
                    ("company_id", "=", company.id),
                ], limit=1)
                if exists:
                    continue
                Policy.create({
                    "verdict": verdict,
                    "product_category_id": categ.id,
                    "location_dest_id": loc.id,
                    "company_id": company.id,
                    "sequence": seq,
                })
                done += 1
                seq += 1
    _logger.info("[ES-H1] terminé — %s règle(s) de dispatch ES créée(s).", done)
