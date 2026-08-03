"""v19.0.38.218.0 (B2 — fusion 1-op) — l'op rectif d'un sous-ensemble assemblable
(culasse/bloc/vilo) n'est plus optionnelle : elle ASSEMBLE le sous-ensemble à son
finish, donc elle doit toujours tourner (même en all-keep). Avant, bloc/vilo étaient
optionnels → annulés quand rien à rectifier → sous-ensemble jamais matérialisé.

On répare l'existant :
1. Routing (engine.bom.operation) : recompute is_optional (les rectif de
   sous-ensemble passent à non-optionnel).
2. Sous-OF actifs (engine.refurbish.operation) : les rectif de sous-ensemble
   passées is_optional=True → False ; celles ANNULÉES par erreur (all-keep) sont
   réactivées (state cancel → pending, puis refresh) pour qu'elles matérialisent.

Idempotent.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    # 1. Routing BOM : recompute is_optional (stored computed).
    tmpl_ops = env["engine.bom.operation"].search([
        ("operation_type", "=", "rectif"),
    ])
    if tmpl_ops:
        tmpl_ops._compute_is_optional()
        _logger.info(
            "[38.218] %s op(s) routing rectif : is_optional recalculé.",
            len(tmpl_ops),
        )

    # 2. Sous-OF actifs : rectif de sous-ensemble = non-optionnelle.
    RefOp = env["engine.refurbish.operation"]
    assemblable = RefOp.search([
        ("operation_type", "=", "rectif"),
        ("subassembly", "!=", False),
        ("refurbish_order_id.parent_refurbish_order_id", "!=", False),
        ("refurbish_order_id.state", "not in", ("done", "cancel")),
    ])
    assemblable.filtered(lambda o: o.is_optional).write({"is_optional": False})

    # Réactive les ops annulées par erreur (all-keep) pour qu'elles assemblent.
    wrongly_cancelled = assemblable.filtered(lambda o: o.state == "cancel")
    if wrongly_cancelled:
        wrongly_cancelled.write({"state": "pending"})
        # Resynchronise pending↔ready selon la gate réelle.
        wrongly_cancelled.refurbish_order_id.operation_ids\
            ._engine_refresh_ready_states()
        _logger.info(
            "[38.218] %s op(s) rectif sous-ensemble réactivée(s) "
            "(annulées par erreur, all-keep).", len(wrongly_cancelled),
        )
