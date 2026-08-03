# -*- coding: utf-8 -*-
"""v19.0.36.10.1 (2026-05-29) — Sprint 7 : seed catalogue décisions opérations CQ.

Seed les 2 décisions opérations connues sur le template CQ Valorisation
Moteur (consommer_chemises_bloc, skip_rectif_bloc_me) — lues par le wizard
launch (steps optionnels Rectif Bloc). Idempotent (skip si code déjà présent).
Détection company via engine_workshop_enabled ; template localisé par nom
(« Contrôle Valorisation Moteur »).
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
        tmpl = Tmpl.search([
            ("name", "ilike", "Valorisation Moteur"),
            "|", ("company_id", "=", company.id), ("company_id", "=", False),
        ], order="id", limit=1)
        if not tmpl:
            _logger.info("[S7] company %s : template Valo introuvable — skip.", company.name)
            continue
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
    _logger.info("[S7] terminé — %s décision(s) opération seedée(s).", done)
