# Part of Octavize CHECK ENGINE.
"""v19.0.38.83.0 — Arbre pièces = sous-systèmes physiques (vision mécanicien).

Fusionne les 2 faux parents « Sous-ensembles » + « Consommables » en un seul
« Pièces » (la distribution n'est pas un consommable ; les kits, qui le sont
souvent, restent un type à part). Les familles (Bloc / Culasses / Distribution /
Pompes / Joints / Visserie / Accessoires) passent sous « Pièces » au chargement
du XML. Le rôle catalogue `sous_ensemble`/`consommable` est remplacé par `piece`.

⚠ PRE-migrate (avant rechargement XML + nettoyage Odoo qui sinon déclencherait le
garde-fou unlink sur les 2 parents retirés du XML).
"""
OBSOLETE = ("category_engine_subassemblies", "category_engine_consumables")


def migrate(cr, version):
    # Valeurs de rôle retirées de l'enum → NULL. Le recompute de
    # effective_engine_role / engine_catalog_role les repassera à 'piece' quand
    # le XML reparente les familles sous « Pièces ».
    cr.execute(
        "UPDATE product_category SET engine_role = NULL "
        "WHERE engine_role IN ('sous_ensemble', 'consommable')"
    )
    cr.execute(
        "UPDATE product_category SET effective_engine_role = NULL "
        "WHERE effective_engine_role IN ('sous_ensemble', 'consommable')"
    )
    cr.execute(
        "UPDATE product_template SET engine_catalog_role = NULL "
        "WHERE engine_catalog_role IN ('sous_ensemble', 'consommable')"
    )

    cr.execute(
        "SELECT res_id FROM ir_model_data "
        "WHERE module = 'octavize_check_engine' AND model = 'product.category' "
        "AND name IN %s",
        (OBSOLETE,),
    )
    ids = [r[0] for r in cr.fetchall()]
    if not ids:
        return

    cr.execute(
        "SELECT res_id FROM ir_model_data "
        "WHERE module = 'product' AND name = 'product_category_goods'"
    )
    row = cr.fetchone()
    if row:
        # Familles → « Matériel » temporairement ; le XML les reparente sous Pièces.
        cr.execute(
            "UPDATE product_category SET parent_id = %s WHERE parent_id = ANY(%s)",
            (row[0], ids),
        )

    cr.execute(
        "DELETE FROM ir_model_data "
        "WHERE module = 'octavize_check_engine' AND model = 'product.category' "
        "AND name IN %s",
        (OBSOLETE,),
    )
    cr.execute("DELETE FROM product_category WHERE id = ANY(%s)", (ids,))
