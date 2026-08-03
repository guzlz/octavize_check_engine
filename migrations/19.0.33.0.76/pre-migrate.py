# -*- coding: utf-8 -*-
"""Pre-migrate v19.0.33.0.76 — refonte states engine.dossier.piece en
workflow pur (Augustin 2026-05-25).

Avant (v33.0.75) — états verdict-style :
- expected / received / to_keep / to_repair / to_replace / repaired / returned

Après — workflow pur aligné sur les WO de la MO USINAGE :
- expected / received / in_diagnosis / quoted / in_progress / repaired / returned

Mapping :
- expected   → expected    (inchangé)
- received   → received    (inchangé)
- to_keep    → quoted      (la pièce a été diagnostiquée comme OK = devis = 0 opération)
- to_repair  → quoted      (la pièce a un devis d'opérations à faire)
- to_replace → quoted      (= HS, en attente décision client)
- repaired   → repaired    (inchangé)
- returned   → returned    (inchangé)
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    mappings = [
        ("to_keep", "quoted"),
        ("to_repair", "quoted"),
        ("to_replace", "quoted"),
    ]
    total = 0
    for old, new in mappings:
        cr.execute(
            """
            UPDATE engine_dossier_piece
            SET state = %s
            WHERE state = %s
            """,
            (new, old),
        )
        total += cr.rowcount
    _logger.info(
        "[v33.0.76] engine.dossier.piece : %s records mappés vers le "
        "workflow pur (verdict-style → workflow-style).", total,
    )
