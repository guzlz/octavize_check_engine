"""v19.0.38.250.0 — Rattrapage du maillon « retour magasin » post-rectif.

Le fix 38.250 crée, au button_finish de la rectif d'un SOUS-OF assemblable
(culasse / bloc / vilo), le picking EN ATTENTE Zone Rectif → CHARIOTS qui
ramène le sous-ensemble assemblé au magasin (validation magasinier).

Les sous-OF DÉJÀ terminés avant le fix ont leur kit assemblé ORPHELIN en zone
Rectif (vécu live : culasse B1 du dossier MATCHING/97.01/2026/0265, lot 0000075,
bloquée en Zone Rectification) → on crée ici le picking manquant pour chacun.

Idempotent : skip si un picking ouvert de cet OF vers CHARIOTS existe déjà ;
no-op naturel si le kit n'est plus en zone (consommé par la fab, dossier livré).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Flow = env["engine.stock.flow"]
    Picking = env["stock.picking"]
    subs = env["engine.refurbish.order"].search([
        ("parent_refurbish_order_id", "!=", False),
        ("state", "=", "done"),
    ])
    n = 0
    for sub in subs:
        kit = sub.refurbished_product_id
        company = sub.company_id
        chariots = company._get_engine_magasin_chariot_location() \
            if company else False
        op = sub.operation_ids.filtered(
            lambda o: o.operation_type == "rectif" and o.state == "done"
        )[:1]
        zone = op._engine_zone() if op else False
        if not (kit and chariots and zone):
            continue
        if Picking.search_count([
            ("state", "in", ["draft", "confirmed", "assigned"]),
            ("location_dest_id", "=", chariots.id),
            ("move_ids.engine_refurbish_order_id", "=", sub.id),
        ]):
            continue
        picking = Flow.route_owner_quants_between_zones(
            sub, zone, chariots, product_ids=kit.ids, validate=False,
        )
        if picking:
            n += 1
            _logger.info(
                "[38.250] sous-OF %s : picking retour magasin %s créé (%s).",
                sub.name, picking.name, kit.display_name,
            )
    _logger.info("[38.250] %s picking(s) retour magasin rattrapé(s).", n)
