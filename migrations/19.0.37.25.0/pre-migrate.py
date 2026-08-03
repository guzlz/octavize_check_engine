# -*- coding: utf-8 -*-
"""v19.0.37.25.0 (Inc 6) — drop du layer « décisions opérations » (Sprint 7).

skip_rectif_bloc_me devient inutile avec le multi-BOM (une famille sans rectif
bloc, ex ME, a une BOM sans l'opération). On supprime les modèles
operation_decision + leurs vues. Pre-migrate : drop CIBLÉ des vues qui
référencent operation_decision_ids (chaîne très spécifique, pas de DELETE large)
ou dont le model est operation_decision — recréées/désinstallées depuis le XML.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute(
        """
        DELETE FROM ir_ui_view
        WHERE arch_db::text LIKE '%%operation_decision_ids%%'
           OR model IN (
               'engine.control.template.operation.decision',
               'engine.control.session.operation.decision'
           )
        """
    )
    _logger.info(
        "[37.25.0] %s vue(s) operation_decision supprimée(s) — recréées/"
        "désinstallées depuis le XML.", cr.rowcount,
    )
