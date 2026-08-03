# Part of Octavize CHECK ENGINE.
"""v19.0.38.81.0 — Refonte arbre catégories par TYPE (marque = champ produit).

Supprime les 4 catégories marque/activité de l'éphémère arbre
« Activité/Marque/Famille » (2026-06-06→07), remplacées par un arbre par type
(Moteurs / Boîtes / Sous-ensembles / Consommables / Kits, sous « Matériel »).

⚠ En PRE-migrate (avant le rechargement du XML et le nettoyage Odoo) :
1. Odoo, en fin de chargement, supprime via unlink() ORM les enregistrements
   retirés du XML → ça déclencherait le garde-fou anti-suppression
   (product_category.py) et planterait l'upgrade. On les retire AVANT, en SQL.
2. On reparente d'abord les enfants de ces catégories sous « Matériel » pour que
   la cascade FK parent_id n'emporte pas les catégories conservées (le XML les
   reparentera ensuite sous les bons nœuds de type).
"""
OBSOLETE = (
    "category_engine_activity_motor",
    "category_engine_brand_porsche",
    "category_engine_activity_gearbox",
    "category_engine_brand_porsche_gearbox",
)


def migrate(cr, version):
    cr.execute(
        """
        SELECT res_id FROM ir_model_data
        WHERE module = 'octavize_check_engine'
          AND model = 'product.category'
          AND name IN %s
        """,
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
        # Enfants des catégories obsolètes → « Matériel » (anti-cascade FK).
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
