"""v19.0.38.23.1 — Complétion du nettoyage emplacements (suite 38.23.0).

38.23.0 a fait le gros du travail mais a laissé 2 résidus, traités ici de façon
idempotente + reproductible (prod) :

A. ARBRE LEGACY « Moteurs en cours de réparation » (vue + Banc démontage + Zone
   Valo…) survivant : un emplacement enfant restait référencé par un PT
   TRANSITOIRE au moment de la purge → protégé → bloquait la cascade parent.
   Ici on repointe d'abord TOUT PT pointant DANS l'arbre legacy (child_of la vue)
   vers le lot_stock actif, puis on re-balaye (protected = entrepôt + règles
   SEULEMENT : un emplacement encore référencé par un PT non-legacy reste gardé
   naturellement par le test zéro-référence).
B. PRODUCTION orpheline (legacy mrp) : bloquée par la propriété produit
   company-dependent `property_stock_production` (colonne JSONB en Odoo 19, hors
   scan FK). On repointe le JSONB (product_template + product_category) vers la
   production canonique, puis on supprime l'orpheline.

Aucun id en dur. FK-safe (savepoint par unlink).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def _fk_columns_to_location(cr):
    cr.execute("""
        SELECT tc.table_name, kcu.column_name
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON tc.constraint_name = kcu.constraint_name
        JOIN information_schema.constraint_column_usage ccu
          ON tc.constraint_name = ccu.constraint_name
        WHERE tc.constraint_type = 'FOREIGN KEY'
          AND ccu.table_name = 'stock_location'
          AND ccu.column_name = 'id'
    """)
    return cr.fetchall()


def _table_exists(cr, table):
    cr.execute("SELECT to_regclass(%s)", ("public." + table,))
    return bool(cr.fetchone()[0])


def _col_exists(cr, table, col):
    cr.execute(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name=%s AND column_name=%s", (table, col))
    return bool(cr.fetchone())


def _ids_referenced_by(cr, fk_cols, tables):
    ids = set()
    for table, col in fk_cols:
        if table not in tables:
            continue
        cr.execute(
            'SELECT DISTINCT "%s" FROM "%s" WHERE "%s" IS NOT NULL' % (col, table, col))
        ids.update(r[0] for r in cr.fetchall())
    return ids


def _count_refs(cr, fk_cols, loc_id, ignore):
    total, detail = 0, []
    for table, col in fk_cols:
        if (table, col) in ignore:
            continue
        cr.execute('SELECT count(*) FROM "%s" WHERE "%s" = %%s' % (table, col), (loc_id,))
        n = cr.fetchone()[0]
        if n:
            total += n
            detail.append("%s.%s=%s" % (table, col, n))
    return total, detail


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Company = env["res.company"]
    if "engine_workshop_enabled" not in Company._fields:
        return
    Location = env["stock.location"].with_context(active_test=False)
    PickingType = env["stock.picking.type"].with_context(active_test=False)
    Quant = env["stock.quant"].with_context(active_test=False)

    engine_companies = Company.search([("engine_workshop_enabled", "=", True)])
    main_company = env.ref("base.main_company", raise_if_not_found=False)
    purge_company_ids = set(engine_companies.ids)
    if main_company:
        purge_company_ids.add(main_company.id)

    fk_cols = _fk_columns_to_location(cr)

    # ── B. PRODUCTION orpheline : repoint JSONB property_stock_production ───
    for company in engine_companies:
        canonical = company._get_engine_production_location()
        if not canonical:
            continue
        orphans = Location.search([
            ("company_id", "=", company.id),
            ("usage", "=", "production"),
            ("id", "!=", canonical.id),
        ])
        for orph in orphans:
            # ir.default (« Définir par défaut ») pointant sur l'orpheline :
            # bloque l'unlink (cf _odoo_reference orm/models.py:4267, message
            # « used as the default value of property_stock_production »). On
            # repointe json_value vers la production canonique.
            cr.execute(
                """
                UPDATE ir_default d SET json_value = %s
                FROM ir_model_fields f
                WHERE d.field_id = f.id AND f.ttype = 'many2one'
                  AND f.relation = 'stock.location' AND d.json_value = %s
                """,
                (str(canonical.id), str(orph.id)),
            )
            # propriété company-dependent (JSONB v19) : remplace la valeur orph
            # par la canonique, sur toutes les clés société.
            for table in ("product_template", "product_category"):
                if not _col_exists(cr, table, "property_stock_production"):
                    continue
                cr.execute(
                    """
                    UPDATE {t} SET property_stock_production = sub.newval
                    FROM (
                        SELECT id, jsonb_object_agg(
                            k, CASE WHEN v = to_jsonb(%s::int)
                                    THEN to_jsonb(%s::int) ELSE v END) AS newval
                        FROM {t}, jsonb_each(property_stock_production) AS e(k, v)
                        WHERE property_stock_production IS NOT NULL
                        GROUP BY id
                    ) sub
                    WHERE {t}.id = sub.id
                      AND {t}.property_stock_production <> sub.newval
                    """.format(t=table),
                    (orph.id, canonical.id),
                )
            # repoint des éventuelles FK directes restantes
            for table, col in fk_cols:
                if (table, col) == ("stock_location", "location_id"):
                    continue
                cr.execute('UPDATE "%s" SET "%s"=%%s WHERE "%s"=%%s' % (table, col, col),
                           (canonical.id, orph.id))
            try:
                with cr.savepoint():
                    orph.unlink()
                _logger.info(
                    "[38.23.1] Production orpheline %s consolidée -> %s (supprimée).",
                    orph.id, canonical.id)
            except Exception as e:  # noqa: BLE001
                _logger.warning(
                    "[38.23.1] Production orpheline %s toujours non supprimable (%r).",
                    orph.id, e)

    # ── A. ARBRE LEGACY : repoint PT puis re-purge ─────────────────────────
    legacy_root = env.ref(
        "octavize_check_engine.location_moteurs_en_reparation",
        raise_if_not_found=False)
    legacy_ids = set()
    if legacy_root:
        legacy_ids = set(Location.search([("id", "child_of", legacy_root.id)]).ids)
    # Repoint TOUT PT (src/dest) pointant dans l'arbre legacy -> lot_stock actif.
    if legacy_ids:
        for pt in PickingType.search([]):
            wh = pt.warehouse_id
            fb = wh.lot_stock_id if (wh and wh.lot_stock_id and wh.lot_stock_id.active) else False
            if not fb:
                continue
            vals = {}
            if pt.default_location_src_id.id in legacy_ids:
                vals["default_location_src_id"] = fb.id
            if pt.default_location_dest_id.id in legacy_ids:
                vals["default_location_dest_id"] = fb.id
            if vals:
                pt.sudo().write(vals)
                _logger.info("[38.23.1] PT %s (%s) repointé hors arbre legacy -> %s.",
                             pt.id, pt.sequence_code, fb.id)

    # pointeurs MORTS nullables (champs société engine_location_* + historique)
    soft = set(
        (t, c) for (t, c) in fk_cols
        if t == "res_company" and c.startswith("engine_location_"))
    if _table_exists(cr, "stock_package_history"):
        for c in ("location_id", "location_dest_id"):
            soft.add(("stock_package_history", c))

    # infra à préserver : entrepôt + règles (PAS les PT : un emplacement encore
    # référencé par un PT non-legacy reste gardé par le test zéro-référence).
    protected = _ids_referenced_by(cr, fk_cols, {"stock_warehouse", "stock_rule"})

    candidates = Location.search([
        ("active", "=", False),
        ("company_id", "in", list(purge_company_ids)),
        ("usage", "in", ("internal", "view")),
        ("id", "not in", list(protected) or [0]),
    ])
    cand_ids = set(candidates.ids)
    for lid in cand_ids:
        for table, col in soft:
            cr.execute('UPDATE "%s" SET "%s"=NULL WHERE "%s"=%%s' % (table, col, col), (lid,))

    remaining, deleted, kept = set(cand_ids), [], {}
    changed = True
    while changed and remaining:
        changed = False
        for lid in list(remaining):
            loc = Location.browse(lid)
            if not loc.exists():
                remaining.discard(lid)
                changed = True
                continue
            if Location.search_count([("location_id", "=", lid), ("id", "in", list(remaining))]):
                continue
            total, detail = _count_refs(cr, fk_cols, lid, ignore=soft)
            nq = Quant.search_count([("location_id", "=", lid)])
            if total or nq:
                kept[lid] = "refs=%s quants=%s" % (detail, nq)
                remaining.discard(lid)
                continue
            try:
                with cr.savepoint():
                    loc.unlink()
                deleted.append(lid)
                remaining.discard(lid)
                changed = True
            except Exception as e:  # noqa: BLE001
                kept[lid] = repr(e)
                remaining.discard(lid)

    _logger.info("[38.23.1] Archivés supprimés (complétion) : %s -> %s",
                 len(deleted), sorted(deleted))
    for lid, why in kept.items():
        _logger.info("[38.23.1] Conservé (référencé) %s : %s", lid, why)
    if remaining:
        _logger.warning("[38.23.1] Non traités : %s", sorted(remaining))
