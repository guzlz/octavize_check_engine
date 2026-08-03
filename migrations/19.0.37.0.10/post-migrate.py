# -*- coding: utf-8 -*-
"""v19.0.37.0.10 (2026-06-01) — RÉ-INVERSION du flip 37.0.0 : sous-kits NORMAL.

Design « sous-ensembles culasse/bloc en BOM NORMAL = produits à part entière,
re-produits au finish du WO rectif » (single-OF conservé : 1 MO carrier moteur).

Inverse EXACT de 19.0.37.0.0/_flip_subkits_phantom : les BOM des kits
  - BOM-CULASSE-B1-M97.01 (kit 386 / Banc 1)
  - BOM-CULASSE-B2-M97.01 (kit 387 / Banc 2)
  - BOM-BLOC-M97          (kit 954)
repassent `phantom` → `normal`, et la route Manufacture
(mrp.route_warehouse0_manufacture) est ré-ajoutée aux variantes produites
(386, 387, 954) pour que le BUILD-MO contenu du WO rectif puisse les fabriquer.

Conséquences directes (validées headless) :
  - root explode s'arrête aux kits → move_raw du carrier porte les KITS
    (386/387/954) comme lignes (+ les feuilles non-kit : vilo phantom, SB, root).
  - mrp.unbuild._engine_cascade_unbuild_subkits se ré-active TOUT SEUL (il skip
    les phantom, l.331 `child_bom.type != "normal"`) → ré-éclate chaque kit
    NORMAL en feuilles sur le chariot pour le CQ Valorisation.
  - au finish du WO rectif Culasse B1/B2/Bloc, mrp.workorder.
    _engine_produce_rectif_kit_to_chariot re-fabrique le kit dans le chariot.

Le Vilo (BOM-VILEBREQUIN-V1-M97, BOM 66) reste PHANTOM : il est traité in-place
(tag-only, réparé sur la feuille loose), pas produit comme kit.

Tout idempotent : ré-exécutable sans doublon ni erreur.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

# Sous-kits à re-flipper phantom → normal (robuste aux IDs, scope company).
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
        _logger.warning("[v37.0.10 migration] Aucune company engine → skip.")
        return
    manuf = env.ref("mrp.route_warehouse0_manufacture", raise_if_not_found=False)
    for company in companies:
        _logger.info("[v37.0.10] === Company %s ===", company.name)
        _flip_subkits_normal(env, company, manuf)
    _logger.info(
        "[v37.0.10 migration] Terminé (sous-kits culasse/bloc NORMAL + route "
        "Manufacture).",
    )


def _flip_subkits_normal(env, company, manuf):
    Bom = env["mrp.bom"]
    for code in _SUBKIT_BOM_CODES:
        bom = Bom.search([
            ("company_id", "=", company.id), ("code", "=", code),
        ], limit=1)
        if not bom:
            _logger.warning("[v37.0.10] BOM sous-kit %s introuvable → skip.", code)
            continue
        if bom.type != "normal":
            bom.type = "normal"
            _logger.info(
                "[v37.0.10] BOM %s : phantom → normal (kit produit).", bom.code,
            )
        # Le kit est de nouveau PRODUIT (build-MO contenu au finish rectif).
        # Tentative de ré-ajout de la route Manufacture aux variantes (idempotent).
        # NB : sur cette base la route « Fabriquer » n'est PAS product_selectable
        # (le domaine route_ids la filtre) → le write est silencieusement ignoré.
        # Ce n'est PAS bloquant : la build-MO du kit est créée EXPLICITEMENT avec
        # bom_id par mrp.workorder._engine_create_kit_build_mo (pas de procurement
        # via route). Le bloc est conservé au cas où la route deviendrait
        # product_selectable dans une config future.
        if manuf and manuf.product_selectable:
            for variant in bom.product_tmpl_id.product_variant_ids:
                if manuf not in variant.route_ids:
                    variant.route_ids = [(4, manuf.id)]
                    _logger.info(
                        "[v37.0.10] route Manufacture ajoutée à %s.",
                        variant.display_name,
                    )
