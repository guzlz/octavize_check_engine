# Part of Octavize CHECK ENGINE.
"""v19.0.38.82.0 — Dégraissage de l'arbre catégories (retour Augustin : trop de
détail = bruit en config/analyse).

Supprime 29 catégories quasi-vides / mortes :
- 18 « Diagnostic (référentiel) » + sous-catégories : référentiel d'un modèle
  DROPPÉ (engine.diagnostic.item / engine.checklist.line n'existent plus) → mort.
- 5 sous-familles moteur (ME/M9/MA/M4/G9) : vides, Porsche-spécifiques.
- 6 sous-catégories de kits : ~7 produits kit au total → à plat sous « Kits ».

⚠ PRE-migrate (avant rechargement XML + nettoyage Odoo qui sinon déclencherait le
garde-fou unlink). Les produits éventuels sont rabattus sur le 1ᵉʳ ancêtre
survivant (via parent_path) avant suppression (FK product_template.categ_id =
RESTRICT).
"""
DROP = (
    # Diagnostic (référentiel) + sous-catégories
    "category_engine_diagnostic",
    "cat_diag_head_valve_cover", "cat_diag_head_pressure_test",
    "cat_diag_head_cam_intake", "cat_diag_head_cam_exhaust",
    "cat_diag_head_cam_line", "cat_diag_head_variocam",
    "cat_diag_head_solenoid", "cat_diag_head_tappet_carrier",
    "cat_diag_head_shims", "cat_diag_head_bolts", "cat_diag_head_hyd_tappet",
    "cat_diag_block_shaft_line", "cat_diag_block_water_pump",
    "cat_diag_block_oil_pump_main", "cat_diag_block_oil_air_pump",
    "cat_diag_block_ims", "cat_diag_block_crank_pulley",
    # Sous-familles moteur (vides)
    "category_engine_motor_me", "category_engine_motor_m9",
    "category_engine_motor_ma", "category_engine_motor_m4",
    "category_engine_motor_g9",
    # Sous-catégories de kits (kits à plat)
    "category_engine_joint_kit", "category_engine_distribution_kit",
    "category_engine_pieces_principales_kit", "category_engine_consumables_kit",
    "category_engine_fastenings_kit", "category_engine_obturation_kit",
)


def migrate(cr, version):
    cr.execute(
        "SELECT res_id FROM ir_model_data "
        "WHERE module = 'octavize_check_engine' AND model = 'product.category' "
        "AND name IN %s",
        (DROP,),
    )
    ids = [r[0] for r in cr.fetchall()]
    if not ids:
        return
    drop_set = set(ids)

    cr.execute(
        "SELECT res_id FROM ir_model_data "
        "WHERE module = 'product' AND name = 'product_category_goods'"
    )
    row = cr.fetchone()
    goods_id = row[0] if row else None

    # Rabat produits + sous-catégories sur le 1ᵉʳ ancêtre survivant.
    cr.execute("SELECT id, parent_path FROM product_category WHERE id = ANY(%s)", (ids,))
    for cat_id, ppath in cr.fetchall():
        ancestors = [int(x) for x in (ppath or "").strip("/").split("/") if x]
        target = next((a for a in reversed(ancestors[:-1]) if a not in drop_set), None)
        if target is None:
            target = goods_id
        if target:
            cr.execute(
                "UPDATE product_template SET categ_id = %s WHERE categ_id = %s",
                (target, cat_id),
            )
            cr.execute(
                "UPDATE product_category SET parent_id = %s WHERE parent_id = %s",
                (target, cat_id),
            )

    cr.execute(
        "DELETE FROM ir_model_data "
        "WHERE module = 'octavize_check_engine' AND model = 'product.category' "
        "AND name IN %s",
        (DROP,),
    )
    cr.execute("DELETE FROM product_category WHERE id = ANY(%s)", (ids,))
