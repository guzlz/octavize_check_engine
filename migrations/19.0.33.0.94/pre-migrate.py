# -*- coding: utf-8 -*-
"""Pre-migrate v19.0.33.0.94 — Drop page "MO Hierarchy Tree".

Augustin 2026-05-25 : drop de la page custom "MO Hierarchy Tree" sur
mrp.production form view. Avant de reloader le XML
(mrp_bom_structure_views.xml qui supprime la page bom_structure), il
FAUT supprimer le record d'inherit qui ciblait cette page, sinon
ParseError au load.
"""

import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    # Drop le record d'inherit qui cachait la page (xpath
    # //page[@name='bom_structure'] qui n'existera plus après le reload XML).
    hide_view = env.ref(
        "octavize_check_engine.mrp_production_form_view_hide_bom_structure",
        raise_if_not_found=False,
    )
    if hide_view:
        try:
            hide_view.unlink()
            _logger.info(
                "[v33.0.94 pre-migrate] Drop view "
                "mrp_production_form_view_hide_bom_structure (xpath sur "
                "page bom_structure désormais inexistante).",
            )
        except Exception as exc:  # noqa: BLE001
            _logger.warning(
                "[v33.0.94 pre-migrate] Échec unlink "
                "mrp_production_form_view_hide_bom_structure : %s.", exc,
            )
    # Cleanup ir.model.data orphelin par sécurité.
    env.cr.execute(
        """
        DELETE FROM ir_model_data
        WHERE module = 'octavize_check_engine'
          AND name = 'mrp_production_form_view_hide_bom_structure'
        """,
    )
