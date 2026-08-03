# -*- coding: utf-8 -*-
"""v19.0.37.0.0 (2026-06-01) — Migration de rupture : retour TRUE single-OF.

Réversion data du multi-OF côté BOM : les sous-kits Bloc / Culasse B1 / Culasse
B2, passés `normal` par Sprint 0 / v43 (pour être PRODUITS comme kits dans le
multi-OF), redeviennent `phantom`. En single-OF la rectif est in-place (pas de
kit produit) : la BOM racine doit exploser jusqu'aux FEUILLES, que la MO carrier
consomme directement depuis le chariot. Sans ce flip, `bom.explode` s'arrête au
kit → les feuilles ne sont pas dans les move_raw → `is_ready_for_assembly` ne
passe jamais (cf brief J4).

Kit Vilebrequin (BOM-VILEBREQUIN-V1-M97) + Short bloc (BOM-SB-M97.01) sont déjà
phantom (v43). Le routing de la BOM racine est déjà vide (v80) → action_confirm
génère les move_raw sans WO auto ; les WO sont créés depuis les steps sur le
carrier (cf engine.dossier._engine_create_carrier_workorders).

Tout idempotent : ré-exécutable sans doublon ni erreur.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

# Sous-kits à re-flipper normal → phantom (robuste aux IDs, scope company).
_SUBKIT_BOM_CODES = (
    "BOM-CULASSE-B1-M97.01",
    "BOM-CULASSE-B2-M97.01",
    "BOM-BLOC-M97",
)


def _get_env(cr):
    return api.Environment(cr, SUPERUSER_ID, {})


def migrate(cr, version):
    if not version:
        return
    env = _get_env(cr)
    companies = env["res.company"].search([("engine_workshop_enabled", "=", True)])
    if not companies:
        _logger.warning("[v37 migration] Aucune company engine → skip.")
        return
    manuf = env.ref("mrp.route_warehouse0_manufacture", raise_if_not_found=False)
    for company in companies:
        _logger.info("[v37] === Company %s ===", company.name)
        _flip_subkits_phantom(env, company, manuf)
    _logger.info("[v37 migration] Terminé (single-OF : sous-kits phantom).")


def _flip_subkits_phantom(env, company, manuf):
    Bom = env["mrp.bom"]
    for code in _SUBKIT_BOM_CODES:
        bom = Bom.search([
            ("company_id", "=", company.id), ("code", "=", code),
        ], limit=1)
        if not bom:
            _logger.warning("[v37] BOM sous-kit %s introuvable → skip.", code)
            continue
        if bom.type != "phantom":
            bom.type = "phantom"
            _logger.info("[v37] BOM %s : normal → phantom (single-OF).", bom.code)
        # Le kit n'est plus jamais produit comme tel → retirer la route
        # Manufacture des variantes du template (idempotent).
        if manuf:
            for variant in bom.product_tmpl_id.product_variant_ids:
                if manuf in variant.route_ids:
                    variant.route_ids = [(3, manuf.id)]
                    _logger.info(
                        "[v37] route Manufacture retirée de %s.",
                        variant.display_name,
                    )
