# -*- coding: utf-8 -*-
"""v19.0.36.82.0 (2026-05-31) — Remplit le poste de travail des étapes Rectif
du process template (étaient vides → config incomplète à l'écran).

Le poste de travail (workcenter) est désormais la source unique sur le step
(le wizard launch aligne le WO Rectif réel dessus, cf wizard v82). On peuple
donc les steps rectif avec leur poste :
  - rectif_culasse_b1 / b2 → « Rectification Culasse »
  - rectif_bloc            → « Rectification Bloc »
  - rectif_vilo            → « Rectification Vilebrequin »

Idempotent : ne touche que les steps sans poste.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

_ROLE_TO_WC_NAME = {
    "rectif_culasse_b1": "Rectification Culasse",
    "rectif_culasse_b2": "Rectification Culasse",
    "rectif_bloc": "Rectification Bloc",
    "rectif_vilo": "Rectification Vilebrequin",
}


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    WC = env["mrp.workcenter"]
    Step = env["engine.process.template.step"]

    # Résout les postes par nom (company 3), avec cache.
    wc_by_name = {}
    for name in set(_ROLE_TO_WC_NAME.values()):
        wc = WC.search([("name", "=", name), ("company_id", "=", 3)], limit=1) \
            or WC.search([("name", "=", name)], limit=1)
        if wc:
            wc_by_name[name] = wc.id
        else:
            _logger.warning("[82.0] poste « %s » introuvable.", name)

    filled = 0
    for step in Step.search([("step_role", "in", list(_ROLE_TO_WC_NAME))]):
        if step.workcenter_id:
            continue
        wc_id = wc_by_name.get(_ROLE_TO_WC_NAME[step.step_role])
        if wc_id:
            step.workcenter_id = wc_id
            filled += 1
    _logger.info("[82.0] %s step(s) rectif peuplé(s) avec leur poste.", filled)
