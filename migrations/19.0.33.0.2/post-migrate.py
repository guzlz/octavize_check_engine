"""v19.0.33.0.2 — Simplification post-décision Augustin (nuit 24/05).

L'archi "4 picking_types engine custom" (v33.0.0) a été simplifiée :
on revient à 1 SEUL picking_type "Cycle moteur" (PT 88 legacy). Le dispatch
matching/es/garantie/usinage se fait désormais via dossier.type_OF (compute
sur mrp.production.engine_workflow_code).

Cette migration nettoie les artefacts v33.0.0 :
1. DROP les 4 PT engine seedés (id 96/97/98/99 sur staging V2)
2. DROP leurs 4 séquences custom (engine.picking.type.{matching,es,garantie,usinage}.X)
3. DROP les colonnes res_company.engine_picking_type_{matching,es,garantie,usinage}_id
4. DROP les colonnes stock_picking_type.engine_workflow_code / engine_default_bom_id /
   engine_default_routing_workcenter_ids (le model stock_picking_type_engine.py
   a été supprimé)
5. Restaurer mrp_bom.picking_type_id = 88 sur la BOM 72 M97.01 ROOT
   (revert du UPDATE NULL fait dans la session précédente)
6. Repointer res_company.engine_picking_type_diagnostic_id sur PT 88
   (cleared par session précédente)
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
        cr.execute("SAVEPOINT v33_2_migrate")
        cr.execute(sql, params or ())
        cr.execute("RELEASE SAVEPOINT v33_2_migrate")
    except Exception as exc:
        cr.execute("ROLLBACK TO SAVEPOINT v33_2_migrate")
        _logger.warning("[v33.0.2 migrate] %s skipped : %s", label, exc)


def migrate(cr, version):
    _logger.info("[v19.0.33.0.2] Simplification 4 PT engine → 1 PT.")

    # ─── 1. Identifier les PT engine seedés v33.0.0 ───────────────────────
    # Avant drop, on récupère la liste des PT engine via leur engine_workflow_code
    # (colonne encore présente à ce stade puisque le module n'est pas encore
    # upgrade dans la transaction). Si la colonne a déjà été droppée, fallback
    # par name ilike.
    engine_pt_ids = []
    if _column_exists(cr, "stock_picking_type", "engine_workflow_code"):
        cr.execute("SELECT id FROM stock_picking_type WHERE engine_workflow_code IS NOT NULL")
        engine_pt_ids = [r[0] for r in cr.fetchall()]
    else:
        # Fallback par name pattern (Cycle moteur Matching/ES/Garantie/Usinage)
        cr.execute(
            """SELECT id FROM stock_picking_type
               WHERE name::text ILIKE '%Cycle moteur Matching%'
                  OR name::text ILIKE '%Cycle moteur Échange Standard%'
                  OR name::text ILIKE '%Cycle moteur Garantie%'
                  OR name::text ILIKE '%Cycle moteur Usinage%'"""
        )
        engine_pt_ids = [r[0] for r in cr.fetchall()]

    _logger.info("[v33.0.2] %s PT engine v33.0.0 détectés à drop : %s",
                 len(engine_pt_ids), engine_pt_ids)

    # ─── 2. Identifier les sequences custom de ces PT ─────────────────────
    seq_ids_to_drop = []
    if engine_pt_ids:
        cr.execute(
            "SELECT sequence_id FROM stock_picking_type WHERE id IN %s AND sequence_id IS NOT NULL",
            (tuple(engine_pt_ids),),
        )
        seq_ids_to_drop = [r[0] for r in cr.fetchall()]

    # ─── 3. Repointer res_company.engine_picking_type_diagnostic_id sur PT 88 ─
    # (cleared par session précédente, on restaure)
    _safe_execute(
        cr,
        """UPDATE res_company
           SET engine_picking_type_diagnostic_id = 88
           WHERE engine_workshop_enabled = TRUE
             AND engine_picking_type_diagnostic_id IS NULL""",
        label="restore engine_picking_type_diagnostic_id = 88",
    )

    # ─── 4. Restaurer mrp_bom.picking_type_id = 88 ─────────────────────────
    # (cleared par session précédente sur BOM 72 M97.01 ROOT)
    _safe_execute(
        cr,
        """UPDATE mrp_bom SET picking_type_id = 88
           WHERE picking_type_id IS NULL
             AND id = 72""",
        label="restore mrp_bom 72 picking_type_id = 88",
    )

    # ─── 5. Drop les PT engine seedés v33.0.0 + leurs sequences ───────────
    # Préalable : clear toutes les FK qui pourraient bloquer
    if engine_pt_ids:
        # Clear res_company FK pointing to these PT
        for col in (
            "engine_picking_type_matching_id",
            "engine_picking_type_es_id",
            "engine_picking_type_garantie_id",
            "engine_picking_type_usinage_id",
        ):
            if _column_exists(cr, "res_company", col):
                _safe_execute(
                    cr,
                    "UPDATE res_company SET %s = NULL WHERE %s IN %%s" % (col, col),
                    (tuple(engine_pt_ids),),
                    label="clear res_company.%s" % col,
                )
        # Drop PT
        _safe_execute(
            cr,
            "DELETE FROM stock_picking_type WHERE id IN %s",
            (tuple(engine_pt_ids),),
            label="DELETE engine PT seedés v33",
        )
        # Drop sequences orphelines
        if seq_ids_to_drop:
            _safe_execute(
                cr,
                "DELETE FROM ir_sequence WHERE id IN %s",
                (tuple(seq_ids_to_drop),),
                label="DELETE engine sequences orphelines",
            )

    # ─── 6. DROP COLUMN res_company.engine_picking_type_<X>_id ────────────
    drops_company = [
        "engine_picking_type_matching_id",
        "engine_picking_type_es_id",
        "engine_picking_type_garantie_id",
        "engine_picking_type_usinage_id",
    ]
    for col in drops_company:
        if _column_exists(cr, "res_company", col):
            _safe_execute(
                cr,
                'ALTER TABLE res_company DROP COLUMN "%s"' % col,
                label="DROP res_company.%s" % col,
            )

    # ─── 7. DROP COLUMN stock_picking_type.engine_workflow_code + autres ──
    # (model stock_picking_type_engine.py supprimé en v33.0.2)
    drops_pt = [
        "engine_workflow_code",
        "engine_default_bom_id",
    ]
    for col in drops_pt:
        if _column_exists(cr, "stock_picking_type", col):
            _safe_execute(
                cr,
                'ALTER TABLE stock_picking_type DROP COLUMN "%s"' % col,
                label="DROP stock_picking_type.%s" % col,
            )

    # Drop la M2M intermédiaire si elle existe
    _safe_execute(
        cr,
        "DROP TABLE IF EXISTS stock_picking_type_engine_default_workcenter_rel",
        label="DROP M2M table engine_default_workcenter_rel",
    )

    _logger.info("[v19.0.33.0.2] post-migrate done.")
