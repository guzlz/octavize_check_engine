# -*- coding: utf-8 -*-
"""Post-migrate v19.0.33.0.64 — seed location USINAGE_EN_ATTENTE_LIVRAISON
+ engine.control.type USINAGE_DIAG (Phase D7 + D3).

D7 : location stock dédiée pour les pièces USINAGE rectifiées en
attente de livraison (= étagère temporaire avant le wizard final).
Située sous le warehouse CHKEN.

D3 : type de contrôle qualité pièce USINAGE — verdict_on_lines=False
(pas de matrice keep/repair/replace, juste mesures dimensionnelles
+ booleans GO/NO-GO + photos).
"""

import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    # 1. Trouve la company engine (CHKEN).
    company = env["res.company"].search(
        [("engine_workshop_enabled", "=", True)], limit=1,
    )
    if not company:
        _logger.warning(
            "[v33.0.64 D7] Aucune engine company → skip seed location.",
        )
        return

    # 2. Trouve la location racine "Stock" du WH CHKEN.
    wh = env["stock.warehouse"].search(
        [("company_id", "=", company.id)], limit=1,
    )
    if not wh or not wh.lot_stock_id:
        _logger.warning(
            "[v33.0.64 D7] Pas de warehouse CHKEN ou lot_stock_id absent "
            "→ skip seed location.",
        )
        return

    Location = env["stock.location"]
    # 3. Crée la location USINAGE_EN_ATTENTE_LIVRAISON si absente.
    name = "Usinage — en attente de livraison"
    existing = Location.with_context(active_test=False).search([
        ("name", "=", name),
        ("location_id", "=", wh.lot_stock_id.id),
        ("company_id", "=", company.id),
    ], limit=1)
    if existing:
        _logger.info(
            "[v33.0.64 D7] Location '%s' déjà présente (id=%s).",
            name, existing.id,
        )
    else:
        loc = Location.create({
            "name": name,
            "location_id": wh.lot_stock_id.id,
            "usage": "internal",
            "company_id": company.id,
        })
        # XMLID pour référencement code-side.
        env["ir.model.data"].create({
            "name": "location_usinage_en_attente_livraison",
            "module": "octavize_check_engine",
            "model": "stock.location",
            "res_id": loc.id,
            "noupdate": True,
        })
        _logger.info(
            "[v33.0.64 D7] Location '%s' créée (id=%s).", name, loc.id,
        )

    # 4. Crée le type de contrôle USINAGE_DIAG si absent.
    ControlType = env["engine.control.type"]
    if "code" in ControlType._fields:
        ctype = ControlType.search([("code", "=", "usinage_diag")], limit=1)
        if not ctype:
            ctype_vals = {
                "code": "usinage_diag",
                "name": "Diagnostic pièce USINAGE",
                "company_id": company.id,
            }
            if "verdict_on_lines" in ControlType._fields:
                ctype_vals["verdict_on_lines"] = False
            ctype = ControlType.create(ctype_vals)
            _logger.info(
                "[v33.0.64 D3] engine.control.type 'usinage_diag' créé "
                "(id=%s, verdict_on_lines=False).", ctype.id,
            )
        else:
            _logger.info(
                "[v33.0.64 D3] engine.control.type 'usinage_diag' déjà "
                "présent (id=%s).", ctype.id,
            )
