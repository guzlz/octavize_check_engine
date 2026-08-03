# -*- coding: utf-8 -*-
"""v19.0.36.4.0 (2026-05-29) — Sprint 3 FAB-ES-5 : seed réassort moteur EVO2.

Le modèle engine.motor.replenishment + sa vue + son menu existent déjà
(Sprint 0). Ici on seed la stratégie initiale pour le moteur de référence
M97.01 EVO 2 (variante product.product, template "Moteur M97.01"), pour que
le dashboard constructibilité (FAB-ES-7, Sprint 6) ait une donnée à lire.

Seed minimal/réversible : 1 record alert_only seuil=1 par company engine.
Idempotent (skip si déjà présent). Variante localisée par nom de template
(pas de default_code stable sur la variante EVO 2). Détection company via
engine_workshop_enabled.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID

    env = api.Environment(cr, SUPERUSER_ID, {})
    companies = env["res.company"].search([("engine_workshop_enabled", "=", True)])
    if not companies:
        return

    Repl = env["engine.motor.replenishment"]
    Product = env["product.product"].with_context(active_test=False)
    done = 0
    for company in companies:
        # Variante moteur M97.01 EVO 2 : template "Moteur M97.01", variante
        # dont le display_name contient "EVO 2".
        variants = Product.search([
            ("product_tmpl_id.name", "=", "Moteur M97.01"),
            ("company_id", "in", [company.id, False]),
        ])
        evo2 = variants.filtered(
            lambda p: "evo 2" in (p.display_name or "").lower()
        )[:1]
        if not evo2:
            _logger.info(
                "[FAB-ES-5] company %s : variante M97.01 EVO 2 introuvable — skip.",
                company.name,
            )
            continue
        exists = Repl.search([
            ("engine_variant_id", "=", evo2.id),
            ("company_id", "=", company.id),
        ], limit=1)
        if exists:
            continue
        Repl.create({
            "engine_variant_id": evo2.id,
            "threshold_qty": 1,
            "strategy": "alert_only",
            "company_id": company.id,
        })
        done += 1
        _logger.info(
            "[FAB-ES-5] company %s : réassort moteur seedé pour %s (seuil 1, "
            "alert_only).", company.name, evo2.display_name,
        )
    _logger.info("[FAB-ES-5] terminé — %s record(s) créé(s).", done)
