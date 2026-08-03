"""v19.0.38.18.0 — Réorg navbar par besoin métier.

Retrait des 3 menus top-level scaffolding ajoutés pendant le build v38, re-logés
à leur foyer métier (déjà présents ailleurs dans l'arbre) :
  - menu_engine_refurbish_order  « Reconditionnement (INC-1) »  -> Magasin & Achats
    > Stock & opérations > « Ordres de reconditionnement » (menu_engine_magasin_mo)
  - menu_engine_workcenter       « Postes de travail »          -> Réglages > Atelier
    & process > « Postes de travail » (menu_engine_atelier_workcenters)
  - menu_engine_bom_recipe       « Nomenclatures »              -> Moteurs & pièces
    > « Nomenclatures (BOM) » (menu_engine_ref_bom)

Les <menuitem> sont retirés du XML (l'orphan-cleanup d'Odoo les supprime à
l'upgrade). Ce post-migrate est un FILET déterministe : suppression explicite par
xmlid pour garantir le résultat en un seul deploy. Idempotent (no-op si déjà gone).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    for xmlid in (
        "octavize_check_engine.menu_engine_refurbish_order",
        "octavize_check_engine.menu_engine_workcenter",
        "octavize_check_engine.menu_engine_bom_recipe",
    ):
        menu = env.ref(xmlid, raise_if_not_found=False)
        if menu:
            menu.unlink()
            _logger.info("[38.18.0] menu top-level scaffolding retiré : %s", xmlid)
