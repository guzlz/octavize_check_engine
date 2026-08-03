# -*- coding: utf-8 -*-
"""Post-migrate v19.0.33.0.73 — bascule les engine.dossier.piece avec
state='received' MAIS sans lot_id réel vers state='expected'.

v33.0.72 a introduit le nouveau default state='expected' (À recevoir)
sur engine.dossier.piece. Avant v33.0.72, le default était 'received'
(Reçue), ce qui était faux côté commercial (le commercial saisissait
les pièces avant la réception physique).

Cette migration corrige rétroactivement les pieces créées avant
v33.0.72 qui n'ont PAS encore été matchées à un stock.lot réel
(= jamais passées par le wizard logistique de réception physique).
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute(
        """
        UPDATE engine_dossier_piece
        SET state = 'expected'
        WHERE state = 'received'
          AND lot_id IS NULL
        RETURNING id
        """
    )
    rows = cr.fetchall()
    _logger.info(
        "[v33.0.73] %s engine.dossier.piece basculées de 'received' "
        "vers 'expected' (pas de lot_id physique).",
        len(rows),
    )
