# -*- coding: utf-8 -*-
"""v19.0.37.23.0 (Inc 6 refonte) — drop CIBLÉ de la vue greffe qui référence les
champs retirés de operation_decision (part_target/value_qty) + piece_signal_ids.

Piège Odoo 19 (cf feedback_odoo19_drop_field_stale_view) : une vue HÉRITÉE encore
référençant un champ retiré casse la validation combinée au chargement. On
supprime UNIQUEMENT la greffe concernée (par xmlid) — surtout PAS un DELETE
arch_db LIKE large (qui toucherait des vues sans rapport, ex rapports/templates
documents). Elle est recréée proprement depuis le XML à l'upgrade.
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
    _logger.info(
        "[37.23.0] vue greffe signals supprimée (%s) — recréée depuis le XML.",
        cr.rowcount,
    )
