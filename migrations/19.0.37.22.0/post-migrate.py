# -*- coding: utf-8 -*-
"""v19.0.37.22.0 (Inc 6) — retire la demande de pièce chemises AUTO-seedée.

La 37.21.0 (1ère version) seedait automatiquement une demande de pièce chemises
sur les templates Valo. Décision Augustin : config MANUELLE par moteur (chemises
non universelles). On supprime donc l'enregistrement auto-seedé (decision_code
'chemises_bloc') pour que l'admin l'ajoute lui-même via l'onglet « Décisions /
demandes de pièce » du modèle de contrôle, en choisissant le bon produit.

Idempotent : ne supprime QUE le code auto-seedé ; les lignes ajoutées à la main
(autre code) ne sont pas touchées.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    seeded = env["engine.control.template.operation.decision"].search([
        ("decision_code", "=", "chemises_bloc"),
        ("decision_type", "=", "part_request"),
    ])
    if seeded:
        n = len(seeded)
        seeded.unlink()
        _logger.info(
            "[37.22.0] %s demande(s) de pièce chemises auto-seedée(s) "
            "supprimée(s) (config manuelle par moteur).", n,
        )
