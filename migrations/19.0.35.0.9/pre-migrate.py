"""v19.0.36.0.5 (2026-05-27) — Drop wizard sablage + chariot magasin matching.

Contexte : spec révisée Augustin 2026-05-26 — au sablage MATCHING, les pièces
restent TOUTES sur le chariot matching. Plus de transport vers magasin pendant
le sablage. Le wizard `engine.sablage.cart.assignment.wizard` (tri opérateur)
n'est plus pertinent → drop complet.

Cette migration :
1. Libère au pool tous les `stock.package` chariot_type='magasin' actuellement
   liés à un dossier via `engine_dossier.chariot_extraction_id` (state=available,
   dossier_id=False, location_id reste où il est). Les quants présents ne sont
   PAS déplacés — c'est au magasinier de les ranger.
2. Drop SQL de la colonne `chariot_extraction_id` sur `engine_dossier`.
3. Drop SQL de la table `engine_sablage_cart_assignment_wizard` et
   `engine_sablage_part_line` (TransientModel — pas critique mais propre).
4. Cleanup `ir.model.data` + `ir.model.fields` orphelins.

Idempotent.
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    _logger.info("[v36.0.5] Drop chariot_extraction_id + wizard sablage")

    # 1. Libérer chariots magasin actuellement liés via chariot_extraction_id
    cr.execute("""
        SELECT column_name FROM information_schema.columns
         WHERE table_name='engine_dossier' AND column_name='chariot_extraction_id'
    """)
    if cr.fetchone():
        cr.execute("""
            SELECT DISTINCT chariot_extraction_id
              FROM engine_dossier
             WHERE chariot_extraction_id IS NOT NULL
        """)
        package_ids = [r[0] for r in cr.fetchall()]
        if package_ids:
            cr.execute("""
                UPDATE stock_package
                   SET state='available',
                       dossier_id=NULL,
                       preparation_state=NULL
                 WHERE id = ANY(%s)
                   AND chariot_type='magasin'
            """, (package_ids,))
            _logger.info(
                "[v36.0.5] Libéré %s chariot(s) magasin au pool",
                cr.rowcount,
            )

        # 2. Drop colonne
        cr.execute("ALTER TABLE engine_dossier DROP COLUMN chariot_extraction_id")
        _logger.info("[v36.0.5] DROP COLUMN engine_dossier.chariot_extraction_id OK")

    # 3. Drop tables wizard (TransientModel)
    for table in ("engine_sablage_part_line", "engine_sablage_cart_assignment_wizard"):
        cr.execute("""
            SELECT 1 FROM information_schema.tables WHERE table_name=%s
        """, (table,))
        if cr.fetchone():
            cr.execute("DROP TABLE %s CASCADE" % table)
            _logger.info("[v36.0.5] DROP TABLE %s OK", table)

    # 4. Cleanup ir.model.data + ir.model.fields orphelins
    orphan_models = (
        "engine.sablage.cart.assignment.wizard",
        "engine.sablage.part.line",
    )
    cr.execute("""
        DELETE FROM ir_model_fields
         WHERE model = ANY(%s)
            OR relation = ANY(%s)
    """, (list(orphan_models), list(orphan_models)))
    cr.execute("""
        DELETE FROM ir_model_data
         WHERE module='octavize_check_engine'
           AND (name LIKE 'view_engine_sablage_%%'
                OR name LIKE 'action_engine_sablage_%%'
                OR name LIKE 'access_engine_sablage_%%'
                OR name LIKE 'model_engine_sablage_%%')
    """)
    cr.execute("""
        DELETE FROM ir_model
         WHERE model = ANY(%s)
    """, (list(orphan_models),))

    # Field related sur mrp_production.chariot_magasin_id : drop column si stockée
    # (related non-stored normalement, mais belt+suspenders)
    cr.execute("""
        SELECT column_name FROM information_schema.columns
         WHERE table_name='mrp_production' AND column_name='chariot_magasin_id'
    """)
    if cr.fetchone():
        cr.execute("ALTER TABLE mrp_production DROP COLUMN chariot_magasin_id")
        _logger.info("[v36.0.5] DROP COLUMN mrp_production.chariot_magasin_id OK")
