"""v19.0.38.22.9 — seed des emplacements spéciaux recond sur le picking type.

Backfill (idempotent) des 3 nouveaux champs d'emplacement du PT « Reconditionnement »
(scrap / magasin / overflow) depuis les pointeurs société existants (onglet legacy
masqué). Le PT id=126 (déjà créé en 38.22.7) n'avait pas ces champs ; on les pose
ici. Les futurs PT les reçoivent à la création (getter).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

_FIELDS = (
    "engine_location_scrap_id",
    "engine_location_magasin_id",
    "engine_location_overflow_id",
)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Company = env["res.company"]
    if "engine_workshop_enabled" not in Company._fields:
        return
    for company in Company.search([("engine_workshop_enabled", "=", True)]):
        pt = company._get_engine_refurbish_picking_type()
        if not pt:
            continue
        vals = {}
        for fname in _FIELDS:
            if not pt[fname] and company[fname]:
                vals[fname] = company[fname].id
        if vals:
            pt.write(vals)
            _logger.info(
                "[38.22.9] PT « Reconditionnement » #%s : emplacements seedés %s.",
                pt.id, list(vals),
            )
