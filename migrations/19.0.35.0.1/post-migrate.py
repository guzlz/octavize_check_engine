"""v19.0.35.0.1 (Augustin 2026-05-26) — Fix sémantique always_replace post-sablage.

En v19.0.34.0.16, une branche du compute `engine_unified_status` faisait passer
les quants `always_replace=True` sans lot, sur chariot matching du dossier, à
`engine_unified_status='new'` dès que le WO Sablage était `done`. Raccourci
faux : selon la sémantique métier (Augustin 2026-05-26), `always_replace=True`
sur la BOM signifie uniquement "pièce non contrôlée, verdict implicite
remplacer", et toutes ces pièces doivent partir au scrap auto au finish WO
Sablage. Les pièces neuves de remplacement sont posées plus tard, uniquement
par le wizard prépa assemblage (phase 8).

Conséquence du bug v34.0.16 : au moment où `_engine_scrap_replace_lots_at_finish`
s'exécutait dans `button_finish` du WO Sablage, `super().button_finish()` avait
déjà fait passer le WO en state='done'. Le compute basculait donc les quants
always_replace sans lot à 'new' AVANT le scrap. Le filtre du scrap (qui ne
prend que les 'to_replace') les ratait. Résultat : ces pièces restaient sur
le chariot matching, affichées "Neuf", alors qu'elles auraient dû être
scrapées.

Cette migration :
1. Recompute `engine_unified_status` sur les quants concernés pour les
   refléter correctement (passage 'new' → 'to_replace').
2. Pour chaque dossier MATCHING/GARANTIE de la company CHKEN dont le WO
   Sablage est `done`, relance `_engine_scrap_replace_lots_at_finish()` pour
   rattraper les pièces oubliées par le bug.

Idempotent : si le scrap a déjà été fait correctement, le filtre interne
de _engine_scrap_replace_lots_at_finish (quants quantity>0 ET status
to_replace) skip silencieusement.
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = _get_env(cr)

    chken_co = env["res.company"].search([("name", "=", "CHKEN")], limit=1)
    if not chken_co:
        _logger.info("[v35.0.1 migration] Pas de company CHKEN → skip.")
        return

    # 1. Recompute engine_unified_status sur les quants des chariots
    #    matching du dossier (where the v34.0.16 branch lived).
    quants = env["stock.quant"].search([
        ("company_id", "=", chken_co.id),
        ("package_id", "!=", False),
        ("package_id.dossier_id", "!=", False),
        ("package_id.chariot_type", "=", "matching"),
        ("quantity", ">", 0),
    ])
    if quants:
        env.add_to_compute(
            env["stock.quant"]._fields["engine_unified_status"],
            quants,
        )
        env["stock.quant"].recompute()
        _logger.info(
            "[v35.0.1 migration] Recompute engine_unified_status sur %s quants "
            "(chariots matching CHKEN).",
            len(quants),
        )

    # 2. Relance scrap auto pour les WO Sablage déjà done sur dossiers
    #    MATCHING/GARANTIE actifs. Filtre interne idempotent.
    productions = env["mrp.production"].search([
        ("company_id", "=", chken_co.id),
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
                        "[v35.0.1 migration] Scrap rattrapage WO %s "
                        "(dossier %s) exécuté.",
                        wo.display_name, production.dossier_id.ref,
                    )
            except Exception:  # noqa: BLE001
                _logger.exception(
                    "[v35.0.1 migration] Échec rattrapage scrap WO %s",
                    wo.display_name,
                )

    _logger.info(
        "[v35.0.1 migration] Rattrapage scrap terminé : %s WO Sablage relancés.",
        rescued_total,
    )


def _get_env(cr):
    from odoo.api import Environment
    from odoo import SUPERUSER_ID

    return Environment(cr, SUPERUSER_ID, {})
