# -*- coding: utf-8 -*-
"""Post-migrate v19.0.33.0.77 — Seed picking type "Réception pièces Usinage".

Augustin 2026-05-25 : le picking de réception Usinage doit avoir pour
destination la Zone de valorisation/réception (idem Matching). Mais
le picking type REC-MOT est dédié aux moteurs entiers (label trompeur
côté logistique pour Usinage). On crée un type dédié.
"""

import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    company = env["res.company"].search(
        [("engine_workshop_enabled", "=", True)], limit=1,
    )
    if not company:
        _logger.warning(
            "[v33.0.77] Aucune engine company → skip seed picking type.",
        )
        return

    # 1. Récupère le warehouse + la Zone valorisation/réception.
    wh = env["stock.warehouse"].search(
        [("company_id", "=", company.id)], limit=1,
    )
    if not wh:
        _logger.warning(
            "[v33.0.77] Pas de warehouse CHKEN → skip.",
        )
        return
    # Cherche la destination "Zone de valorisation/réception" via le
    # picking type REC-MOT existant (référence sûre).
    rec_mot = env["stock.picking.type"].search([
        ("sequence_code", "=", "REC-MOT"),
        ("company_id", "=", company.id),
    ], limit=1)
    if not rec_mot or not rec_mot.default_location_dest_id:
        _logger.warning(
            "[v33.0.77] picking type REC-MOT introuvable ou sans "
            "default_location_dest_id → skip.",
        )
        return
    zone_valo = rec_mot.default_location_dest_id
    source_loc = rec_mot.default_location_src_id  # customer

    # 2. Crée le picking type "Réception pièces Usinage" si absent.
    PT = env["stock.picking.type"]
    existing = PT.search([
        ("sequence_code", "=", "REC-PIE-USI"),
        ("company_id", "=", company.id),
    ], limit=1)
    if existing:
        _logger.info(
            "[v33.0.77] Picking type REC-PIE-USI déjà présent "
            "(id=%s) → skip.", existing.id,
        )
        target = existing
    else:
        # Crée d'abord la séquence dédiée.
        Sequence = env["ir.sequence"]
        seq = Sequence.search([
            ("code", "=", "engine.reception.pieces.usinage"),
            ("company_id", "=", company.id),
        ], limit=1)
        if not seq:
            seq = Sequence.create({
                "name": "Réception pièces Usinage",
                "code": "engine.reception.pieces.usinage",
                "prefix": "REC-PIE-USI/",
                "padding": 5,
                "company_id": company.id,
            })
        target = PT.create({
            "name": "Réception pièces Usinage",
            "sequence_code": "REC-PIE-USI",
            "code": "incoming",
            "company_id": company.id,
            "warehouse_id": wh.id,
            "default_location_src_id": source_loc.id if source_loc else False,
            "default_location_dest_id": zone_valo.id,
            "sequence_id": seq.id,
            "use_create_lots": False,
            "use_existing_lots": True,
        })
        _logger.info(
            "[v33.0.77] Picking type 'Réception pièces Usinage' créé "
            "(id=%s, dest=%s).", target.id, zone_valo.display_name,
        )

    # 3. Pose le xmlid pour référence code-side.
    IMD = env["ir.model.data"]
    xmlid_module = "octavize_check_engine"
    xmlid_name = "picking_type_reception_pieces_usinage"
    existing_imd = IMD.search([
        ("module", "=", xmlid_module),
        ("name", "=", xmlid_name),
    ], limit=1)
    if existing_imd:
        if existing_imd.res_id != target.id:
            existing_imd.res_id = target.id
    else:
        IMD.create({
            "module": xmlid_module,
            "name": xmlid_name,
            "model": "stock.picking.type",
            "res_id": target.id,
            "noupdate": True,
        })
    _logger.info(
        "[v33.0.77] xmlid %s.%s posé sur picking type id=%s.",
        xmlid_module, xmlid_name, target.id,
    )
