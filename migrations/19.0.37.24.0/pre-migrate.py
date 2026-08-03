# -*- coding: utf-8 -*-
"""v19.0.37.24.0 — re-run propre après l'échec du post-migrate 37.23.0 (bug |=
sur modèles différents qui avait planté l'upgrade et laissé l'ACL part.request
non chargée). Idempotent : drop ciblé de la greffe signals (recréée depuis XML).
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute(
        """
        DELETE FROM ir_ui_view
        WHERE id IN (
            SELECT res_id FROM ir_model_data
            WHERE module = 'octavize_check_engine'
              AND model = 'ir.ui.view'
              AND name = 'view_engine_control_session_form_signals'
        )
        """
    )
    _logger.info("[37.24.0] greffe signals droppée (%s) — recréée.", cr.rowcount)
