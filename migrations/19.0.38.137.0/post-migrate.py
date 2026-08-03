# -*- coding: utf-8 -*-
"""v19.0.38.137.0 (2026-06-08) — ES : reprise = note gratuite, pas un forfait.

Décision Augustin 2026-06-08 (réalignement spec §3 Phase A / ES-A2) : en ÉCHANGE
STANDARD, on vend UNIQUEMENT le moteur reconditionné (ligne « Moteur du dossier »,
seq 10). La reprise de l'ancien moteur HS du client est reprise à 0 € et ne doit
apparaître que comme MENTION cosmétique sur le devis.

Avant ce pass, la ligne de devis par défaut ES seq 20 pointait le « Forfait
Échange Standard » (service tarifé via pricelist) → le devis facturait DEUX fois
le moteur (moteur ~12 000 € + forfait ~11 500 € = ~23 500 €). Bug.

Ce pass convertit la ligne ES seq 20 existante (`quotation_default_es_reprise`)
en source `note` (display_type='line_note' à la génération du devis), idempotent.
Les devis ES déjà créés ne sont pas retouchés (le commercial corrige à la main
si besoin). noupdate=1 sur le seed XML → c'est ce pass qui met à jour le réel.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

NOTE_TEXT = (
    "Reprise de l'ancien moteur (repris à 0 € dans le cadre de l'échange "
    "standard)."
)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    line = env.ref(
        "octavize_check_engine.quotation_default_es_reprise",
        raise_if_not_found=False,
    )
    # Filet : si l'xmlid a sauté, on retrouve la ligne ES « reprise » (toute
    # ligne ES qui n'est pas la ligne moteur du dossier).
    if not line:
        line = env["engine.quotation.default.line"].search([
            ("type_OF", "=", "ES"),
            ("product_source", "in", ("fixed", "forfait_motor_code")),
        ], limit=1)

    if not line:
        _logger.info("[38.137] aucune ligne devis ES « reprise » à convertir.")
        return

    line.write({
        "product_source": "note",
        "product_id": False,
        "note": NOTE_TEXT,
    })
    _logger.info(
        "[38.137] ligne devis ES seq %s convertie en note de reprise gratuite.",
        line.sequence,
    )
