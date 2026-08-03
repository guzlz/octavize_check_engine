# -*- coding: utf-8 -*-
"""v19.0.38.175.0 — backfill emplacement « Pièces neuves à contrôler » (Inc 5).

Le post_init `_post_init_engine_magasin` ne s'exécute QUE sur une install fraîche ;
les sociétés engine déjà installées (staging/prod) n'ont jamais reçu l'emplacement
de zone de contrôle qui alimente la worklist « À ranger » du dashboard magasinier.
Backfill idempotent via `_create_engine_magasin_config` (self-provision),
cf [[feedback_module_self_provision_install]].
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID

    env = api.Environment(cr, SUPERUSER_ID, {})
    companies = env["res.company"].search(
        [("engine_location_magasin_id", "!=", False)]
    )
    if not companies:
        return
    companies._create_engine_magasin_config()
    _logger.info(
        "[38.175] Emplacement « Pièces neuves à contrôler » backfillé pour "
        "%s société(s) engine.",
        len(companies),
    )
