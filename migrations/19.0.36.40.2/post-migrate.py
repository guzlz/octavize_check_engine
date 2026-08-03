"""v19.0.36.40.2 (2026-05-30) — Sprint 2 FIX : engine.warranty.coverage sur la company atelier.

BUG (même classe que report.color v40.0) : les 14 règles de couverture M9 ont été
créées sur company 1 (Flat Experts = env.company au chargement du data XML) alors
que :
- les paliers `engine.warranty.tier` (Start/Drive/Power) qu'elles référencent sont
  sur company 3 (CHECK ENGINE) ;
- la company atelier (engine_workshop_enabled=True) est company 3.

Conséquence : un dossier GARANTIE de CHKEN, dont l'indicateur de couverture lit
`engine.warranty.coverage` filtré par company, ne voit AUCUNE règle (toutes sur
company 1). Le seed `engine_warranty_coverage_data.xml` (noupdate=1) ne pose pas
de company_id → ne se corrige pas tout seul.

FIX idempotent : re-cible les coverage hors company atelier vers la company
atelier. La company atelier a actuellement 0 coverage → aucun conflit sur la
contrainte unique(tier_id, category_op, category_piece_id, company_id). Garde
quand même le garde-fou archive-on-conflict au cas où (ré-exécution).

Détection company via engine_workshop_enabled (jamais name). Data-only, réversible,
aucun risque au boot.
"""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    engine_companies = env["res.company"].search(
        [("engine_workshop_enabled", "=", True)]
    )
    if not engine_companies:
        return
    target = engine_companies[0]
    Cov = env["engine.warranty.coverage"].with_context(active_test=False)
    misplaced = Cov.search([("company_id", "not in", engine_companies.ids)])
    moved = archived = 0
    for rec in misplaced:
        conflict = Cov.search([
            ("tier_id", "=", rec.tier_id.id),
            ("category_op", "=", rec.category_op),
            ("category_piece_id", "=", rec.category_piece_id.id),
            ("company_id", "=", target.id),
            ("id", "!=", rec.id),
        ], limit=1)
        if conflict:
            rec.active = False
            archived += 1
            _logger.info(
                "[S2-FIX-40.2] coverage %s (tier %s / %s) doublon sur company "
                "%s → archivé.", rec.id, rec.tier_id.id, rec.category_op,
                rec.company_id.id,
            )
        else:
            rec.company_id = target.id
            moved += 1
            _logger.info(
                "[S2-FIX-40.2] coverage %s (tier %s / %s) recible → company %s.",
                rec.id, rec.tier_id.id, rec.category_op, target.id,
            )
    _logger.info(
        "[S2-FIX-40.2] terminé — %s recible(s), %s archivé(s), cible company=%s.",
        moved, archived, target.id,
    )
    return True
