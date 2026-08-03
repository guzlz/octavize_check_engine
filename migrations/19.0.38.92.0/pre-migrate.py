"""v19.0.38.92.0 — Type d'étape porté par le POSTE + dérivation name/subassembly.

Simplification nomenclature (demande Augustin, anti-bruit) :
- `engine.workcenter.operation_type` (NOUVEAU) : la correspondance type↔poste vit
  désormais sur le poste (1 type = 1 poste = 1 emplacement), éditable admin. On
  backfill par code (DEM/SABL/RECT/ASSY) + reverse-map depuis les opérations BOM
  existantes pour les postes non standard — AVANT que le related stocké
  `engine_bom_operation.operation_type` ne recompute (sinon il lirait NULL).
- `engine.bom.operation.name` (calculé) + `.subassembly` (related) deviennent NON
  stockés → on droppe les colonnes. `name` était NOT NULL : sans ce drop, tout
  nouvel INSERT d'opération violerait la contrainte (l'ORM n'écrit plus la colonne).

Idempotent (IF EXISTS / IF NOT EXISTS, guards WHERE ... IS NULL).
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    # 1. Colonne operation_type sur le poste (créée ici pour pouvoir backfiller
    #    AVANT le recompute du related ; l'ORM la reprendra telle quelle).
    cr.execute(
        "ALTER TABLE engine_workcenter "
        "ADD COLUMN IF NOT EXISTS operation_type varchar"
    )
    # 1a. Backfill par code des postes standard.
    cr.execute(
        """
        UPDATE engine_workcenter SET operation_type = CASE code
            WHEN 'DEM'  THEN 'decompose'
            WHEN 'SABL' THEN 'sablage'
            WHEN 'RECT' THEN 'rectif'
            WHEN 'ASSY' THEN 'assembly'
        END
        WHERE operation_type IS NULL AND code IN ('DEM', 'SABL', 'RECT', 'ASSY')
        """
    )
    # 1b. Postes non standard : on reprend le type des opérations BOM existantes
    #     (filet : préserve le type des ops sur des postes hors convention).
    cr.execute(
        """
        UPDATE engine_workcenter wc
        SET operation_type = sub.ot
        FROM (
            SELECT DISTINCT ON (workcenter_id)
                   workcenter_id, operation_type AS ot
            FROM engine_bom_operation
            WHERE operation_type IS NOT NULL AND workcenter_id IS NOT NULL
            ORDER BY workcenter_id, id
        ) sub
        WHERE wc.id = sub.workcenter_id AND wc.operation_type IS NULL
        """
    )

    # 2. name (calculé) + subassembly (related) non stockés → drop colonnes.
    #    Sans drop de `name` (NOT NULL), les nouveaux INSERT d'opérations
    #    échoueraient (l'ORM ne fournit plus la valeur).
    cr.execute("ALTER TABLE engine_bom_operation DROP COLUMN IF EXISTS name")
    cr.execute("ALTER TABLE engine_bom_operation DROP COLUMN IF EXISTS subassembly")

    # 3. « Flux applicables » supprimés (1 BOM commune à tous les flux).
    for col in (
        "applicable_matching", "applicable_garantie", "applicable_es",
        "applicable_usinage", "applicable_magasin_batch",
    ):
        cr.execute(
            "ALTER TABLE engine_bom_operation DROP COLUMN IF EXISTS %s" % col
        )

    _logger.info(
        "[38.92] workcenter.operation_type backfillé ; colonnes "
        "engine_bom_operation.name/subassembly/applicable_* droppées."
    )
