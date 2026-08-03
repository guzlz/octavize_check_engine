"""v19.0.38.23.0 — Codification + nettoyage de l'architecture des emplacements.

Rend reproductible (prod) la topologie atelier construite ad-hoc en MCP, et
purge le legacy archivé. AUCUN id en dur : tout est résolu par propriété
(reproductible quelle que soit la numérotation prod). FK-safe (savepoint par
unlink, scan information_schema).

1. ZONES POSTES — backfill : chaque poste existant (DEM/SABL/RECT/ASSY) reçoit
   sa zone physique sous l'Atelier (res.company._ensure_engine_workcenter_zone).
   Les futurs postes s'auto-équipent lazy via _get_engine_workcenter.
2. OVERFLOW — réactive l'emplacement « Tampon pièces excédentaires » s'il est
   archivé alors que la société/le PT/le wizard le référencent (bug archivé-mais-
   référencé).
3. PRODUCTION — consolide les emplacements usage='production' orphelins (legacy
   mrp désinstallé) vers l'unique engine_location_production_id, puis supprime.
4. PT LEGACY — repointe les PT moteurs (REC-MOT/DLV-MOT/CHAR-MOT) pointant vers
   un emplacement archivé → lot_stock actif (le data XML noupdate ne touche que
   les installs fraîches ; l'existant est traité ici).
5. PURGE ARCHIVÉS — supprime tout emplacement ARCHIVÉ d'une société moteur (+
   base.main_company, bug de seed historique) devenu ZÉRO-référence après avoir
   nullé UNIQUEMENT les pointeurs morts (champs res.company engine_location_* +
   historique chariot audit). PRÉSERVE l'infra NATIVE encore référencée :
   emplacements d'étape entrepôt + route manufacture (→ incrément routes #9),
   transit natif (usage='transit', hors scope), pertes d'inventaire.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def _fk_columns_to_location(cr):
    """[(table, col)] de toutes les colonnes FK -> stock_location.id."""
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


def _ids_referenced_by(cr, fk_cols, tables):
    """Set des location ids référencés par les colonnes FK des `tables`."""
    ids = set()
    for table, col in fk_cols:
        if table not in tables:
            continue
        cr.execute(
            'SELECT DISTINCT "%s" FROM "%s" WHERE "%s" IS NOT NULL' % (col, table, col))
        ids.update(r[0] for r in cr.fetchall())
    return ids


def _count_refs(cr, fk_cols, loc_id, ignore):
    """Total FK refs vers loc_id, hors paires (table, col) de `ignore`."""
    total = 0
    detail = []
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
    Warehouse = env["stock.warehouse"]

    engine_companies = Company.search([("engine_workshop_enabled", "=", True)])
    # base.main_company (souvent Flat Experts SAS) : ses champs engine_location_*
    # pointent vers les zones legacy à cause du bug de seed historique
    # (company_id=base.main_company dans engine_stock_data.xml). On l'inclut au
    # périmètre de purge pour nuller ces pointeurs morts.
    main_company = env.ref("base.main_company", raise_if_not_found=False)
    purge_company_ids = set(engine_companies.ids)
    if main_company:
        purge_company_ids.add(main_company.id)

    # ── 1. ZONES POSTES (backfill existants) ───────────────────────────────
    # v19.0.38.161.0 (Inc 2c) : le poste est désormais une RESSOURCE (pas un
    # emplacement) — `engine.workcenter.location_id` + `_ensure_engine_workcenter_zone`
    # ont été supprimés. Ce backfill historique devient un NO-OP défensif si le
    # code courant ne porte plus la zone (évite un crash si la chaîne de migration
    # rejoue cette étape après le drop). La migration 38.161 archive ces zones.
    WC = env["engine.workcenter"].with_context(active_test=False)
    n_zones = 0
    if "location_id" in WC._fields and hasattr(
        Company, "_ensure_engine_workcenter_zone"
    ):
        for company in engine_companies:
            for wc in WC.search([("company_id", "=", company.id)]):
                before = wc.location_id
                company._ensure_engine_workcenter_zone(wc)
                if wc.location_id and wc.location_id != before:
                    n_zones += 1
        _logger.info("[38.23.0] Zones postes assignées (nouvelles) : %s.", n_zones)
    else:
        _logger.info(
            "[38.23.0] Backfill zones postes ignoré (poste découplé de "
            "l'emplacement, cf 38.161)."
        )

    # ── 2. OVERFLOW réactivation ───────────────────────────────────────────
    for company in engine_companies:
        ov = company.engine_location_overflow_id
        if ov and not ov.active:
            ov.sudo().write({"active": True})
            _logger.info(
                "[38.23.0] Overflow %s « %s » réactivé (référencé société/PT/wizard).",
                ov.id, ov.complete_name)

    fk_cols = _fk_columns_to_location(cr)

    # ── 3. PRODUCTION : consolidation des orphelins -> canonique ────────────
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
            # repointe toute réf (sauf le parent self) vers la production unique
            for table, col in fk_cols:
                if (table, col) == ("stock_location", "location_id"):
                    continue
                cr.execute('UPDATE "%s" SET "%s"=%%s WHERE "%s"=%%s' % (table, col, col),
                           (canonical.id, orph.id))
            try:
                with cr.savepoint():
                    orph.unlink()
                _logger.info(
                    "[38.23.0] Production orpheline %s consolidée -> %s (supprimée).",
                    orph.id, canonical.id)
            except Exception as e:  # noqa: BLE001
                orph.sudo().write({"active": False})
                _logger.warning(
                    "[38.23.0] Production orpheline %s non supprimable (%r) : archivée.",
                    orph.id, e)

    # ── 4. PT LEGACY : repoint hors des emplacements archivés ──────────────
    legacy_seq = ("REC-MOT", "DLV-MOT", "CHAR-MOT")
    for pt in PickingType.search([("sequence_code", "in", legacy_seq)]):
        wh = pt.warehouse_id
        fallback = wh.lot_stock_id if (wh and wh.lot_stock_id and wh.lot_stock_id.active) else False
        if not fallback:
            continue
        vals = {}
        if pt.default_location_src_id and not pt.default_location_src_id.active:
            vals["default_location_src_id"] = fallback.id
        if pt.default_location_dest_id and not pt.default_location_dest_id.active:
            vals["default_location_dest_id"] = fallback.id
        if vals:
            pt.sudo().write(vals)
            _logger.info(
                "[38.23.0] PT %s (%s) repointé hors archivé -> %s.",
                pt.id, pt.sequence_code, fallback.id)

    # ── 5. PURGE ARCHIVÉS (générique, FK-safe) ─────────────────────────────
    # Pointeurs MORTS qu'on accepte de nuller : champs société engine_location_*
    # (legacy F-SAS) + historique chariot (audit de données de test).
    soft = set(
        (t, c) for (t, c) in fk_cols
        if t == "res_company" and c.startswith("engine_location_")
    )
    if _table_exists(cr, "stock_package_history"):
        for c in ("location_id", "location_dest_id"):
            soft.add(("stock_package_history", c))

    # Infra à PRÉSERVER : emplacements référencés par l'entrepôt / les règles /
    # les types d'opération (étapes entrepôt 2-step, route manufacture → #9).
    protected = _ids_referenced_by(
        cr, fk_cols, {"stock_warehouse", "stock_rule", "stock_picking_type"})

    candidates = Location.search([
        ("active", "=", False),
        ("company_id", "in", list(purge_company_ids)),
        ("usage", "in", ("internal", "view")),
        ("id", "not in", list(protected) or [0]),
    ])
    cand_ids = set(candidates.ids)
    _logger.info(
        "[38.23.0] Purge : %s candidats archivés (protégés infra exclus : %s).",
        len(cand_ids), len(protected))

    # Null des pointeurs morts (une fois) sur les candidats
    for lid in cand_ids:
        for table, col in soft:
            cr.execute('UPDATE "%s" SET "%s"=NULL WHERE "%s"=%%s' % (table, col, col), (lid,))

    # Suppression multi-passes (enfants d'abord). On ignore les FK 'soft'
    # (déjà nullées) et la self-ref location_id parmi candidats (gérée par
    # passes successives).
    Quant = env["stock.quant"].with_context(active_test=False)
    remaining = set(cand_ids)
    deleted, kept = [], {}
    changed = True
    while changed and remaining:
        changed = False
        for lid in list(remaining):
            loc = Location.browse(lid)
            if not loc.exists():
                remaining.discard(lid)
                changed = True
                continue
            # enfants encore présents (candidats non encore supprimés) ?
            child_pending = Location.search_count([
                ("location_id", "=", lid), ("id", "in", list(remaining)),
            ])
            if child_pending:
                continue  # attendre que les enfants partent
            total, detail = _count_refs(cr, fk_cols, lid, ignore=soft)
            nq = Quant.search_count([("location_id", "=", lid)])
            if total or nq:
                kept[lid] = "refs=%s quants=%s" % (detail, nq)
                remaining.discard(lid)
                continue
            try:
                with cr.savepoint():
                    loc.unlink()  # cascade ir.model.data
                deleted.append(lid)
                remaining.discard(lid)
                changed = True
            except Exception as e:  # noqa: BLE001
                kept[lid] = repr(e)
                remaining.discard(lid)

    _logger.info("[38.23.0] Emplacements archivés supprimés : %s -> %s",
                 len(deleted), sorted(deleted))
    if kept:
        for lid, why in kept.items():
            _logger.info("[38.23.0] Conservé (référencé) %s : %s", lid, why)
    if remaining:
        _logger.warning("[38.23.0] Non traités (cycle ?) : %s", sorted(remaining))
