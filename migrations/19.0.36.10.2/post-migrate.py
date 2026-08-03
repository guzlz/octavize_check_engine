# -*- coding: utf-8 -*-
"""v19.0.36.10.2 (2026-05-29) — Sprint 7 fix : seed décisions sur le bon template.

La migration 10.1 cherchait un template nommé « Valorisation Moteur » qui
n'existe pas (le template Valo réel = « RT Diagnostic … », ex id=10). Résultat :
0 décision seedée. Ici on cible les templates de diagnostic/valorisation par
nom (« RT Diagnostic » / « Valorisation »), tous flux. Idempotent.
"""
import logging

_logger = logging.getLogger(__name__)

_DECISIONS = [
    ("consommer_chemises_bloc", "Consommer chemises sur bloc à la rectif ?", 10),
    ("skip_rectif_bloc_me", "Famille ME — pas de rectif bloc", 20),
]


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID

    env = api.Environment(cr, SUPERUSER_ID, {})
    companies = env["res.company"].search([("engine_workshop_enabled", "=", True)])
    if not companies:
        return

    Tmpl = env["engine.control.template"].with_context(active_test=False)
    Dec = env["engine.control.template.operation.decision"]
    done = 0
    for company in companies:
        tmpls = Tmpl.search([
            "|", ("name", "ilike", "RT Diagnostic"), ("name", "ilike", "Valorisation"),
            "|", ("company_id", "=", company.id), ("company_id", "=", False),
        ], order="id")
        # Exclure les templates Usinage (CQ Valo Usinage = flux pièces, pas de
        # décision chemises bloc moteur).
        tmpls = tmpls.filtered(lambda t: "usinage" not in (t.name or "").lower())
        if not tmpls:
            _logger.info("[S7-fix] company %s : aucun template diagnostic — skip.", company.name)
            continue
        for tmpl in tmpls:
            for code, label, seq in _DECISIONS:
                exists = Dec.search([
                    ("template_id", "=", tmpl.id),
                    ("decision_code", "=", code),
                ], limit=1)
                if exists:
                    continue
                Dec.create({
                    "template_id": tmpl.id,
                    "decision_code": code,
                    "decision_label": label,
                    "decision_type": "boolean",
                    "sequence": seq,
                    "company_id": company.id,
                })
                done += 1
    _logger.info("[S7-fix] terminé — %s décision(s) opération seedée(s).", done)
