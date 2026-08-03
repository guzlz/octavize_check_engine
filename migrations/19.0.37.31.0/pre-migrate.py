# -*- coding: utf-8 -*-
"""v19.0.37.31.0 — Codification du nettoyage stock (refonte emplacements 2026-06-02).

PRE-migrate :
  1. Crée la colonne native `stock_location.scrap_location` si elle manque.
     Bug de schéma trouvé le 2026-06-02 sur staging : la colonne (champ stocké
     natif Odoo, utilisé par `stock.scrap._compute_scrap_location_id`) était
     absente → le scrap natif + toute lecture du champ plantaient (500).
  2. Re-pointe les xmlid d'anciennes zones atelier (Démontage / Sablage /
     Rectification / Assemblage / Moteurs-en-réparation / Expédition), qui ont
     été consolidées dans « Atelier » et supprimées sur staging, vers un
     emplacement EXISTANT. Sans ça, `data/engine_stock_data.xml` (noupdate=1)
     re-créerait ces zones à l'upgrade, et les `env.ref(...)` les référençant
     planteraient. Le re-pointage n'agit QUE si le record cible a disparu
     (donc no-op sur une base où ces zones existent encore — prod).
"""
import logging

_logger = logging.getLogger(__name__)

# Anciennes zones consolidées dans Atelier (zone unique, chariot immobile).
_REMAP_TO_ATELIER = (
    "location_moteurs_en_reparation",
    "location_banc_assemblage",
    "location_banc_demontage",
    "location_zone_rectification",
    "location_zone_sablage",
    "location_zone_valo_demontage",
)
# Ancienne zone d'expédition → stock moteurs reconditionnés.
_REMAP_TO_RECOND = ("location_zone_expedition",)


def migrate(cr, version):
    # 1. Colonne scrap_location (native, stockée) — recrée si manquante.
    cr.execute(
        "ALTER TABLE stock_location ADD COLUMN IF NOT EXISTS scrap_location boolean"
    )
    cr.execute(
        "UPDATE stock_location SET scrap_location = false WHERE scrap_location IS NULL"
    )

    from odoo import SUPERUSER_ID, api

    env = api.Environment(cr, SUPERUSER_ID, {})
    Location = env["stock.location"]
    IMD = env["ir.model.data"]

    # 2. Re-pointage des xmlid orphelins.
    companies = env["res.company"].search([])
    for company in companies:
        atelier = company.engine_location_atelier_id
        if not atelier:
            atelier = Location.search(
                [
                    ("company_id", "=", company.id),
                    ("usage", "=", "internal"),
                    ("name", "=", "Atelier"),
                ],
                limit=1,
            )
        recond = company.engine_location_reconditioned_id or atelier
        if not atelier:
            continue  # pas une company atelier

        def _remap(names, target):
            for nm in names:
                imd = IMD.search(
                    [
                        ("module", "=", "octavize_check_engine"),
                        ("name", "=", nm),
                    ],
                    limit=1,
                )
                if not imd:
                    continue
                loc = Location.browse(imd.res_id).exists()
                if not loc:
                    imd.res_id = target.id
                    _logger.info(
                        "[37.31.0] xmlid %s re-pointé vers %s (id=%s).",
                        nm, target.complete_name, target.id,
                    )

        _remap(_REMAP_TO_ATELIER, atelier)
        _remap(_REMAP_TO_RECOND, recond)
