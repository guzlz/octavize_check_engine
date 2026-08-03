"""v19.0.33.0.9 — DROP COLUMN stock_quant.engine_verdict.

Le field engine_verdict (Selection keep/repair/replace, compute store) a
été supprimé du modèle stock.quant. Sa logique est désormais intégrée
au compute de engine_unified_status (Selection new/keep/to_repair/
repaired/to_replace/replaced).

Cette migration drop la colonne SQL résiduelle pour ne pas garder de
schema orphelin.
"""
import logging

_logger = logging.getLogger(__name__)


def _column_exists(cr, table, column):
    cr.execute(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name = %s AND column_name = %s",
        (table, column),
    )
    return bool(cr.fetchone())


def migrate(cr, version):
    if _column_exists(cr, "stock_quant", "engine_verdict"):
        try:
            cr.execute('ALTER TABLE stock_quant DROP COLUMN "engine_verdict"')
            _logger.info("[v33.0.9] DROP stock_quant.engine_verdict OK")
        except Exception as exc:
            _logger.warning("[v33.0.9] DROP stock_quant.engine_verdict skipped : %s", exc)
    else:
        _logger.info("[v33.0.9] Column stock_quant.engine_verdict déjà absente — skip")
