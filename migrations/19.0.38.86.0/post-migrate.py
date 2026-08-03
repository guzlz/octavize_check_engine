# Part of Octavize CHECK ENGINE.
"""v19.0.38.86.0 — Retrait du champ `source` (provenance inline/stock).

Le champ `source` sur engine.bom.operation et engine.refurbish.operation est
supprimé du code : la provenance d'un sous-ensemble (rectifié dans l'OF vs pris
fini au stock) est désormais déterminée par le CONTENU DU CHARIOT (ce que le
magasin charge), pas par une config d'opération. On drope les colonnes orphelines
laissées par la suppression du champ stocké.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    for table in ("engine_bom_operation", "engine_refurbish_operation"):
        cr.execute(
            "ALTER TABLE IF EXISTS %s DROP COLUMN IF EXISTS source" % table
        )
        _logger.info("[v38.86.0] Colonne %s.source dropée (champ source retiré).", table)
