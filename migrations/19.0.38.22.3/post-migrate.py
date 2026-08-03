"""v19.0.38.22.3 — drop des colonnes orphelines de engine.bom.

- workflow_type : doublon du conditionnement par opération (« Flux applicables »
  sur engine.bom.operation) ; le multi-BOM par flux est abandonné (une seule BOM
  moteur partagée). Champ retiré du modèle + du form au préalable.
- legacy_mrp_bom_id : ex-Many2one mrp.bom (drop mrp étape D) ; ne servait qu'au
  re-mapping FK bom_id de la pre-migrate 38.11.0, terminé. Le mrp_bom est droppé,
  donc plus aucune contrainte FK sur cette colonne.

Le post-migrate tourne APRÈS le chargement du modèle (sans ces champs) → Odoo ne
recrée pas les colonnes ; on les supprime ici. Idempotent (IF EXISTS).
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    for col in ("workflow_type", "legacy_mrp_bom_id"):
        cr.execute("ALTER TABLE engine_bom DROP COLUMN IF EXISTS %s" % col)
        _logger.info("[38.22.3] engine_bom.%s : colonne orpheline droppée.", col)
