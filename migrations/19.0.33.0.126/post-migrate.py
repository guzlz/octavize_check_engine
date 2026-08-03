# -*- coding: utf-8 -*-
"""Post-migrate v19.0.33.0.126 — Extension de v33.0.118 (sync multi-company)
aux resource.calendar.leaves liées aux resources CHKEN.

CONTEXTE : v33.0.118 syncait workcenter.company_id → resource_id.company_id.
Mais les resource.calendar.leaves (slots planning Gantt) rattachées à ces
resources restaient sur Flat Experts SAS, ce qui plante au démarrage d'un
WO sur ces workcenters (resource.calendar.leaves multi-company rule bloque
la lecture).

CETTE MIGRATION : pour chaque resource.resource CHKEN, force toutes les
resource.calendar.leaves rattachées à avoir le même company_id. SQL direct
pour bypass ACL multi-company.
"""

import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    engine_companies = env["res.company"].search([
        ("engine_workshop_enabled", "=", True),
    ])
    if not engine_companies:
        _logger.info(
            "[v33.0.126 post] Aucune company engine_workshop_enabled. Skip."
        )
        return

    # 1. Récupère toutes les resource.resource CHKEN (via SQL pour bypass ACL).
    cr.execute(
        """
        SELECT id, company_id FROM resource_resource
        WHERE company_id IN %s
        """,
        (tuple(engine_companies.ids),),
    )
    chken_resources = cr.fetchall()
    if not chken_resources:
        _logger.info(
            "[v33.0.126 post] Aucune resource.resource CHKEN. Skip."
        )
        return

    chken_res_ids = [r[0] for r in chken_resources]
    company_by_res = {r[0]: r[1] for r in chken_resources}

    # 2. Sync resource.calendar.leaves rattachées à ces resources.
    cr.execute(
        """
        SELECT id, resource_id, company_id FROM resource_calendar_leaves
        WHERE resource_id IN %s
        """,
        (tuple(chken_res_ids),),
    )
    leaves = cr.fetchall()
    mismatched = 0
    for lid, rid, cid in leaves:
        target_company = company_by_res.get(rid)
        if not target_company or cid == target_company:
            continue
        cr.execute(
            "UPDATE resource_calendar_leaves SET company_id = %s WHERE id = %s",
            (target_company, lid),
        )
        mismatched += 1
    _logger.info(
        "[v33.0.126 post] resource.calendar.leaves : %s records resync sur "
        "%s scannés (toutes resources CHKEN).",
        mismatched, len(leaves),
    )

    # 3. Idem pour resource.calendar (le calendar lié au resource). Si la
    # resource a un calendar_id rattaché à une autre company, on force aussi.
    cr.execute(
        """
        SELECT rr.id, rr.calendar_id, rc.company_id, rr.company_id
        FROM resource_resource rr
        JOIN resource_calendar rc ON rc.id = rr.calendar_id
        WHERE rr.id IN %s
        """,
        (tuple(chken_res_ids),),
    )
    calendars = cr.fetchall()
    cal_mismatched = 0
    for _rr_id, cal_id, cal_company, rr_company in calendars:
        if not cal_company or cal_company == rr_company:
            continue
        # Le calendar est partagé : on ne le déplace PAS (impact croisé). On
        # log juste l'anomalie pour audit. L'admin peut soit créer un calendar
        # CHKEN dédié, soit laisser (les leaves CHKEN sont déjà fixées).
        _logger.warning(
            "[v33.0.126 post] resource.calendar id=%s sur company=%s mais "
            "utilisé par resource.resource CHKEN (company=%s). Calendar "
            "non déplacé (risque d'impact croisé). Vérifier si dédicace "
            "calendar CHKEN nécessaire.",
            cal_id, cal_company, rr_company,
        )
        cal_mismatched += 1
    if cal_mismatched:
        _logger.warning(
            "[v33.0.126 post] %s resource.calendar incohérents (juste log, "
            "pas modifié).",
            cal_mismatched,
        )
