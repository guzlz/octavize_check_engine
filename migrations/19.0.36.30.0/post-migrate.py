# -*- coding: utf-8 -*-
"""v19.0.36.30.0 (2026-05-29) — S9 : drop colonne stock_quant.engine_unified_status.

Le field + compute engine_unified_status ont été supprimés du modèle
(remplacés par le helper non-stocké stock.quant._engine_is_to_replace, cf
v29.0). Cette migration retire la colonne SQL orpheline. Idempotente
(IF EXISTS).
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        ALTER TABLE stock_quant DROP COLUMN IF EXISTS engine_unified_status
    """)
    _logger.info("[S9 v30] colonne stock_quant.engine_unified_status droppée (si présente).")
