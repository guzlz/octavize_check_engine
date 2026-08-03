"""v19.0.38.172.0 (généralisé) — Sous-OF de rectification UNIFORMES.

Extension de la migration 3B-core (19.0.38.165.0) qui avait sorti la CULASSE de
l'inline carrier. On généralise désormais à TOUT sous-ensemble rectifiable :

  - le carrier ne porte PLUS AUCUNE op rectif (que Démontage → Sablage →
    Montage final). Avant 38.165 il portait culasse + bloc + vilo ; 38.165 a
    purgé la culasse ; ici on purge les rectif BLOC / VILO résiduelles ;
  - les sous-OF de sous-ensemble font RECT → ASSY (PAS de Sablage — décision A
    Augustin : sablage fait une fois au carrier). On purge donc le Sablage
    seedé sur les BOM de SOUS-ENSEMBLE (branche `sub_mode`).

Backfill des bases EXISTANTES (staging) :

  1. ROUTING BOM (engine.bom.operation) :
     a. purge des op rectif (TOUS modes : bloc / vilo ; la culasse l'a déjà été
        en 38.165) seedées sur les BOM MOTEUR RACINE (kit_product porteur d'un
        engine_rectif_mode ; BOM dont le produit porté N'A PAS de mode = moteur).
     b. purge des op SABLAGE seedées sur les BOM de SOUS-ENSEMBLE (BOM dont le
        produit porté A un engine_rectif_mode : culasse 59/60, et — après bascule
        data — bloc / vilo). Le carrier garde son Sablage (intact).

  2. OPÉRATIONS OF (engine.refurbish.operation) : sur les OF CARRIER actifs
     (sans parent) non démarrés, retire les ops rectif bloc/vilo encore
     `ready`/`pending` (préserve `done`/`progress`/`cancel` — défensif : on ne
     casse pas un OF en cours de rectif inline). Les sous-OF seront tirés au
     prochain Go (orchestrateur). NB : la culasse a déjà été retirée en 38.165 ;
     ici on cible bloc/vilo (et la culasse par sécurité, idempotent).

RÉTRO-COMPAT : tant que bloc/vilo sont des kits `phantom` (bascule data
ultérieure via MCP), aucune op rectif bloc/vilo n'existe sur le routing carrier
(elles n'ont jamais été seedées avant 38.165 ? non — elles l'ÉTAIENT : la
boucle carrier gardait bloc/vilo). Cette migration les retire donc bien. Les
sous-OF, eux, ne sont créés que pour des sous-ensembles NORMAL+série → bloc/vilo
phantom n'en génèrent pas → comportement runtime inchangé jusqu'à la bascule.

Idempotent (re-run = plus rien à purger) + défensif (try/except log).

Aucune vue ne référence un champ retiré (on ne supprime aucun champ) → pas de
pre-migrate de vue stale nécessaire.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def _bom_is_subassembly(bom):
    """BOM de SOUS-ENSEMBLE = son produit porté a un engine_rectif_mode (culasse /
    bloc / vilo). BOM moteur racine = produit sans mode."""
    return bool(
        bom.product_id
        and bom.product_id.product_tmpl_id.engine_rectif_mode
    )


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    BomOp = env["engine.bom.operation"]

    # 1.a Routing BOM : purge des op rectif (TOUS modes) seedées sur les BOM
    # MOTEUR RACINE (produit porté SANS engine_rectif_mode = moteur, pas un
    # sous-ensemble). Le carrier ne porte plus aucune rectif. La culasse a déjà
    # été purgée en 38.165 (re-run idempotent : il ne reste que bloc/vilo).
    purged_carrier_rectif = 0
    try:
        candidates = BomOp.search([("operation_type", "=", "rectif")])
        to_drop = candidates.filtered(
            lambda o: not _bom_is_subassembly(o.bom_id)
            and o.kit_product_id
            and o.kit_product_id.product_tmpl_id.engine_rectif_mode
        )
        purged_carrier_rectif = len(to_drop)
        if to_drop:
            to_drop.unlink()
    except Exception:  # noqa: BLE001
        _logger.exception(
            "[38.172] Purge des op rectif bloc/vilo sur le routing BOM carrier "
            "échouée — ignorée (non bloquant)."
        )
    _logger.info(
        "[38.172] Routing BOM : %s op(s) rectif carrier (bloc/vilo) purgée(s).",
        purged_carrier_rectif,
    )

    # 1.b Routing BOM : purge des op SABLAGE seedées sur les BOM de SOUS-ENSEMBLE
    # (produit porté AVEC engine_rectif_mode). Les sous-OF font RECT → ASSY sans
    # sablage (décision A). Le sablage carrier (BOM moteur racine) est PRÉSERVÉ.
    purged_sub_sablage = 0
    try:
        sablage_ops = BomOp.search([("operation_type", "=", "sablage")])
        to_drop = sablage_ops.filtered(
            lambda o: _bom_is_subassembly(o.bom_id)
        )
        purged_sub_sablage = len(to_drop)
        if to_drop:
            to_drop.unlink()
    except Exception:  # noqa: BLE001
        _logger.exception(
            "[38.172] Purge du Sablage sur les BOM de sous-ensemble échouée "
            "— ignorée (non bloquant)."
        )
    _logger.info(
        "[38.172] Routing BOM : %s op(s) Sablage sous-ensemble purgée(s).",
        purged_sub_sablage,
    )

    # 2. Opérations OF : retire les ops rectif bloc/vilo (+ culasse par sécurité)
    # ready/pending des OF CARRIER actifs non démarrés (préserve done/progress/
    # cancel).
    RefurbOp = env["engine.refurbish.operation"]
    purged_of_ops = 0
    try:
        of_ops = RefurbOp.search([
            ("operation_type", "=", "rectif"),
            ("subassembly", "in", ("bloc", "vilebrequin", "culasse")),
            ("state", "in", ("ready", "pending")),
            ("refurbish_order_id.parent_refurbish_order_id", "=", False),
            ("refurbish_order_id.state", "in",
             ("draft", "confirmed", "in_progress")),
        ])
        purged_of_ops = len(of_ops)
        if of_ops:
            orders = of_ops.refurbish_order_id
            of_ops.unlink()
            # Resync des états (un successeur peut devenir démarrable).
            orders.operation_ids._engine_refresh_ready_states()
    except Exception:  # noqa: BLE001
        _logger.exception(
            "[38.172] Purge des op rectif inline sur les OF actifs échouée "
            "— ignorée (non bloquant)."
        )
    _logger.info(
        "[38.172] OF actifs : %s op(s) rectif inline retirée(s).",
        purged_of_ops,
    )

    # 3. Sous-OF actifs existants (créés sous 38.165 = culasse) : retire le
    # Sablage encore ready/pending de leur routing (les sous-OF font désormais
    # RECT → ASSY). Préserve done/progress/cancel.
    purged_sub_of_sablage = 0
    try:
        sub_sablage = RefurbOp.search([
            ("operation_type", "=", "sablage"),
            ("state", "in", ("ready", "pending")),
            ("refurbish_order_id.parent_refurbish_order_id", "!=", False),
            ("refurbish_order_id.state", "in",
             ("draft", "confirmed", "in_progress")),
        ])
        purged_sub_of_sablage = len(sub_sablage)
        if sub_sablage:
            orders = sub_sablage.refurbish_order_id
            sub_sablage.unlink()
            orders.operation_ids._engine_refresh_ready_states()
    except Exception:  # noqa: BLE001
        _logger.exception(
            "[38.172] Purge du Sablage sur les sous-OF actifs échouée "
            "— ignorée (non bloquant)."
        )
    _logger.info(
        "[38.172] Sous-OF actifs : %s op(s) Sablage retirée(s).",
        purged_sub_of_sablage,
    )
