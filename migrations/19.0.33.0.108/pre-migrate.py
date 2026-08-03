# -*- coding: utf-8 -*-
"""Pre-migrate v19.0.33.0.108 — Drop engine.routing.workcenter.type_config.

v33.0.107 a introduit le model `engine.routing.workcenter.type_config` (1
record par op × type_OF). Augustin 2026-05-25 : la complexité est dispro-
portionnée — on revient à 3 booleans simples `applicable_to_<type>` sur
`mrp.routing.workcenter`. Cette pre-migrate :

1. Drop la table SQL `engine_routing_workcenter_type_config` (CASCADE pour
   éliminer les FK depuis ses sous-records éventuels).
2. Drop le record ir.model + tous les ir.model.data orphelins du model.
3. Drop la vue notebook XML `mrp_routing_workcenter_form_engine_notebook`
   pour éviter un ParseError au reload des views.
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    # 1. Drop la table.
    cr.execute(
        "DROP TABLE IF EXISTS engine_routing_workcenter_type_config CASCADE;"
    )
    _logger.info("[v33.0.108 pre] Table engine_routing_workcenter_type_config dropée.")

    # 2. Drop le model ir.model + ir.model.data orphelin.
    cr.execute(
        """
        DELETE FROM ir_model_data
        WHERE model = 'ir.model'
          AND res_id IN (
              SELECT id FROM ir_model
              WHERE model = 'engine.routing.workcenter.type_config'
          );
        """
    )
    cr.execute(
        """
        DELETE FROM ir_model_data
        WHERE model = 'engine.routing.workcenter.type_config';
        """
    )
    cr.execute(
        """
        DELETE FROM ir_model_fields
        WHERE model = 'engine.routing.workcenter.type_config';
        """
    )
    cr.execute(
        "DELETE FROM ir_model WHERE model = 'engine.routing.workcenter.type_config';"
    )
    _logger.info("[v33.0.108 pre] ir.model + ir.model.data + ir.model.fields nettoyés.")

    # 3. Drop la view notebook orpheline (référence un model qui n'existe plus).
    cr.execute(
        """
        DELETE FROM ir_ui_view
        WHERE id IN (
            SELECT res_id FROM ir_model_data
            WHERE module = 'octavize_check_engine'
              AND name = 'mrp_routing_workcenter_form_engine_notebook'
              AND model = 'ir.ui.view'
        );
        """
    )
    cr.execute(
        """
        DELETE FROM ir_model_data
        WHERE module = 'octavize_check_engine'
          AND name = 'mrp_routing_workcenter_form_engine_notebook'
          AND model = 'ir.ui.view';
        """
    )
    _logger.info("[v33.0.108 pre] View mrp_routing_workcenter_form_engine_notebook supprimée.")

    # 4. Drop la colonne O2m engine_type_config_ids (computed, donc pas de SQL
    # column directement — juste cleanup des refs dans ir_model_fields).
    cr.execute(
        """
        DELETE FROM ir_model_fields
        WHERE model = 'mrp.routing.workcenter'
          AND name = 'engine_type_config_ids';
        """
    )
    _logger.info("[v33.0.108 pre] Field engine_type_config_ids retiré de ir.model.fields.")
