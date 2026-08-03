# -*- coding: utf-8 -*-
"""v19.0.37.32.0 (go-live P0-B) — Backbone stock : 3 corrections.

1. WORKCENTERS → ATELIER. Les postes pointaient leur engine_location_id vers des
   zones ARCHIVÉES (Démontage 162 / Sablage 49 / Rectif 51 / Fab 130) alors que
   la company a été re-loggée sur l'Atelier unique (v37.20.0). mrp.production.
   _compute_locations en faisait la source de la MO → réservation cassée
   silencieusement. On re-pointe tout poste dont la zone est archivée vers
   l'Atelier (le compute garde aussi désormais sur .active, ceinture+bretelles).

2. WAREHOUSE → mrp_one_step. Le warehouse CHKEN était en 'pbm' (2-step) alors
   que le flux est one-step (chariot immobile + gate de présence par opération
   qui remplace le pick Pré-prod, à la bonne granularité). On bascule en
   mrp_one_step ; le natif désactive la route pbm. On archive en plus les
   picking types Pick-Components / Store-After-Manuf devenus inutiles.

3. GATE DE PRÉSENCE sur la Rectif Culasse. Symétrie avec la Fabrication : le WO
   Rectif Culasse ne doit pas démarrer tant que les pièces culasse ne sont pas
   sur le chariot. Aujourd'hui seedé seulement sur la Fab.

Idempotent. Résolu via champs société + helpers, pas d'ID codé en dur.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    companies = env["res.company"].search([("engine_workshop_enabled", "=", True)])
    if not companies:
        _logger.info("[37.32.0] Aucune company atelier — skip.")
        return

    for company in companies:
        comp = company.with_company(company)
        atelier = comp._get_engine_atelier_location()
        if not atelier:
            _logger.warning("[37.32.0] %s : pas d'Atelier résolu — skip.", company.name)
            continue

        # 1) Workcenters dont la zone est archivée -> Atelier
        repointed = 0
        wcs = env["mrp.workcenter"].with_context(active_test=False).search([])
        for wc in wcs:
            loc = wc.engine_location_id
            if loc and not loc.active and loc.company_id.id == company.id:
                wc.engine_location_id = atelier.id
                repointed += 1
        _logger.info(
            "[37.32.0] %s : %s workcenter(s) re-pointé(s) -> Atelier %s.",
            company.name, repointed, atelier.id,
        )

        # 2) Warehouse -> mrp_one_step (+ archive picking types pbm/sam orphelins)
        wh = env["stock.warehouse"].search(
            [("company_id", "=", company.id)], order="sequence,id", limit=1,
        )
        if wh and wh.manufacture_steps != "mrp_one_step":
            try:
                wh.manufacture_steps = "mrp_one_step"
                _logger.info(
                    "[37.32.0] %s : warehouse %s -> mrp_one_step.",
                    company.name, wh.name,
                )
            except Exception as e:  # noqa: BLE001
                _logger.error(
                    "[37.32.0] %s : bascule mrp_one_step KO : %s", company.name, e,
                )
        if wh:
            for fname in ("pbm_type_id", "sam_type_id"):
                pt = wh[fname] if fname in wh._fields else False
                if pt and pt.active:
                    pt.active = False
                    _logger.info(
                        "[37.32.0] %s : picking type %s archivé.", company.name, pt.name,
                    )

        # 3) Gate de présence sur la Rectif Culasse (symétrie fab)
        culasse_ops = env["mrp.routing.workcenter"].search([
            ("engine_operation_type", "=", "rectif"),
            ("engine_rectif_subassembly", "=", "culasse"),
        ]).filtered(
            lambda o: o.engine_presence_rule != "required_parts_present"
            and (not o.bom_id.company_id or o.bom_id.company_id.id == company.id)
        )
        if culasse_ops:
            culasse_ops.write({"engine_presence_rule": "required_parts_present"})
            _logger.info(
                "[37.32.0] %s : gate de présence posée sur %s op(s) Rectif Culasse.",
                company.name, len(culasse_ops),
            )
