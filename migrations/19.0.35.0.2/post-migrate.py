"""v19.0.35.0.2 (Augustin 2026-05-26) — Re-run du rattrapage v35.0.1.

La migration v35.0.1 utilisait `("name", "=", "CHKEN")` pour identifier la
company atelier. Or la company s'appelle "CHECK ENGINE" — le filtre ne
matchait jamais et la migration skipait silencieusement.

Cette migration rejoue le travail avec le bon filtre :
`engine_workshop_enabled=True` (helper _is_engine_company).

Contenu identique à v35.0.1 :
1. Recompute engine_unified_status sur les quants des chariots matching
   (pour rebasculer les pièces always_replace sans lot de 'new' à
   'to_replace' après le drop de la branche v34.0.16).
2. Relance le scrap auto pour les WO Sablage déjà done sur dossiers
   MATCHING/GARANTIE actifs (pour rattraper les pièces oubliées par le
   bug du compute).
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = _get_env(cr)

    engine_companies = env["res.company"].search([
        ("engine_workshop_enabled", "=", True),
    ])
    if not engine_companies:
        _logger.info(
            "[v35.0.2 migration] Pas de company avec engine_workshop_enabled "
            "→ skip.",
        )
        return

    # 1. Recompute engine_unified_status sur les quants des chariots matching.
    quants = env["stock.quant"].search([
        ("company_id", "in", engine_companies.ids),
        ("package_id", "!=", False),
        ("package_id.dossier_id", "!=", False),
        ("package_id.chariot_type", "=", "matching"),
        ("quantity", ">", 0),
    ])
    if quants:
        # Odoo 19 : pas de recordset.recompute(). On appelle directement la
        # méthode compute puis flush_recordset pour write en DB.
        quants.invalidate_recordset(["engine_unified_status"])
        quants._compute_engine_unified_status()
        quants.flush_recordset(["engine_unified_status"])
        _logger.info(
            "[v35.0.2 migration] Recompute engine_unified_status sur %s quants "
            "(chariots matching engine companies).",
            len(quants),
        )

    # 2. Relance scrap auto pour les WO Sablage done sur dossiers actifs.
    productions = env["mrp.production"].search([
        ("company_id", "in", engine_companies.ids),
        ("dossier_id", "!=", False),
        ("dossier_id.type_OF", "in", ("MATCHING", "GARANTIE")),
        ("state", "not in", ("done", "cancel")),
    ])
    rescued_total = 0
    for production in productions:
        sablage_wos = production.workorder_ids.filtered(
            lambda w: (
                w.state == "done"
                and w.operation_id
                and w.operation_id.engine_scrap_replace_lots_at_finish
            )
        )
        for wo in sablage_wos:
            try:
                result = wo._engine_scrap_replace_lots_at_finish()
                if result:
                    rescued_total += 1
                    _logger.info(
                        "[v35.0.2 migration] Scrap rattrapage WO %s "
                        "(dossier %s) exécuté.",
                        wo.display_name, production.dossier_id.ref,
                    )
            except Exception:  # noqa: BLE001
                _logger.exception(
                    "[v35.0.2 migration] Échec rattrapage scrap WO %s",
                    wo.display_name,
                )

    _logger.info(
        "[v35.0.2 migration] Rattrapage scrap terminé : %s WO Sablage relancés.",
        rescued_total,
    )


def _get_env(cr):
    from odoo.api import Environment
    from odoo import SUPERUSER_ID

    return Environment(cr, SUPERUSER_ID, {})
