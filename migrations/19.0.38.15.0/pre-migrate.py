"""v19.0.38.15.0 (drop mrp — cluster XML) — bascule du dernier FK workcenter.

engine.usinage.process.config.line.rectif_workcenter_id passe de mrp.workcenter
à engine.workcenter. Aucune valeur ne mappe (les ids mrp.workcenter ≠ engine) :
on droppe l'ancienne contrainte FK puis NULL (config USINAGE reconstruite en F).
"""


def _col(cr, table, column):
    cr.execute(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name = %s AND column_name = %s",
        (table, column),
    )
    return bool(cr.fetchone())


def migrate(cr, version):
    table, col = "engine_usinage_process_config_line", "rectif_workcenter_id"
    if not _col(cr, table, col):
        return
    # required=True levé sur le champ -> droper le NOT NULL avant de NULLer.
    cr.execute('ALTER TABLE "%s" ALTER COLUMN "%s" DROP NOT NULL' % (table, col))
    cr.execute(
        'ALTER TABLE "%s" DROP CONSTRAINT IF EXISTS "%s_%s_fkey"'
        % (table, table, col)
    )
    cr.execute('UPDATE "%s" SET "%s" = NULL' % (table, col))
