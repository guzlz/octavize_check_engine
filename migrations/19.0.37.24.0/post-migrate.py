# -*- coding: utf-8 -*-
"""v19.0.37.24.0 — cleanup garanti après l'échec 37.23.0 : retire la décision
morte consommer_chemises_bloc (template + sessions). Idempotent.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    total = 0
    for model in (
        "engine.control.template.operation.decision",
        "engine.control.session.operation.decision",
    ):
        recs = env[model].search([
            ("decision_code", "=", "consommer_chemises_bloc"),
        ])
        if recs:
            total += len(recs)
            recs.unlink()
    if total:
        _logger.info(
            "[37.24.0] %s décision(s) consommer_chemises_bloc supprimée(s).",
            total,
        )
