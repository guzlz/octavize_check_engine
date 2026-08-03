# -*- coding: utf-8 -*-
"""v19.0.37.2.0 (2026-06-02) — Inc 1 refonte page blanche : emplacements cibles.

Matérialise les 2 nouveaux emplacements ancres du modèle « stock immobile » :
  - Atelier (zone unique) : CHKEN/Stock/Atelier — où le chariot reste immobile
    tout le cycle (démontage/sablage/rectif/assemblage). Source de vérité cible
    `res.company.engine_location_atelier_id`.
  - Rebut (transfert magasinier) : CHKEN/Stock/Rebut — destination du transfert
    de scrap validé magasinier (Inc 4). `res.company.engine_location_rebut_id`.

Idempotent (délègue aux getters _get_engine_atelier_location /
_get_engine_rebut_location qui font search-or-create + cache company field).

AUDIT (log only, PAS d'archivage ici) : les emplacements de travail cosmétiques
(Zone Rectification, CHARIOTS, Zone Fabrication, Démontage, Sablage) seront
absorbés par Atelier au moment du drop des band-aids chariot (Inc 5), après
validation E2E. On les logue ici pour traçabilité.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

# Emplacements de travail destinés à converger vers Atelier (Inc 5).
_LEGACY_WORKSHOP_FIELDS = (
    "engine_location_disassembly_bench_id",
    "engine_location_sandblasting_id",
    "engine_location_rectification_id",
    "engine_location_assembly_bench_id",
)


def _get_env(cr):
    return api.Environment(cr, SUPERUSER_ID, {})


def migrate(cr, version):
    if not version:
        return
    env = _get_env(cr)
    companies = env["res.company"].search([("engine_workshop_enabled", "=", True)])
    if not companies:
        _logger.warning("[v37.2.0 migration] Aucune company engine → skip.")
        return
    for company in companies:
        atelier = company._get_engine_atelier_location()
        rebut = company._get_engine_rebut_location()
        _logger.info(
            "[v37.2.0] Company %s : Atelier=%s (id=%s) | Rebut=%s (id=%s)",
            company.name,
            atelier.complete_name if atelier else "—", atelier.id if atelier else 0,
            rebut.complete_name if rebut else "—", rebut.id if rebut else 0,
        )
        # Audit (log) des emplacements de travail à absorber par Atelier (Inc 5).
        for fname in _LEGACY_WORKSHOP_FIELDS:
            loc = getattr(company, fname)
            if loc:
                _logger.info(
                    "[v37.2.0 audit] %s → %s (id=%s) [convergera vers Atelier Inc 5]",
                    fname, loc.complete_name, loc.id,
                )
    _logger.info("[v37.2.0 migration] Terminé (Atelier + Rebut ancrés).")
