# Part of Octavize CHECK ENGINE.
"""v19.0.38.50.0 — Retrait des derniers alias mrp portant sur des colonnes STOCKÉES.

Renommer un champ stocké côté Python SANS renommer la colonne SQL pousse Odoo à
créer une colonne NEUVE vide et à orpheliner l'ancienne (= perte de données +
violation des contraintes not-null/FK). On renomme donc les colonnes ICI, en
pre-migrate, AVANT que l'ORM ne synchronise les modèles modifiés.

- engine.refurbish.operation : order_id → refurbish_order_id (FK required, cascade)
  + drop de la colonne orpheline production_id (ex-alias related store=True).
- engine.refurbish.order : refurbished_product_id (ex target_product_id, requis) a
  été créée VIDE au déploiement 38.49 (rename Python sans migration) → backfill des
  OF NULL depuis le lot moteur puis, à défaut, le produit de la BOM ; + drop de la
  colonne orpheline product_id (ex-alias related store=True).

Idempotent : chaque opération est gardée par un test de présence de colonne.
"""
import logging

_logger = logging.getLogger(__name__)


def _col_exists(cr, table, col):
    cr.execute(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name = %s AND column_name = %s",
        (table, col),
    )
    return bool(cr.fetchone())


def migrate(cr, version):
    # 1. engine.refurbish.operation : order_id → refurbish_order_id ----------
    has_old = _col_exists(cr, "engine_refurbish_operation", "order_id")
    has_new = _col_exists(cr, "engine_refurbish_operation", "refurbish_order_id")
    if has_old and not has_new:
        cr.execute(
            "ALTER TABLE engine_refurbish_operation "
            "RENAME COLUMN order_id TO refurbish_order_id"
        )
        _logger.info(
            "[38.50.0] engine_refurbish_operation.order_id -> refurbish_order_id "
            "(colonne renommée, données + FK préservées)"
        )
    elif has_old and has_new:
        cr.execute(
            "UPDATE engine_refurbish_operation SET refurbish_order_id = order_id "
            "WHERE refurbish_order_id IS NULL AND order_id IS NOT NULL"
        )
        cr.execute("ALTER TABLE engine_refurbish_operation DROP COLUMN order_id")
        _logger.info("[38.50.0] order_id fusionné dans refurbish_order_id puis droppé")

    # 1b. colonne orpheline production_id (ex-alias related store=True) --------
    if _col_exists(cr, "engine_refurbish_operation", "production_id"):
        cr.execute("ALTER TABLE engine_refurbish_operation DROP COLUMN production_id")
        _logger.info("[38.50.0] engine_refurbish_operation.production_id (alias) droppé")

    # 2. engine.refurbish.order : backfill refurbished_product_id ------------
    # 38.49 a renommé target_product_id -> refurbished_product_id côté Python
    # sans migration -> colonne neuve vide. On récupère depuis le lot, sinon la BOM.
    if _col_exists(cr, "engine_refurbish_order", "refurbished_product_id"):
        cr.execute(
            """
            UPDATE engine_refurbish_order o SET refurbished_product_id = COALESCE(
                (SELECT l.product_id FROM stock_lot l WHERE l.id = o.lot_id),
                (SELECT b.product_id FROM engine_bom b WHERE b.id = o.bom_id)
            )
            WHERE o.refurbished_product_id IS NULL
            """
        )
        _logger.info("[38.50.0] refurbished_product_id backfillé (OF orphelins du 38.49)")

    # 2b. colonne orpheline product_id (ex-alias related store=True) ----------
    if _col_exists(cr, "engine_refurbish_order", "product_id"):
        cr.execute("ALTER TABLE engine_refurbish_order DROP COLUMN product_id")
        _logger.info("[38.50.0] engine_refurbish_order.product_id (alias) droppé")
