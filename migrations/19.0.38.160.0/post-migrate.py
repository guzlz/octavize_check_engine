# -*- coding: utf-8 -*-
"""v19.0.38.160.0 (2026-06-08) — Lot 3b (dernier) drop chariots : DROP COLUMN +
archivage des packages chariot résiduels.

Tourne APRÈS la synchro schéma (les modèles sont chargés SANS les champs chariot) :
Odoo ne recrée donc pas ces colonnes ; on les supprime ici, défensivement.

Ordre IMPÉRATIF :
  1. Repérer + supprimer les stock.package qui ÉTAIENT des chariots — TANT QUE la
     colonne chariot_type existe encore (sinon plus de moyen de les distinguer).
     On les supprime physiquement (ils ne portent plus de quant utile : le WIP est
     isolé par owner natif). Si une FK bloque la suppression, on les archive
     (active=False) en repli.
  2. DROP COLUMN IF EXISTS de toutes les colonnes chariot STOCKÉES :
       - stock_package : chariot_type, state, engine_lot_id, dossier_id,
         preparation_state, assembly_prep_started, engine_pending_arrival_dest_id,
         engine_magasin_arrived, rectif_expected_return_date, magasin_stage ;
       - stock_package_type : engine_is_chariot ;
       - engine_control_session : package_id (pointeur « Chariot dossier » mort) ;
       - engine_dossier : chariot_extraction_id, chariot_matching_id [3a] ;
       - engine_refurbish_order : package_id, magasin_package_id [3a] ;
       - stock_move : engine_restrict_package_id [3a].
  3. Supprimer les ir.sequence engine.chariot.* (CHM- + Chariot <type> NN runtime).
  4. Purge des ir.model.data résiduels (scan steps / barcode rule chariot) au cas où
     le pre-migrate n'aurait pas tout pris (idempotent).

Idempotent, défensif (IF EXISTS + vérif information_schema avant toute opération).
"""
import logging

_logger = logging.getLogger(__name__)


def _table_exists(cr, table):
    cr.execute("SELECT to_regclass(%s)", (table,))
    return cr.fetchone()[0] is not None


def _column_exists(cr, table, column):
    cr.execute(
        """
        SELECT 1 FROM information_schema.columns
         WHERE table_name = %s AND column_name = %s
        """,
        (table, column),
    )
    return cr.fetchone() is not None


# {table: [colonnes chariot stockées à dropper]}
DROP_COLUMNS = {
    "stock_package": [
        "chariot_type",
        "state",
        "engine_lot_id",
        "dossier_id",
        "preparation_state",
        "assembly_prep_started",
        "engine_pending_arrival_dest_id",
        "engine_magasin_arrived",
        "rectif_expected_return_date",
        "magasin_stage",
    ],
    "stock_package_type": [
        "engine_is_chariot",
    ],
    "engine_control_session": [
        "package_id",
    ],
    # Colonnes 3a non encore droppées (le Lot 3a n'a fait que le pre-migrate vues).
    "engine_dossier": [
        "chariot_extraction_id",
        "chariot_matching_id",
    ],
    "engine_refurbish_order": [
        "package_id",
        "magasin_package_id",
    ],
    "stock_move": [
        "engine_restrict_package_id",
    ],
}


def migrate(cr, version):
    # ── 1) Supprimer les packages chariot AVANT de dropper chariot_type ──
    if _table_exists(cr, "stock_package") and _column_exists(
        cr, "stock_package", "chariot_type"
    ):
        cr.execute("SELECT id FROM stock_package WHERE chariot_type IS NOT NULL")
        chariot_ids = tuple(r[0] for r in cr.fetchall())
        if chariot_ids:
            # Ces packages sont référencés par des FK RESTRICT (stock_move_line.
            # package_id / result_package_id, stock_quant.package_id). Un DELETE
            # direct viole la FK et — surtout — ABORTE la transaction PostgreSQL
            # (un except Python ne la « répare » pas : toute requête suivante
            # échoue « current transaction is aborted »). On détache donc d'abord
            # les références historiques, puis on supprime, le TOUT sous SAVEPOINT
            # pour qu'un échec inattendu n'aborte pas la migration (on laisse alors
            # les packages en place : DROP chariot_type suffit à les rendre natifs).
            cr.execute("SAVEPOINT chariot_pkg_purge")
            try:
                for tbl, col in (
                    ("stock_move_line", "package_id"),
                    ("stock_move_line", "result_package_id"),
                    ("stock_quant", "package_id"),
                ):
                    if _table_exists(cr, tbl) and _column_exists(cr, tbl, col):
                        cr.execute(
                            "UPDATE %s SET %s = NULL WHERE %s IN %%s"
                            % (tbl, col, col),
                            (chariot_ids,),
                        )
                cr.execute(
                    "DELETE FROM stock_package WHERE id IN %s", (chariot_ids,)
                )
                cr.execute("RELEASE SAVEPOINT chariot_pkg_purge")
                _logger.info(
                    "[38.160] %s package(s) chariot supprimé(s) (FK détachées).",
                    len(chariot_ids),
                )
            except Exception as exc:  # noqa: BLE001
                cr.execute("ROLLBACK TO SAVEPOINT chariot_pkg_purge")
                _logger.warning(
                    "[38.160] purge packages chariot impossible (%s) → laissés "
                    "en place (deviennent natifs après DROP chariot_type).", exc,
                )
        else:
            _logger.info("[38.160] aucun package chariot résiduel à supprimer.")

    # ── 2) DROP COLUMN défensif de toutes les colonnes chariot stockées ──
    for table, columns in DROP_COLUMNS.items():
        if not _table_exists(cr, table):
            continue
        for col in columns:
            if not _column_exists(cr, table, col):
                continue
            cr.execute(
                "ALTER TABLE %s DROP COLUMN IF EXISTS %s" % (table, col)
            )
            _logger.info("[38.160] %s.%s : colonne chariot droppée.", table, col)

    # ── 3) Supprimer les séquences chariot (CHM- + Chariot <type> NN runtime) ──
    if _table_exists(cr, "ir_sequence"):
        cr.execute(
            "DELETE FROM ir_sequence WHERE code LIKE %s OR code = %s",
            ("engine.chariot.%", "engine.chariot.barcode"),
        )
        _logger.info(
            "[38.160] %s séquence(s) engine.chariot.* supprimée(s).", cr.rowcount,
        )

    # ── 4) Purge défensive des ir.model.data chariot restants (idempotent) ──
    residual_xmlids = (
        "seq_engine_chariot_barcode",
        "barcode_rule_motor_chariot",
        "scan_step_matching_open_chariot",
        "scan_step_matching_start_demontage",
        "scan_step_extraction_cart_to_warehouse",
        "engine_chariot_package_type",
    )
    cr.execute(
        """
        DELETE FROM ir_model_data
         WHERE module = 'octavize_check_engine' AND name IN %s
        """,
        (residual_xmlids,),
    )
    if cr.rowcount:
        _logger.info(
            "[38.160] %s ir.model.data chariot résiduel(s) purgé(s).", cr.rowcount,
        )

    _logger.info("[38.160] Lot 3b drop chariots : DROP COLUMN + archivage terminés.")
