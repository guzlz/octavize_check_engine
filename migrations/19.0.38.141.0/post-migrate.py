# -*- coding: utf-8 -*-
"""v38.141 — Aligne les délais client existants sur les valeurs métier validées
et recalcule l'échéance des dossiers ouverts.

Le seed engine_delay_config_data.xml est noupdate="1" : les records déjà en base
ne se mettent pas à jour tout seuls. On force ici les valeurs cibles
(Matching 30 · ES 60 · Rectification 21 · Garantie 14), puis on recalcule
delai_deadline (champ stocké) pour les dossiers non terminés.
"""
from odoo import SUPERUSER_ID, api

TARGET_SLA = {
    "MATCHING": 30,
    "ES": 60,
    "USINAGE": 21,
    "GARANTIE": 14,
}


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    DelayConfig = env["engine.delay.config"].with_context(active_test=False)
    for type_of, days in TARGET_SLA.items():
        config = DelayConfig.search([("type_OF", "=", type_of)], limit=1)
        if config:
            config.sla_days = days

    # Recompute des échéances stockées (le délai a pu changer pour certains types).
    dossiers = env["engine.dossier"].search([
        ("state", "not in", ("livre", "archive", "refuse")),
    ])
    if dossiers:
        dossiers._compute_delai_deadline()
