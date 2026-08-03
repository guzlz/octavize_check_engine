"""v19.0.38.165.0 (Inc 3B core) — La rectif/assemblage des CULASSES quitte
l'inline carrier pour des SOUS-OF dédiés (1 par culasse 386/387).

Backfill des bases EXISTANTES (staging) :

  1. ROUTING BOM (engine.bom.operation) : purge des opérations de rectif CULASSE
     seedées sur les BOM MOTEUR RACINE (kit_product engine_rectif_mode='culasse').
     Le carrier ne porte plus de rectif culasse (il garde bloc/vilo). On purge de
     façon CIBLÉE (pas de force-reseed global, qui re-numéroterait tout) ; le
     code seedera désormais sans culasse. Les BOM de SOUS-ENSEMBLE (culasse 59/60,
     branche `sub_mode` SABL→RECT→ASSY) ne sont PAS touchées : leur RECT porte le
     kit mais c'est le routing du sous-OF, conservé.

  2. OPÉRATIONS OF (engine.refurbish.operation) : sur les OF CARRIER actifs
     (sans parent) non démarrés, retire les ops rectif culasse encore
     `ready`/`pending` (préserve `done`/`progress`/`cancel` — défensif : on ne
     casse pas un OF en cours de rectif culasse inline). Les sous-OF culasse
     seront tirés au prochain Go (orchestrateur).

Idempotent (re-run = plus rien à purger) + défensif (try/except log).

Aucune vue ne référence un champ retiré (on ne supprime aucun champ) → pas de
pre-migrate de vue stale nécessaire.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def _is_culasse_kit(kit_product):
    return bool(
        kit_product
        and kit_product.product_tmpl_id.engine_rectif_mode == "culasse"
    )


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    # 1. Routing BOM : purge des op rectif culasse seedées sur les BOM MOTEUR
    # RACINE (le produit porté n'a PAS de engine_rectif_mode = c'est un moteur,
    # pas un sous-ensemble). On ne touche pas les BOM de sous-ensemble culasse.
    BomOp = env["engine.bom.operation"]
    purged_bom_ops = 0
    try:
        candidates = BomOp.search([("operation_type", "=", "rectif")])
        to_drop = candidates.filtered(
            lambda o: not (
                o.bom_id.product_id
                and o.bom_id.product_id.product_tmpl_id.engine_rectif_mode
            )
            and _is_culasse_kit(o.kit_product_id)
        )
        purged_bom_ops = len(to_drop)
        if to_drop:
            to_drop.unlink()
    except Exception:  # noqa: BLE001
        _logger.exception(
            "[38.165] Purge des op rectif culasse sur le routing BOM échouée "
            "— ignorée (non bloquant)."
        )
    _logger.info(
        "[38.165] Routing BOM : %s op(s) rectif culasse carrier purgée(s).",
        purged_bom_ops,
    )

    # 2. Opérations OF : retire les ops rectif culasse ready/pending des OF
    # CARRIER actifs non démarrés (préserve done/progress/cancel).
    RefurbOp = env["engine.refurbish.operation"]
    purged_of_ops = 0
    try:
        of_ops = RefurbOp.search([
            ("operation_type", "=", "rectif"),
            ("subassembly", "=", "culasse"),
            ("state", "in", ("ready", "pending")),
            ("refurbish_order_id.parent_refurbish_order_id", "=", False),
            ("refurbish_order_id.state", "in", ("draft", "confirmed", "in_progress")),
        ])
        purged_of_ops = len(of_ops)
        if of_ops:
            orders = of_ops.refurbish_order_id
            of_ops.unlink()
            # Resync des états (un successeur peut devenir démarrable).
            orders.operation_ids._engine_refresh_ready_states()
    except Exception:  # noqa: BLE001
        _logger.exception(
            "[38.165] Purge des op rectif culasse sur les OF actifs échouée "
            "— ignorée (non bloquant)."
        )
    _logger.info(
        "[38.165] OF actifs : %s op(s) rectif culasse inline retirée(s).",
        purged_of_ops,
    )
