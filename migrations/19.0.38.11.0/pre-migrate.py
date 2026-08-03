"""v19.0.38.11.0 (drop mrp — étape D, cluster BOM) — bascule mrp.bom -> engine.bom.

Les FK bom_id / source_bom_id (Many2one mrp.bom sur engine.control.template /
.session / .template.section) sont re-mappées vers engine.bom via la colonne
ORPHELINE engine_bom.legacy_mrp_bom_id (le mapping de la migration INC-2b ;
le champ Python est retiré mais la colonne SQL persiste).

Les FK bom_line (mrp.bom.line) n'ont pas d'équivalent mappé (engine.bom.line a
été créé sans lien legacy ligne-à-ligne) → NULL. Le binding fin CQ ↔ bom_line
(matching des product_groups) sera reconstruit en F lors de la refonte des BOM
(Augustin). Le CQ valorisation tourne déjà en mode catch-all (engine.bom n'avait
pas d'explode) — aucune régression.

NULL/remap AVANT le rebuild du registre, sinon la recréation des contraintes FK
(désormais vers engine_bom) plante sur les anciens ids mrp.bom.
"""


def _col(cr, table, column):
    cr.execute(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name = %s AND column_name = %s",
        (table, column),
    )
    return bool(cr.fetchone())


# FK Many2one mrp.bom -> engine.bom : remap via legacy_mrp_bom_id puis NULL le reste.
_BOM_FK = (
    ("engine_control_template", "bom_id"),
    ("engine_control_session", "bom_id"),
    ("engine_control_template_section", "source_bom_id"),
)
# FK Many2one mrp.bom.line -> engine.bom.line : pas de mapping ligne -> NULL.
# (bom_line_id de la ligne CQ vit sur engine.control.line = table engine_control_line.)
_LINE_FK = (
    ("engine_control_line", "bom_line_id"),
    ("engine_control_template_section", "source_bom_line_id"),
    ("engine_control_template_product_group", "bom_line_id"),
)


def migrate(cr, version):
    has_legacy = _col(cr, "engine_bom", "legacy_mrp_bom_id")
    for table, col in _BOM_FK:
        if not _col(cr, table, col):
            continue
        # L'ancienne contrainte FK pointe encore vers mrp_bom : la droper AVANT
        # le remap (Odoo la recrée vers engine_bom au rebuild du registre).
        cr.execute(
            'ALTER TABLE "%s" DROP CONSTRAINT IF EXISTS "%s_%s_fkey"'
            % (table, table, col)
        )
        if has_legacy:
            cr.execute(
                'UPDATE "%s" t SET "%s" = eb.id FROM engine_bom eb '
                'WHERE eb.legacy_mrp_bom_id = t."%s"' % (table, col, col)
            )
        cr.execute(
            'UPDATE "%s" t SET "%s" = NULL WHERE t."%s" IS NOT NULL '
            'AND NOT EXISTS (SELECT 1 FROM engine_bom eb WHERE eb.id = t."%s")'
            % (table, col, col, col)
        )
    for table, col in _LINE_FK:
        if _col(cr, table, col):
            cr.execute('UPDATE "%s" SET "%s" = NULL' % (table, col))
