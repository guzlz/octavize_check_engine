"""v19.0.36.40.0 (2026-05-29) — Sprint 8 FIX : re-cible engine.report.color sur la company atelier.

BUG trouvé en exerçant un dossier réel (MATCHING/97.01/2026/0156, company 3) :
`report_color_hex` retournait "#000000" (noir fallback) au lieu de "#E67E22"
(Matching orange). Cause : le data XML `engine_report_color_data.xml` ne pose
pas de company_id (commentaire « résolu dynamiquement en post-migrate ») MAIS
ce post-migrate n'avait JAMAIS été écrit → les 4 records ont été créés avec
`company_id = self.env.company` = company 1 (Flat Experts, company admin par
défaut), alors que la company atelier réelle est company 3 (CHECK ENGINE,
engine_workshop_enabled=True). `_hex_for_type` cherche company_id in
(engine_company, False) → ne trouve rien pour les dossiers CHKEN → noir.

Les modèles config frères (engine.warranty.coverage, engine.es.dispatch.policy)
sont bien sur la company atelier — report.color était le seul outlier.

FIX idempotent : re-cible toute engine.report.color hors company atelier vers la
company atelier (write-if-different). Gère la contrainte unique(type_OF,
company_id) : si la cible a déjà une couleur pour ce type_OF, on archive le
doublon mal placé au lieu de le déplacer (évite le crash de contrainte).

Détection company via engine_workshop_enabled (jamais name). Aucun risque boot
(write data only). Réversible.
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
    # Cas mono-atelier (CHKEN) : 1 seule engine company. Si multi, on cible la
    # première (les couleurs sont per-company, le seed initial est mono).
    target = engine_companies[0]
    Color = env["engine.report.color"].with_context(active_test=False)
    misplaced = Color.search([("company_id", "not in", engine_companies.ids)])
    moved = archived = 0
    for rec in misplaced:
        exists = Color.search([
            ("type_OF", "=", rec.type_OF),
            ("company_id", "=", target.id),
            ("id", "!=", rec.id),
        ], limit=1)
        if exists:
            # La cible a déjà une couleur pour ce type_OF → on archive le doublon
            # mal placé (ne pas violer unique(type_OF, company_id)).
            rec.active = False
            archived += 1
            _logger.info(
                "[S8-FIX] report.color %s (type %s) doublon sur company %s → "
                "archivé (cible %s a déjà une couleur).",
                rec.id, rec.type_OF, rec.company_id.id, target.id,
            )
        else:
            rec.company_id = target.id
            moved += 1
            _logger.info(
                "[S8-FIX] report.color %s (type %s) recible company %s → %s.",
                rec.id, rec.type_OF, rec.company_id.id, target.id,
            )
    _logger.info(
        "[S8-FIX] terminé — %s recible(s), %s archivé(s), cible=%s.",
        moved, archived, target.id,
    )
    return True
