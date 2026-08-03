# Part of Octavize CHECK ENGINE.
"""Pre-migrate v19.0.38.84.0 — DROP de 11 champs morts.

Audit dédié : champs jamais lus par le runtime (vestiges d'archis abandonnées),
dont les définitions Python et les vues ont été retirées dans la même version.
On droppe les colonnes correspondantes pour ne pas laisser de colonnes orphelines.

Idempotent + défensif : chaque colonne n'est droppée que si elle existe encore
(information_schema). Les colonnes au type/owner contrôlé (littéraux ci-dessous)
→ interpolation %% sûre sur l'ALTER (pas d'entrée utilisateur).
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    drops = [
        ("product_template", "is_assembly_kit"),
        ("product_product", "vilo_tourillon_min"),
        ("product_product", "vilo_tourillon_max"),
        ("product_product", "vilo_maneton_min"),
        ("product_product", "vilo_maneton_max"),
        ("stock_move", "operation_required"),
        ("stock_move", "operation_performed"),
        ("engine_dossier", "is_chken_owned"),
        ("res_company", "engine_single_of_enabled"),
        ("stock_picking", "workorder_id"),
        ("stock_picking", "is_engine_inter_wo"),
        ("engine_bom_operation", "require_qc"),
    ]
    dropped = []
    for table, col in drops:
        cr.execute(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name=%s AND column_name=%s",
            (table, col),
        )
        if cr.fetchone():
            cr.execute('ALTER TABLE "%s" DROP COLUMN "%s"' % (table, col))
            dropped.append("%s.%s" % (table, col))
    _logger.info(
        "[v38.84.0] Colonnes mortes droppées (%s) : %s",
        len(dropped),
        ", ".join(dropped) if dropped else "aucune (déjà absentes)",
    )
