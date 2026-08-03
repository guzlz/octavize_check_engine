# -*- coding: utf-8 -*-
"""v19.0.37.34.0 (go-live P1) — Crons engine réactivés + fuite multi-company corrigée.

1. CRONS. Les 6 crons engine étaient active=false en DB (leur seed est
   noupdate=1, donc son active=True ne se ré-applique jamais aux records
   existants). Archivage dossiers, alertes chariots / points bloquants,
   précompute constructibilité, libération réservations ES, best-seller rank
   restaient muets. On les réactive + reset nextcall.

2. FUITE MULTI-COMPANY. engine_workshop_enabled avait été seedé sur
   base.main_company (= Flat Experts SAS), activant le custom atelier sur la
   mauvaise société. On le retire de Flat SAS DÈS LORS qu'une vraie société
   atelier (CHECK ENGINE) porte déjà le flag — on ne risque donc jamais de
   désactiver le custom partout. (Le seed source est corrigé en parallèle.)

Idempotent.
"""
import logging

from odoo import SUPERUSER_ID, api, fields

_logger = logging.getLogger(__name__)

CRON_XMLIDS = [
    "octavize_check_engine.cron_engine_dossier_archive",
    "octavize_check_engine.cron_engine_pending_magasin_arrivals",
    "octavize_check_engine.cron_engine_constructibility_precompute",
    "octavize_check_engine.cron_clear_expired_motor_reservations",
    "octavize_check_engine.ir_cron_engine_bestseller_rank",
    "octavize_check_engine.cron_engine_dossier_check_blocked",
]


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    reactivated = 0
    for xmlid in CRON_XMLIDS:
        cron = env.ref(xmlid, raise_if_not_found=False)
        if cron and not cron.active:
            cron.active = True
            cron.nextcall = fields.Datetime.now()
            reactivated += 1
    _logger.info("[37.34.0] %s cron(s) engine réactivé(s).", reactivated)

    main = env.ref("base.main_company", raise_if_not_found=False)
    if main and main.engine_workshop_enabled:
        others = env["res.company"].search([
            ("engine_workshop_enabled", "=", True), ("id", "!=", main.id),
        ])
        if others:
            main.engine_workshop_enabled = False
            _logger.info(
                "[37.34.0] engine_workshop_enabled retiré de %s (fuite ; "
                "atelier = %s).", main.name, ", ".join(others.mapped("name")),
            )
