# -*- coding: utf-8 -*-
"""v19.0.38.168.0 (2026-06-08) — Lot D : DROP COLUMN du champ scan supprimé.

Tourne APRÈS la synchro schéma (le modèle engine.scan.step est chargé SANS le
champ `requires_chariot`) : Odoo ne recrée donc pas cette colonne ; on la
supprime ici, défensivement.

`requires_chariot` était un Selection STOCKÉ. Le pré-migrate a purgé les vues
stale + les étapes chariot mortes ; il reste à dropper la colonne orpheline.

Idempotent, défensif (IF EXISTS + vérif table).
"""
import logging

_logger = logging.getLogger(__name__)


def _table_exists(cr, table):
    cr.execute("SELECT to_regclass(%s)", (table,))
    return cr.fetchone()[0] is not None


def migrate(cr, version):
    if not _table_exists(cr, "engine_scan_step"):
        _logger.info("[38.168] table engine_scan_step absente : pas de DROP COLUMN.")
        return
    cr.execute(
        "ALTER TABLE engine_scan_step DROP COLUMN IF EXISTS requires_chariot"
    )
    _logger.info(
        "[38.168] engine_scan_step.requires_chariot : colonne chariot droppée."
    )
