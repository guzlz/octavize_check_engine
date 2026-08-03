"""v19.0.38.23.2 — RÉCEPTION/LIVRAISON sur le NATIF (décision Augustin 2026-06-04).

R3 (natif > custom) : on RÉUTILISE les emplacements natifs de l'entrepôt
(Entrée/Input = réception, Sortie/Output = livraison) au lieu de doublons custom,
RENOMMÉS au vocabulaire CLIENT (« Réception », « Prêt à livrer » — cf
revue_process_augustin §B/§L). Le code du flux lit les champs société
(engine_location_repair_id / _ready_to_deliver_id) → on les REPOINTE vers les
natifs, la logique est inchangée.

Actions (par société moteur, via les champs entrepôt → reproductible, 0 id en dur) :
1. Réactive + renomme wh_input → « Réception », wh_output → « Prêt à livrer ».
2. Repointe engine_location_repair_id → Input (réception) ; _ready_to_deliver_id
   → Output (livraison). Repointe REC-MOT dest → Input, DLV-MOT src → Output.
3. Supprime les coquilles MORTES post-mrp : PT DIAG-MOT / COND-MOT / ESREF-MOT
   (code mrp_operation, mrp désinstallé).
4. Purge FK-safe les natifs SANS rôle dans un atelier de réparation : QC (wh_qc),
   Colisage (wh_pack), Pré/Post-fabrication (mrp) + le custom « Réception » (171)
   désormais orphelin. GARDE le Transit natif (inter-entrepôt).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def _fk_columns_to_location(cr):
    cr.execute("""
        SELECT tc.table_name, kcu.column_name
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu ON tc.constraint_name = kcu.constraint_name
        JOIN information_schema.constraint_column_usage ccu ON tc.constraint_name = ccu.constraint_name
        WHERE tc.constraint_type='FOREIGN KEY' AND ccu.table_name='stock_location'
          AND ccu.column_name='id'
    """)
    return cr.fetchall()


def _count_refs(cr, fk_cols, lid, ignore):
    total, detail = 0, []
    for table, col in fk_cols:
        if (table, col) in ignore:
            continue
        cr.execute('SELECT count(*) FROM "%s" WHERE "%s"=%%s' % (table, col), (lid,))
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
    PT = env["stock.picking.type"].with_context(active_test=False)
    Warehouse = env["stock.warehouse"]
    Quant = env["stock.quant"].with_context(active_test=False)
    fk_cols = _fk_columns_to_location(cr)
    RECEPTION = "Réception"
    READY = "Prêt à livrer"

    to_purge = set()           # emplacements à supprimer (FK-safe) en fin

    for company in Company.search([("engine_workshop_enabled", "=", True)]):
        wh = Warehouse.search([("company_id", "=", company.id)], order="sequence,id", limit=1)
        if not wh:
            continue
        stock = wh.lot_stock_id
        input_loc = wh.wh_input_stock_loc_id
        output_loc = wh.wh_output_stock_loc_id

        # ── 1. RÉUTILISER Entrée/Sortie : réactiver + renommer (vocab client) ──
        if input_loc:
            vals = {}
            if not input_loc.active:
                vals["active"] = True
            if input_loc.name != RECEPTION:
                vals["name"] = RECEPTION
            if vals:
                input_loc.sudo().write(vals)
        if output_loc:
            vals = {}
            if not output_loc.active:
                vals["active"] = True
            if output_loc.name != READY:
                vals["name"] = READY
            if vals:
                output_loc.sudo().write(vals)

        # ── 2. REPOINTER les pivots du flux vers le natif ──
        old_repair = company.engine_location_repair_id
        if input_loc and company.engine_location_repair_id != input_loc:
            company.sudo().engine_location_repair_id = input_loc.id
        if output_loc and company.engine_location_ready_to_deliver_id != output_loc:
            company.sudo().engine_location_ready_to_deliver_id = output_loc.id

        # PT réception/livraison : defaults alignés
        for pt in PT.search([("sequence_code", "=", "REC-MOT"), ("warehouse_id", "=", wh.id)]):
            if input_loc and pt.default_location_dest_id != input_loc:
                pt.sudo().default_location_dest_id = input_loc.id
        for pt in PT.search([("sequence_code", "=", "DLV-MOT"), ("warehouse_id", "=", wh.id)]):
            if output_loc and pt.default_location_src_id != output_loc:
                pt.sudo().default_location_src_id = output_loc.id

        # ancien custom « Réception » (doublon du natif) désormais orphelin :
        # tout emplacement custom nommé « Réception » qui n'est PAS le natif Input.
        # (old_repair = ancien pivot ; s'il valait l'Atelier partagé, on n'y touche pas.)
        custom_reception = Location.search([
            ("company_id", "=", company.id), ("usage", "=", "internal"),
            ("name", "=", RECEPTION), ("id", "not in", [input_loc.id if input_loc else 0]),
        ])
        to_purge.update(custom_reception.ids)
        if old_repair and old_repair != input_loc \
                and old_repair != company.engine_location_atelier_id \
                and old_repair.name == RECEPTION:
            to_purge.add(old_repair.id)

        # ── 4. natifs SANS rôle (atelier de réparation) → purge ──
        for loc in (wh.wh_qc_stock_loc_id, wh.wh_pack_stock_loc_id):
            if loc:
                to_purge.add(loc.id)
        # Pré/Post-fabrication (mrp) : sous le view entrepôt, archivés, ref par rule/PT
        prepost = Location.search([
            ("company_id", "=", company.id), ("active", "=", False),
            ("usage", "=", "internal"),
            "|", ("name", "ilike", "fabrication"), ("name", "ilike", "production"),
            ("id", "child_of", wh.view_location_id.id),
        ])
        to_purge.update(prepost.ids)
        # ne JAMAIS purger Input/Output (réutilisés) ni le stock
        to_purge.discard(input_loc.id if input_loc else 0)
        to_purge.discard(output_loc.id if output_loc else 0)
        to_purge.discard(stock.id if stock else 0)

        # détacher wh_qc / wh_pack du warehouse (nullable, inutilisés en 1-step)
        for fld, loc in (("wh_qc_stock_loc_id", wh.wh_qc_stock_loc_id),
                         ("wh_pack_stock_loc_id", wh.wh_pack_stock_loc_id)):
            if loc and loc.id in to_purge:
                cr.execute('UPDATE stock_warehouse SET "%s"=NULL WHERE id=%%s' % fld, (wh.id,))

    # ── 3. coquilles MORTES post-mrp : PT DIAG/COND/ESREF-MOT ──
    dead = PT.search([("sequence_code", "in", ("DIAG-MOT", "COND-MOT", "ESREF-MOT"))])
    if dead:
        _logger.info("[38.23.2] PT morts supprimés : %s", dead.mapped("sequence_code"))
        # détacher des champs société + supprimer
        for fld in ("engine_picking_type_diagnostic_id", "engine_picking_type_conditionnement_id",
                    "engine_picking_type_es_refurbishing_id"):
            if fld in Company._fields:
                cr.execute('UPDATE res_company SET "%s"=NULL WHERE "%s" IN %%s' % (fld, fld),
                           (tuple(dead.ids),))
        try:
            with cr.savepoint():
                dead.sudo().unlink()
        except Exception as e:  # noqa: BLE001
            _logger.warning("[38.23.2] PT morts non supprimés (%r) — archivés.", e)
            dead.sudo().write({"active": False})

    # ── 5. PURGE FK-safe des emplacements ciblés ──
    soft = set((t, c) for (t, c) in fk_cols
               if t == "res_company" and c.startswith("engine_location_"))
    cr.execute("SELECT to_regclass('public.stock_package_history')")
    if cr.fetchone()[0]:
        soft.add(("stock_package_history", "location_id"))
        soft.add(("stock_package_history", "location_dest_id"))

    # repoint tout PT/rule pointant sur une cible → lot_stock de son entrepôt
    purge_ids = set(i for i in to_purge if i)
    for lid in list(purge_ids):
        loc = Location.browse(lid)
        if not loc.exists():
            purge_ids.discard(lid)
            continue
        wh = Warehouse.search([("company_id", "=", loc.company_id.id)], order="sequence,id", limit=1)
        fb = wh.lot_stock_id if wh else False
        if fb:
            for pt in PT.search(["|", ("default_location_src_id", "=", lid),
                                 ("default_location_dest_id", "=", lid)]):
                v = {}
                if pt.default_location_src_id.id == lid:
                    v["default_location_src_id"] = fb.id
                if pt.default_location_dest_id.id == lid:
                    v["default_location_dest_id"] = fb.id
                if v:
                    pt.sudo().write(v)
            # active_test=False : les règles mrp/MTO mortes sont souvent ARCHIVÉES
            # (RESTRICT fire quand même au delete) → il faut les voir pour purger.
            Rule = env["stock.rule"].with_context(active_test=False)
            for rule in Rule.search(["|", ("location_src_id", "=", lid),
                                     ("location_dest_id", "=", lid)]):
                # règle de staging mrp/MTO morte → supprimer
                try:
                    with cr.savepoint():
                        rule.sudo().unlink()
                except Exception:  # noqa: BLE001
                    pass
        for table, col in soft:
            cr.execute('UPDATE "%s" SET "%s"=NULL WHERE "%s"=%%s' % (table, col, col), (lid,))

    deleted, kept = [], {}
    remaining = set(purge_ids)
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

    _logger.info("[38.23.2] Réception=Entrée(Réception), Livraison=Sortie(Prêt à livrer) ; "
                 "supprimés %s -> %s", len(deleted), sorted(deleted))
    for lid, why in kept.items():
        _logger.info("[38.23.2] Conservé %s : %s", lid, why)
