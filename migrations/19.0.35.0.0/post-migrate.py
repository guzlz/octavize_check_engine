"""v19.0.35.0.0 (Augustin 2026-05-26) — REFONTE STOCK : move_raw.location_id
= racine warehouse (CHKEN/Stock) au lieu d'une sous-location précise.

Pourquoi : en v34 les move_raw avaient location_id = "Zone démontage" (162)
à la création de la MO. Quand le chariot bougeait (hooks v34
_engine_move_chariot vers Magasin/CHARIOTS, Banc Fabrication, etc.), les
move_raw restaient figés → action_assign cherchait dans la mauvaise loc →
quants non réservés → "Réservation incomplète" au start WO Fab.

Patch v34.0.14 : sync location_id côté button_start WO Fab. Fragile +
double truth (vraie loc dynamique chariot vs. snapshot move_raw).

v35 = bonne archi : on figue location_id à la PARENTE RACINE (CHKEN/Stock
id=149). action_assign cherche via child_of/parent_path → trouve les
quants dans n'importe quelle sous-location (Magasin/CHARIOTS, Banc Fab,
Zone Démontage, Zone Sablage, Zone Rectif, etc.).

Cette migration aligne les MO engine existantes (non démarrées) sur la
nouvelle archi : write move_raw.location_id = warehouse.lot_stock_id pour
toutes les move_raw en state draft/confirmed/assigned/partially_available
sur les MO engine non encore en state 'progress'/'done'/'cancel'.

Idempotent : skip si déjà alignée.
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = _get_env(cr)

    # On ne migre que les MO engine de la company CHKEN, encore actives
    # (pas done/cancel) et pas encore démarrées (state in draft/confirmed/
    # planned). Les MO en progress ont déjà leurs move_lines créées, on
    # n'y touche pas pour ne pas casser une réservation existante.
    chken_co = env["res.company"].search([("name", "=", "CHKEN")], limit=1)
    if not chken_co:
        _logger.info("[v35 migration] Pas de company CHKEN → skip.")
        return

    productions = env["mrp.production"].search([
        ("company_id", "=", chken_co.id),
        ("state", "in", ("draft", "confirmed")),
        ("dossier_id", "!=", False),
    ])
    if not productions:
        _logger.info("[v35 migration] Pas de MO engine éligibles.")
        return

    relocated_total = 0
    for production in productions:
        if (
            not production.picking_type_id
            or not production.picking_type_id.warehouse_id
        ):
            continue
        stock_root = production.picking_type_id.warehouse_id.lot_stock_id
        if not stock_root or stock_root.company_id != chken_co:
            continue
        moves_to_relocate = production.move_raw_ids.filtered(
            lambda m: m.state not in ("cancel", "done")
            and m.location_id != stock_root
        )
        if moves_to_relocate:
            moves_to_relocate.write({"location_id": stock_root.id})
            relocated_total += len(moves_to_relocate)
            _logger.info(
                "[v35 migration] MO %s : %s move_raw relocate vers %s",
                production.name, len(moves_to_relocate),
                stock_root.complete_name,
            )

    _logger.info(
        "[v35 migration] Total : %s move_raw relocate vers racine warehouse "
        "sur %s MO engine.",
        relocated_total, len(productions),
    )


def _get_env(cr):
    from odoo.api import Environment
    from odoo import SUPERUSER_ID

    return Environment(cr, SUPERUSER_ID, {})
