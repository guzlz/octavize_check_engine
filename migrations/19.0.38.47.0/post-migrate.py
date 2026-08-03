# -*- coding: utf-8 -*-
"""Post-migrate v19.0.38.47.0 — aligne ir_model_data.noupdate=True sur les 7
types de contrôle (engine.control.type).

Le data XML est passé en noupdate="1" (v38.46.0) : à l'upgrade, Odoo saute déjà
la réécriture des champs (décision pilotée par le TAG, cf convert.py). MAIS la
colonne ir_model_data.noupdate est write-once (jamais flippée par un re-load) :
sur les bases déjà installées (staging) elle vaut encore False. On la met à True
pour que l'état stocké reflète l'intention (2ᵉ check natif _load_records + UI
« non modifiable »). Une install fraîche prod crée déjà ces lignes à True.

Idempotent (UPDATE ciblé)."""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute(
        """
        UPDATE ir_model_data
           SET noupdate = TRUE
         WHERE module = 'octavize_check_engine'
           AND model = 'engine.control.type'
           AND noupdate IS DISTINCT FROM TRUE
        """,
    )
    _logger.info(
        "[v38.47.0] ir_model_data.noupdate=True posé sur %s type(s) de contrôle.",
        cr.rowcount,
    )
