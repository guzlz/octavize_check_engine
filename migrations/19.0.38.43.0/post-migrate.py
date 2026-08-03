# -*- coding: utf-8 -*-
"""Post-migrate v19.0.38.43.0 — recompute is_seeded sur engine.control.type.

`cq_valo_usinage` est ajouté à seeded_codes (ribbon « Type standard » + protection
code/unlink). is_seeded est STOCKÉ et calculé sur dépendance `code` : sur upgrade
sans changement de code, il ne se recalcule pas tout seul → on force le recompute
pour que le ribbon apparaisse sur le type Usinage (et reste cohérent partout).

Les noms uniformisés (préfixe « CQ ») sont rechargés automatiquement par le data
XML (noupdate=0) — pas besoin de migration pour ça.
"""

import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    types = env["engine.control.type"].with_context(active_test=False).search([])
    types.invalidate_recordset(["is_seeded"])
    types._compute_is_seeded()
    _logger.info(
        "[v38.43.0] is_seeded recalculé sur %s type(s) de contrôle.", len(types),
    )
