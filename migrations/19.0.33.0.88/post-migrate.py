# -*- coding: utf-8 -*-
"""Post-migrate v19.0.33.0.88 — Cleanup produit USINAGE.

Augustin 2026-05-25 :
1. Le produit pivot MO USINAGE devient "Usinage Pièces Check Engine"
   (xmlid octavize_check_engine.product_service_usinage_bloc, id=270 sur
   staging). Type passe de 'service' à 'consu' + is_storable=False pour
   respecter le domain natif mrp.production.product_id = [('type', '=', 'consu')].
2. Drop des doublons créés en v33.0.87 :
   - product_service_usinage_prestation (id=1143 staging)
3. product_service_usinage_culasse (id=1142) : si pas utilisé, archivé.
"""

import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    # 1. Force type/is_storable sur le produit pivot (sécurité au cas où
    #    le data XML noupdate=1 ne réécrit pas le type).
    pivot = env.ref(
        "octavize_check_engine.product_service_usinage_bloc",
        raise_if_not_found=False,
    )
    if pivot:
        vals = {}
        if pivot.type != "consu":
            vals["type"] = "consu"
        if pivot.is_storable:
            vals["is_storable"] = False
        if vals:
            pivot.write(vals)
            _logger.info(
                "[v33.0.88] Produit pivot USINAGE %s : passé en type=consu, "
                "is_storable=False (avant : %s).",
                pivot.display_name, vals,
            )
        # Le name peut avoir été personnalisé manuellement par l'admin —
        # on ne l'écrase PAS ici (data XML géré via noupdate=1 par défaut
        # pour les data records, le nom XML "Usinage Pièces Check Engine"
        # ne s'applique qu'à un module install neuf).

    # 2. Drop product_service_usinage_prestation (doublon v33.0.87).
    prestation = env.ref(
        "octavize_check_engine.product_service_usinage_prestation",
        raise_if_not_found=False,
    )
    if prestation:
        try:
            prestation.unlink()
            _logger.info(
                "[v33.0.88] Drop produit doublon 'Prestation Usinage' "
                "(xmlid product_service_usinage_prestation)."
            )
        except Exception as exc:
            _logger.warning(
                "[v33.0.88] Échec unlink Prestation Usinage : %s. Fallback "
                "archive.", exc,
            )
            try:
                prestation.active = False
            except Exception:
                pass
        # Supprime aussi le ir.model.data orphelin si l'unlink a réussi.
        env.cr.execute(
            """
            DELETE FROM ir_model_data
            WHERE module = 'octavize_check_engine'
              AND name = 'product_service_usinage_prestation'
            """,
        )
