# -*- coding: utf-8 -*-
"""Pre-migrate v19.0.33.0.117 — Drop 2 view records legacy v33.0.0 qui
doublonnaient les fields engine_* sur la form mrp.routing.workcenter.

Sans ce drop, Odoo conserve les anciens views et applique en double les
inherits (notebook v33.0.116 + 4 groupes legacy v33.0.0).
"""

import logging

_logger = logging.getLogger(__name__)


VIEWS_TO_DROP = [
    "view_mrp_bom_form_engine_inter_wo",
    "view_mrp_routing_workcenter_form_engine",
]


def migrate(cr, version):
    for xmlid in VIEWS_TO_DROP:
        cr.execute(
            """
            DELETE FROM ir_ui_view
            WHERE id IN (
                SELECT res_id FROM ir_model_data
                WHERE module = 'octavize_check_engine'
                  AND name = %s
                  AND model = 'ir.ui.view'
            );
            """,
            (xmlid,),
        )
        cr.execute(
            """
            DELETE FROM ir_model_data
            WHERE module = 'octavize_check_engine'
              AND name = %s
              AND model = 'ir.ui.view';
            """,
            (xmlid,),
        )
        _logger.info("[v33.0.117 pre] View %s droppée.", xmlid)
