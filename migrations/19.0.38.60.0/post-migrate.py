# Part of Octavize CHECK ENGINE.
"""v19.0.38.60.0 — Chariots : nom lisible « Chariot <type> NN » + type de colis
« Chariot roulant » posé d'office.

- Renumérote les chariots EXISTANTS par type (ordre de création) en
  « Chariot matching 01 », « Chariot magasin 02 »… (≤ 100 → 2 chiffres).
- Pose le type de colis « Chariot roulant » (seedé) sur les chariots qui n'en
  ont pas.
- Aligne le number_next des séquences par type pour la suite.

Sur une install fraîche (prod) il n'y a aucun chariot → no-op.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Pkg = env["stock.package"].sudo()
    word_map = Pkg._CHARIOT_NAME_WORD
    ptype = env["stock.package.type"].sudo().search(
        [("engine_is_chariot", "=", True)], limit=1,
    )
    counts = {}
    chariots = Pkg.search([("chariot_type", "!=", False)], order="id")
    for chariot in chariots:
        vals = {}
        word = word_map.get(chariot.chariot_type)
        if word:
            counts[chariot.chariot_type] = counts.get(chariot.chariot_type, 0) + 1
            vals["name"] = "Chariot %s %02d" % (word, counts[chariot.chariot_type])
        if ptype and not chariot.package_type_id:
            vals["package_type_id"] = ptype.id
        if vals:
            chariot.write(vals)
    # Réaligne les séquences par type (number_next = nb existants + 1).
    for chariot_type, count in counts.items():
        seq = Pkg._chariot_name_sequence(chariot_type)
        if seq:
            seq.sudo().number_next = count + 1
    _logger.info(
        "[38.60.0] %s chariot(s) renommé(s) « Chariot <type> NN » + type de colis posé.",
        len(chariots),
    )
