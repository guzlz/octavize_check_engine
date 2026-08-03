"""v19.0.33.0.0 — Migration data + DROP COLUMN.

Refonte architecture vers 4 picking_types custom (Matching/ES/Garantie/Usinage)
avec dispatch via picking_type.engine_workflow_code.

Étapes :
1. DATA MIGRATE : recopier les anciennes valeurs des fields engine_* dans
   les nouveaux fields (best-effort, sans erreur si la colonne n'existe pas).
2. DROP COLUMN : supprimer les colonnes des fields obsolètes pour libérer le schema.
3. CLEANUP : neutraliser les anciens pickings inter-WO encore en draft
   (cancel + clear is_engine_inter_wo).
4. SEED : appeler `_create_engine_stock_config()` sur les companies engine
   pour s'assurer que les 4 PT engine v33 sont créés.

NB : sur staging V2, le pattern recommandé est `wipe complet` (cf migration
19.0.32.0.0/post-migrate.py qui a wipé transactionnel CHKEN). Cette
migration est conçue pour fonctionner aussi sur une DB non wipée — elle
data-migrate au mieux ce qui peut l'être, et drop le reste.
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


def _safe_execute(cr, sql, params=None, label=""):
    """Exécute le SQL avec savepoint, ignore + log si raise."""
    try:
        cr.execute("SAVEPOINT v33_migrate")
        cr.execute(sql, params or ())
        cr.execute("RELEASE SAVEPOINT v33_migrate")
    except Exception as exc:
        cr.execute("ROLLBACK TO SAVEPOINT v33_migrate")
        _logger.warning("[v33.0.0 migrate] %s skipped : %s", label, exc)


def migrate(cr, version):
    _logger.info("[v19.0.33.0.0] Starting post-migrate refactor 4 picking_types.")

    # ─── 1. DATA MIGRATE mrp.routing.workcenter ───────────────────────────
    # is_rectif_operation → engine_is_rectif_op
    if _column_exists(cr, "mrp_routing_workcenter", "is_rectif_operation"):
        _safe_execute(
            cr,
            """UPDATE mrp_routing_workcenter SET engine_is_rectif_op = is_rectif_operation
               WHERE is_rectif_operation IS NOT NULL""",
            label="copy is_rectif_operation → engine_is_rectif_op",
        )

    # engine_rectif_mode → engine_rectif_subassembly (mapping vilebrequin↔vilo)
    if _column_exists(cr, "mrp_routing_workcenter", "engine_rectif_mode"):
        _safe_execute(
            cr,
            """UPDATE mrp_routing_workcenter
               SET engine_rectif_subassembly = CASE
                   WHEN engine_rectif_mode = 'vilebrequin' THEN 'vilo'
                   WHEN engine_rectif_mode IN ('bloc', 'culasse') THEN engine_rectif_mode
                   ELSE NULL
               END
               WHERE engine_rectif_mode IS NOT NULL""",
            label="copy engine_rectif_mode → engine_rectif_subassembly",
        )

    # engine_location_dest_id → engine_picking_after_dest + set engine_has_picking_after=True
    if _column_exists(cr, "mrp_routing_workcenter", "engine_location_dest_id"):
        _safe_execute(
            cr,
            """UPDATE mrp_routing_workcenter
               SET engine_picking_after_dest = engine_location_dest_id,
                   engine_has_picking_after = TRUE
               WHERE engine_location_dest_id IS NOT NULL""",
            label="copy engine_location_dest_id → engine_picking_after_dest",
        )

    # engine_magasin_validates_at_finish → engine_require_magasin_validation
    if _column_exists(cr, "mrp_routing_workcenter", "engine_magasin_validates_at_finish"):
        _safe_execute(
            cr,
            """UPDATE mrp_routing_workcenter
               SET engine_require_magasin_validation = engine_magasin_validates_at_finish
               WHERE engine_magasin_validates_at_finish IS NOT NULL""",
            label="copy engine_magasin_validates_at_finish → engine_require_magasin_validation",
        )

    # ─── 2. DROP COLUMNS obsolètes ────────────────────────────────────────
    drops = [
        ("mrp_routing_workcenter", "engine_location_dest_id"),
        ("mrp_routing_workcenter", "engine_magasin_validates_at_start"),
        ("mrp_routing_workcenter", "engine_magasin_validates_at_finish"),
        ("mrp_routing_workcenter", "applicable_for_matching"),
        ("mrp_routing_workcenter", "applicable_for_es"),
        ("mrp_routing_workcenter", "applicable_for_usinage"),
        ("mrp_routing_workcenter", "applicable_for_garantie"),
        ("mrp_routing_workcenter", "applicable_for_assemblage"),
        ("mrp_routing_workcenter", "is_rectif_operation"),
        ("mrp_routing_workcenter", "engine_rectif_mode"),
        ("mrp_routing_workcenter", "engine_rectif_product_id"),
        # mrp.workorder : engine_inter_wo_picking_id est compat field (non-stored)
        # mais la colonne SQL peut exister depuis v31.0.18. On la drop.
        ("mrp_workorder", "engine_inter_wo_picking_id"),
    ]
    for table, column in drops:
        if _column_exists(cr, table, column):
            _safe_execute(
                cr,
                'ALTER TABLE "%s" DROP COLUMN "%s"' % (table, column),
                label="DROP %s.%s" % (table, column),
            )

    # ─── 3. CLEANUP pickings inter-WO existants ───────────────────────────
    if _column_exists(cr, "stock_picking", "is_engine_inter_wo"):
        # Cancel les pickings inter-WO en draft/confirmed (jamais validés)
        _safe_execute(
            cr,
            """UPDATE stock_picking
               SET state = 'cancel'
               WHERE is_engine_inter_wo = TRUE
                 AND state IN ('draft', 'confirmed', 'assigned', 'waiting')""",
            label="cancel pickings inter-WO non validés",
        )
        # Tous les pickings is_engine_inter_wo → False (le field reste en
        # compat mais perd sa sémantique système v32)
        _safe_execute(
            cr,
            "UPDATE stock_picking SET is_engine_inter_wo = FALSE WHERE is_engine_inter_wo = TRUE",
            label="reset is_engine_inter_wo = FALSE",
        )

    # ─── 4. SEED des 4 PT engine v33 ──────────────────────────────────────
    # Via l'ORM cette fois (le model engine_picking_type est chargé).
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    engine_companies = env["res.company"].search(
        [("engine_workshop_enabled", "=", True)]
    )
    for company in engine_companies:
        try:
            company._create_engine_stock_config()
            _logger.info(
                "[v33.0.0] Seeded engine picking_types for company %s",
                company.name,
            )
        except Exception as exc:
            _logger.warning(
                "[v33.0.0] Seed engine picking_types failed for company %s : %s",
                company.name, exc,
            )

    _logger.info("[v19.0.33.0.0] post-migrate done.")
