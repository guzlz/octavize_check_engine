"""v19.0.38.14.0 (drop mrp — cluster production/workorder) — bascule
mrp.production / mrp.workorder -> engine.refurbish.order / engine.refurbish.operation.

Les FK M2o re-pointées n'ont AUCUN mapping mrp -> refurbish (les OF refurbish sont
neufs, pas migrés depuis mrp.production). On droppe l'ancienne contrainte FK (vers
mrp_production / mrp_workorder) puis on NULL la colonne ; Odoo recrée la FK vers
engine_refurbish_order / engine_refurbish_operation au rebuild du registre. Le lien
CQ <-> OF refurbish vit déjà sur engine_refurbish_order_id (posé par le flux
refurbish) ; production_id/workorder_id legacy deviennent inutilisés (NULL).
"""


def _col(cr, table, column):
    cr.execute(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name = %s AND column_name = %s",
        (table, column),
    )
    return bool(cr.fetchone())


# Colonnes M2o re-pointées mrp.production/workorder -> engine.refurbish.*.
_FK = (
    ("engine_control_session", "production_id"),
    ("engine_control_session", "workorder_id"),
    ("sale_order", "pre_of_id"),
    ("engine_dossier_piece", "production_id"),
    ("engine_stock_picking", "workorder_id"),
)


def migrate(cr, version):
    for table, col in _FK:
        if not _col(cr, table, col):
            continue
        cr.execute(
            'ALTER TABLE "%s" DROP CONSTRAINT IF EXISTS "%s_%s_fkey"'
            % (table, table, col)
        )
        cr.execute('UPDATE "%s" SET "%s" = NULL' % (table, col))
