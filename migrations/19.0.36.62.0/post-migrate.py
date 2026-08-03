# -*- coding: utf-8 -*-
"""v19.0.36.62.0 (2026-05-31) — Drop de 5 référentiels custom du Sprint 0,
remplacés par du natif ou purement inertes.

Décision Augustin 2026-05-31 : s'appuyer au maximum sur le natif Odoo, dégager
les modèles config custom qui doublonnent le natif ou ne sont jamais lus.

Méthode build → switch → drop : pour les deux doublons natif, on CONSTRUIT
d'abord l'équivalent natif (depuis les données custom lues en SQL brut, car les
classes Python sont déjà déchargées au post-migrate), puis on drop le custom.

Modèles droppés :
  - `engine.category` — jamais lu (le dispatch ES résout sur product.category).
  - `engine.brand` — jamais lu (_resolve_template filtre type_OF + série).
  - `engine.product.tracking.policy` — doublon de product.template.tracking natif
    (déjà peuplé v43) ; 0 lecteur runtime (label_printed jamais lu).
  - `engine.es.dispatch.policy` → bascule sur stock.putaway.rule natif
    (catégorie pièce → étagère magasin). Le verdict était inerte (même étagère
    keep/repair).
  - `engine.motor.replenishment` → bascule sur stock.warehouse.orderpoint natif
    (product_min_qty = seuil, trigger = stratégie).

Champs droppés : engine.es.dispatch.policy.engine_category_id (déjà mort),
engine.process.template.brand_ids (M2m morte).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def _table_exists(cr, table):
    cr.execute("SELECT to_regclass(%s)", (table,))
    return cr.fetchone()[0] is not None


def _build_putaway_from_dispatch(cr, env, company):
    """Crée des stock.putaway.rule natives depuis engine.es.dispatch.policy
    (lecture SQL brute : la classe Python est déjà déchargée). Règle = catégorie
    produit → étagère, posée sur le Magasin moteur. Dédupe (categ, dest)."""
    if not _table_exists(cr, "engine_es_dispatch_policy"):
        return
    magasin = company.engine_location_magasin_id
    if not magasin:
        _logger.warning("[62.0] putaway : engine_location_magasin_id absent "
                        "(company %s) — skip.", company.name)
        return
    cr.execute("""
        SELECT DISTINCT product_category_id, location_dest_id
          FROM engine_es_dispatch_policy
         WHERE company_id = %s
           AND product_category_id IS NOT NULL
           AND location_dest_id IS NOT NULL
    """, (company.id,))
    rows = cr.fetchall()
    Rule = env["stock.putaway.rule"]
    Location = env["stock.location"]
    n = 0
    for categ_id, dest_id in rows:
        dest = Location.browse(dest_id).exists()
        # L'étagère doit être sous le magasin pour que le putaway la renvoie.
        if not dest or magasin.id not in [int(x) for x in (dest.parent_path or "").split("/") if x]:
            _logger.warning("[62.0] putaway : dest %s hors Magasin moteur — skip.",
                            dest_id)
            continue
        exists = Rule.search([
            ("location_in_id", "=", magasin.id),
            ("category_id", "=", categ_id),
            ("location_out_id", "=", dest_id),
            ("company_id", "=", company.id),
        ], limit=1)
        if exists:
            continue
        Rule.create({
            "location_in_id": magasin.id,
            "category_id": categ_id,
            "location_out_id": dest_id,
            "company_id": company.id,
        })
        n += 1
    _logger.info("[62.0] %s stock.putaway.rule créée(s) depuis dispatch ES.", n)


def _build_orderpoints_from_replenishment(cr, env, company):
    """Crée des stock.warehouse.orderpoint natifs depuis
    engine.motor.replenishment (lecture SQL brute). Seuil → product_min_qty,
    strategy → trigger (auto_build → auto, sinon manual)."""
    if not _table_exists(cr, "engine_motor_replenishment"):
        return
    warehouse = env["stock.warehouse"].search([("company_id", "=", company.id)], limit=1)
    loc = company.engine_location_reconditioned_id or (
        warehouse.lot_stock_id if warehouse else env["stock.location"]
    )
    if not loc:
        _logger.warning("[62.0] orderpoint : aucune location (company %s) — skip.",
                        company.name)
        return
    cr.execute("""
        SELECT engine_variant_id, threshold_qty, strategy
          FROM engine_motor_replenishment
         WHERE company_id = %s AND engine_variant_id IS NOT NULL
    """, (company.id,))
    rows = cr.fetchall()
    Orderpoint = env["stock.warehouse.orderpoint"]
    n = 0
    for variant_id, threshold, strategy in rows:
        if not env["product.product"].browse(variant_id).exists():
            continue
        exists = Orderpoint.search([
            ("product_id", "=", variant_id),
            ("company_id", "=", company.id),
        ], limit=1)
        if exists:
            continue
        Orderpoint.create({
            "product_id": variant_id,
            "product_min_qty": threshold or 0,
            "product_max_qty": threshold or 0,
            "trigger": "auto" if strategy == "auto_build" else "manual",
            "location_id": loc.id,
            "company_id": company.id,
        })
        n += 1
    _logger.info("[62.0] %s stock.warehouse.orderpoint créé(s) depuis réassort "
                 "moteur.", n)


def _drop_field(cr, model, name):
    cr.execute(
        "DELETE FROM ir_model_fields WHERE model = %s AND name = %s",
        (model, name),
    )


def _force_drop_model(cr, env, model_name, table):
    """Drop propre d'un modèle custom dont la classe Python a déjà été retirée.

    ir.model.unlink() refuse de supprimer un modèle « base » (garde
    ir_model._unlink_if_manual + _prepare_update → "This column contains module
    data and cannot be removed!"). Le natif lève cette garde via le flag de
    contexte MODULE_UNINSTALL_FLAG = '_force_unlink' (cf ir_model.py:2431,
    account/chart_template.py:223). On l'utilise ici : l'unlink ORM nettoie alors
    la cascade complète (ir.model.fields / access / constraint / relation +
    vues/menus/actions + DROP TABLE). Fallback SQL si l'ir.model a déjà disparu.

    NB : on ne touche PAS à ir_model_fields.state (un champ 'manual' doit être
    nommé x_*, sinon la contrainte ir_model_fields_name_manual_field rejette).
    """
    model = env["ir.model"].with_context(_force_unlink=True).search(
        [("model", "=", model_name)], limit=1)
    if model:
        model.unlink()
        _logger.info("[62.0] modèle %s supprimé (ir.model + table).", model_name)
    else:
        cr.execute("DROP TABLE IF EXISTS %s CASCADE" % table)
        _logger.info("[62.0] table %s droppée (ir.model absent).", table)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    companies = env["res.company"].search([("engine_workshop_enabled", "=", True)])

    # 1. BUILD natif AVANT drop (lecture SQL des tables custom encore présentes).
    for company in companies:
        _build_putaway_from_dispatch(cr, env, company)
        _build_orderpoints_from_replenishment(cr, env, company)

    # 2. Drop des champs FK/M2m morts AVANT les modèles cibles.
    _drop_field(cr, "engine.es.dispatch.policy", "engine_category_id")
    cr.execute("""
        ALTER TABLE engine_es_dispatch_policy
        DROP COLUMN IF EXISTS engine_category_id
    """)
    _drop_field(cr, "engine.process.template", "brand_ids")
    cr.execute("DROP TABLE IF EXISTS engine_brand_engine_process_template_rel CASCADE")
    cr.execute("DROP TABLE IF EXISTS engine_process_template_engine_brand_rel CASCADE")

    # 3. Drop des modèles custom (cascade ir.model : fields, access, data, table).
    drops = (
        ("engine.category", "engine_category"),
        ("engine.brand", "engine_brand"),
        ("engine.product.tracking.policy", "engine_product_tracking_policy"),
        ("engine.es.dispatch.policy", "engine_es_dispatch_policy"),
        ("engine.motor.replenishment", "engine_motor_replenishment"),
    )
    for model_name, table in drops:
        _force_drop_model(cr, env, model_name, table)

    # 4. Drop des vue/action/menu liés (avant le cleanup XML, qui validerait
    #    sinon une vue pointant un modèle disparu).
    for xid in (
        "view_engine_category_list", "action_engine_category", "menu_engine_category",
        "view_engine_brand_list", "action_engine_brand", "menu_engine_brand",
        "view_engine_product_tracking_policy_list",
        "action_engine_product_tracking_policy", "menu_engine_product_tracking_policy",
        "view_engine_es_dispatch_policy_list",
        "action_engine_es_dispatch_policy", "menu_engine_es_dispatch_policy",
        "view_engine_motor_replenishment_list",
        "action_engine_motor_replenishment", "menu_engine_motor_replenishment",
    ):
        rec = env.ref("octavize_check_engine.%s" % xid, raise_if_not_found=False)
        if rec:
            rec.unlink()

    # 5. Nettoyage des ir.model.data orphelins éventuels (records seed).
    cr.execute("""
        DELETE FROM ir_model_data
         WHERE module = 'octavize_check_engine'
           AND model IN ('engine.category', 'engine.brand',
                         'engine.product.tracking.policy',
                         'engine.es.dispatch.policy', 'engine.motor.replenishment')
    """)

    _logger.info("[62.0] drop des 5 référentiels custom terminé.")
