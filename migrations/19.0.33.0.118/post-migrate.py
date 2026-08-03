# -*- coding: utf-8 -*-
"""Post-migrate v19.0.33.0.118 — Sync resource.resource.company_id avec
mrp.workcenter.company_id pour tous les workcenters CHKEN.

CONTEXTE : la migration multi-company v3 (mai 2026) a basculé les
workcenters vers CHECK ENGINE via SQL direct sans propager à
resource.resource (record fantôme lié via mrp.workcenter.resource_id).
Conséquence : les workcenters affichaient company_id=CHKEN dans l'UI
mais leur resource.resource sous-jacente restait sur Flat Experts SAS.

L'erreur visible : clic sur "Aperçu des nomenclatures" depuis une BOM
CHKEN raise 403 sur resource.resource multi-company (admin CHKEN qui
lit un record Flat Experts).

CETTE MIGRATION : sync systématique workcenter.company_id ->
resource_id.company_id pour TOUS les workcenters CHKEN. Idempotent
(s'exécute à chaque update du module). Évite tout drift futur.
"""

import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    # Récupère toutes les workcenters CHKEN (company.engine_workshop_enabled).
    engine_companies = env["res.company"].search([
        ("engine_workshop_enabled", "=", True),
    ])
    if not engine_companies:
        _logger.info(
            "[v33.0.118 post] Aucune company engine_workshop_enabled. Skip."
        )
        return

    workcenters = env["mrp.workcenter"].search([
        ("company_id", "in", engine_companies.ids),
    ])
    if not workcenters:
        _logger.info(
            "[v33.0.118 post] Aucun workcenter CHKEN. Skip."
        )
        return

    # Sync via SQL direct pour bypass les ACL (les resource.resource fantômes
    # peuvent être sur d'autres companies, donc env ORM ne peut pas lire).
    mismatched_count = 0
    for wc in workcenters:
        if not wc.resource_id:
            continue
        # Lit le company_id réel via SQL pour bypass ACL multi-company.
        cr.execute(
            "SELECT company_id FROM resource_resource WHERE id = %s",
            (wc.resource_id.id,),
        )
        row = cr.fetchone()
        if not row:
            continue
        current_company_id = row[0]
        if current_company_id == wc.company_id.id:
            continue
        cr.execute(
            "UPDATE resource_resource SET company_id = %s WHERE id = %s",
            (wc.company_id.id, wc.resource_id.id),
        )
        mismatched_count += 1
        _logger.info(
            "[v33.0.118 post] Workcenter %s (id=%s, company=%s) : "
            "resource.resource %s rebasculée de company_id=%s vers %s.",
            wc.name, wc.id, wc.company_id.name,
            wc.resource_id.id, current_company_id, wc.company_id.id,
        )

    _logger.info(
        "[v33.0.118 post] Sync terminé : %s resource.resource synchronisées "
        "sur %s workcenters CHKEN scannés.",
        mismatched_count, len(workcenters),
    )
