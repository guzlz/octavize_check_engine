# -*- coding: utf-8 -*-
"""Pre-migrate v19.0.33.0.75 — Merge verdict + state sur
engine.dossier.piece (Augustin 2026-05-25).

Avant : 2 fields séparés
- verdict (to_repair/to_replace/to_keep/hs)
- state (expected/received/diagnosed/quoted/approved/sandblasting/
  machining/quality_check/repaired/hs_returned)

Après : 1 seul field state unifié
- expected / received / to_keep / to_repair / to_replace / repaired / returned

Mapping de migration :
- state 'dismantled'    → 'received' (deja drop v33.0.74)
- state 'diagnosed'     → utilise verdict si renseigné, sinon 'received'
- state 'quoted'        → utilise verdict ('to_repair' par défaut)
- state 'approved'      → 'to_repair' (workflow lancé)
- state 'sandblasting'  → 'to_repair'
- state 'machining'     → 'to_repair'
- state 'quality_check' → 'repaired'
- state 'repaired'      → 'repaired'
- state 'hs_returned'   → 'to_replace'
- state 'received' avec verdict='to_keep' → 'to_keep'
- state 'received' avec verdict='to_repair' → 'to_repair'
- state 'received' avec verdict='to_replace' → 'to_replace'
- state 'received' avec verdict='hs' → 'to_replace'
- state 'expected', 'received' sans verdict : inchangé
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    # 1. Convertit les states obsolètes vers le nouveau référentiel.
    # SQL direct (pré-migration, avant le nouveau schema).
    mappings = [
        # (old_state, condition_verdict, new_state)
        ("hs_returned", None, "to_replace"),
        ("quality_check", None, "repaired"),
        ("approved", None, "to_repair"),
        ("sandblasting", None, "to_repair"),
        ("machining", None, "to_repair"),
        ("quoted", None, "to_repair"),
        ("diagnosed", "to_keep", "to_keep"),
        ("diagnosed", "to_repair", "to_repair"),
        ("diagnosed", "to_replace", "to_replace"),
        ("diagnosed", "hs", "to_replace"),
        ("diagnosed", None, "received"),  # diagnosed sans verdict
        ("received", "to_keep", "to_keep"),
        ("received", "to_repair", "to_repair"),
        ("received", "to_replace", "to_replace"),
        ("received", "hs", "to_replace"),
    ]
    total_updated = 0
    for old_state, verdict_cond, new_state in mappings:
        if verdict_cond is None:
            # Met à jour les records sans verdict (ou tous selon old_state).
            if old_state in ("diagnosed",):
                # 'diagnosed' sans verdict → 'received'
                cr.execute(
                    """
                    UPDATE engine_dossier_piece
                    SET state = %s
                    WHERE state = %s AND verdict IS NULL
                    """,
                    (new_state, old_state),
                )
            else:
                # Le state old_state mappe directement sans verdict.
                cr.execute(
                    """
                    UPDATE engine_dossier_piece
                    SET state = %s
                    WHERE state = %s
                    """,
                    (new_state, old_state),
                )
        else:
            cr.execute(
                """
                UPDATE engine_dossier_piece
                SET state = %s
                WHERE state = %s AND verdict = %s
                """,
                (new_state, old_state, verdict_cond),
            )
        total_updated += cr.rowcount
    _logger.info(
        "[v33.0.75] engine.dossier.piece : %s records migrés vers le state unifié.",
        total_updated,
    )

    # 2. Drop la colonne verdict (sera recréée fields si on touchait au schema,
    # mais on a droppé le field Python).
    cr.execute(
        """
        ALTER TABLE engine_dossier_piece
        DROP COLUMN IF EXISTS verdict
        """
    )
    # Et drop l'entrée ir_model_fields associée pour éviter le orphan field.
    cr.execute(
        """
        DELETE FROM ir_model_fields
        WHERE model = 'engine.dossier.piece' AND name = 'verdict'
        """
    )
    _logger.info(
        "[v33.0.75] Colonne verdict supprimée de engine_dossier_piece + "
        "ir_model_fields cleané.",
    )
