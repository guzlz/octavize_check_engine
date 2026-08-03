"""v19.0.36.39.0 (2026-05-29) — Sprint 8 : auto_print étiquettes produit USINAGE.

Active le natif `auto_print_product_labels` sur le picking_type de réception
des pièces Usinage (REC-PIE-USI, code=incoming) → à la validation de la
réception, Odoo imprime les étiquettes PRODUIT des pièces reçues.

POURQUOI ce sous-ensemble seulement (et pas les lot labels du plan S8 item 1) :
les étiquettes PRODUIT sont par-produit, INDÉPENDANTES du flip tracking
serial→none (Sprint 9). Les étiquettes LOT/SN (auto_print_lot_labels /
auto_print_done_mrp_lot) restent volontairement NON activées ici car elles
dépendent du flip S9 (cf note migration 19.0.36.9.2) — une fois les petites
pièces en tracking=none, elles n'ont plus de lot à étiqueter. On respecte donc
l'ordonnancement S8→S9 déjà acté.

Idempotent : write seulement si pas déjà activé. Détection company via
engine_workshop_enabled. Aucun risque au boot (champ booléen ; effet uniquement
à la validation d'un picking = action humaine, réversible).
"""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def _engine_company_ids(env):
    return env["res.company"].search([("engine_workshop_enabled", "=", True)]).ids


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    companies = _engine_company_ids(env)
    if not companies:
        return
    PT = env["stock.picking.type"]
    rec_usi = PT.search([
        ("code", "=", "incoming"),
        ("company_id", "in", companies),
        ("name", "ilike", "usinage"),
    ])
    for pt in rec_usi:
        if not pt.auto_print_product_labels:
            pt.auto_print_product_labels = True
            _logger.info(
                "[S8] company %s : auto_print_product_labels activé sur "
                "REC-PIE-USI(%s).", pt.company_id.id, pt.id,
            )
    return True
