# -*- coding: utf-8 -*-
"""Pre-migrate v19.0.33.0.110 — Migration field production_id → production_ids
sur engine.dossier.piece + add engine_dossier_piece_id sur mrp.production.

Le M2o `production_id` (legacy v33.0.0-109) est transformé en computed
(active_production) qui lit O2m production_ids inverse de
mrp.production.engine_dossier_piece_id. Pour préserver les liaisons
existantes, on backfill la nouvelle FK avant qu'Odoo drop l'ancienne
colonne SQL.
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    # 1. Vérifie que la colonne engine_dossier_piece_id existe avant qu'Odoo
    # ne la crée (init du field au load module). Sinon noop : Odoo créera.
    cr.execute(
        """
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'mrp_production'
          AND column_name = 'engine_dossier_piece_id';
        """
    )
    if not cr.fetchone():
        cr.execute(
            "ALTER TABLE mrp_production "
            "ADD COLUMN IF NOT EXISTS engine_dossier_piece_id INTEGER;"
        )
        _logger.info(
            "[v33.0.110 pre] Column mrp_production.engine_dossier_piece_id "
            "créée."
        )

    # 2. Backfill : pour chaque engine_dossier_piece avec production_id non
    # vide, copier vers mrp_production.engine_dossier_piece_id.
    cr.execute(
        """
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'engine_dossier_piece'
          AND column_name = 'production_id';
        """
    )
    if cr.fetchone():
        cr.execute(
            """
            UPDATE mrp_production p
            SET engine_dossier_piece_id = piece.id
            FROM engine_dossier_piece piece
            WHERE piece.production_id = p.id
              AND p.engine_dossier_piece_id IS NULL;
            """
        )
        backfilled = cr.rowcount
        _logger.info(
            "[v33.0.110 pre] Backfill engine_dossier_piece_id : %s MO liées.",
            backfilled,
        )

    # 3. Drop l'ancienne colonne production_id sur engine_dossier_piece
    # (Odoo recrée le field comme computed). On laisse la colonne, juste
    # nettoyer ir_model_fields pour que l'init redéfinisse le field.
    cr.execute(
        """
        DELETE FROM ir_model_fields
        WHERE model = 'engine.dossier.piece'
          AND name = 'production_id';
        """
    )
    cr.execute(
        "ALTER TABLE engine_dossier_piece DROP COLUMN IF EXISTS production_id;"
    )
    _logger.info(
        "[v33.0.110 pre] Column engine_dossier_piece.production_id droppée "
        "(remplacée par compute stored)."
    )
