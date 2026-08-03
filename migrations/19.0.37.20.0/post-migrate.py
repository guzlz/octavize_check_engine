# -*- coding: utf-8 -*-
"""v19.0.37.20.0 (refonte page blanche, Inc 1 finish) — Emplacements simplifiés.

Augustin 2026-06-02 : « les emplacements de stock c'est encore le bordel, il faut
une architecture beaucoup plus simple ». Cible :

    Réception · Atelier · Magasin (+ étagères) · Prêt à livrer · Rebut
    (+ natifs Customers / Vendors / Scrap)

Modèle « chariot immobile » (P1) : plus de zones d'atelier granulaires (Démontage,
Sablage, Zone Rectification, Zone Fabrication) entre lesquelles on déplaçait le
chariot par cosmétique. Tout le cycle (démontage → sablage → rectif → assemblage)
se déroule dans UNE zone « Atelier » où le chariot reste immobile.

Cette migration, idempotente :
  1. Replie les emplacements legacy d'atelier (banc démontage / sablage / zone
     rectif / zone assemblage / repair) sur l'Atelier unique.
  2. Replie « Zone expédition » (deliverable) sur le stock reconditionné (110 =
     d'où part la livraison validée headless).
  3. Re-pointe les picking types dont la src/dest était une zone repliée.
  4. Re-parente la Réception directement sous le stock racine (au lieu de la vue
     « Diagnostique »).
  5. Archive les zones repliées + les vues parentes devenues vides.

Robuste : tout est résolu via les champs société + helpers (_get_engine_atelier_
location idempotent), pas via des IDs codés en dur.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Location = env["stock.location"]
    PickingType = env["stock.picking.type"]

    companies = env["res.company"].search([("engine_workshop_enabled", "=", True)])
    if not companies:
        _logger.info("[37.20.0] Aucune company atelier — skip.")
        return

    for company in companies:
        comp = company.with_company(company)
        atelier = comp._get_engine_atelier_location()
        if not atelier:
            _logger.warning(
                "[37.20.0] %s : pas d'Atelier résolu — skip company.",
                company.name,
            )
            continue
        comp._get_engine_rebut_location()  # garantit l'existence du Rebut
        reconditioned = company.engine_location_reconditioned_id

        warehouse = env["stock.warehouse"].search(
            [("company_id", "=", company.id)], order="sequence,id", limit=1,
        )
        stock_root = warehouse.lot_stock_id if warehouse else False

        # ── 1) Zones legacy d'atelier → repliées sur Atelier ──────────────
        legacy_fields = (
            "engine_location_disassembly_bench_id",
            "engine_location_sandblasting_id",
            "engine_location_rectification_id",
            "engine_location_assembly_bench_id",
            "engine_location_repair_id",
        )
        folded = Location.browse()
        for fname in legacy_fields:
            loc = company[fname]
            if loc and loc.id != atelier.id:
                folded |= loc

        # « Zone expédition » (deliverable) → stock reconditionné (livraison)
        deliverable = company.engine_location_deliverable_id
        exp_zone = Location.browse()
        if deliverable and reconditioned and deliverable.id != reconditioned.id:
            exp_zone = deliverable

        if not folded and not exp_zone:
            _logger.info(
                "[37.20.0] %s : emplacements déjà simplifiés — skip.",
                company.name,
            )
            continue

        fold_map = {loc.id: atelier.id for loc in folded}
        if exp_zone and reconditioned:
            fold_map[exp_zone.id] = reconditioned.id

        # ── 2) Balaye les quants vivants des zones repliées vers la cible ──
        # (base de test propre = 0 quant ici ; SQL FK-safe, préserve lot/
        #  package/owner — ce sont d'autres colonnes du quant.)
        for src_id, dst_id in fold_map.items():
            cr.execute(
                "SELECT COUNT(*) FROM stock_quant "
                "WHERE location_id = %s AND quantity > 0",
                (src_id,),
            )
            n = cr.fetchone()[0]
            if n:
                _logger.warning(
                    "[37.20.0] %s : %s quant(s) vivant(s) déplacé(s) %s → %s.",
                    company.name, n, src_id, dst_id,
                )
                cr.execute(
                    "UPDATE stock_quant SET location_id = %s "
                    "WHERE location_id = %s AND quantity > 0",
                    (dst_id, src_id),
                )

        # ── 3) Re-pointe les picking types (src/dest repliés) ─────────────
        pts = PickingType.search([("company_id", "=", company.id)])
        for pt in pts:
            vals = {}
            src = pt.default_location_src_id
            dst = pt.default_location_dest_id
            if src and src.id in fold_map:
                vals["default_location_src_id"] = fold_map[src.id]
            if dst and dst.id in fold_map:
                vals["default_location_dest_id"] = fold_map[dst.id]
            if vals:
                pt.write(vals)
                _logger.info(
                    "[37.20.0] Picking type %s re-pointé %s.", pt.name, vals,
                )

        # ── 4) Re-pointe les champs société ───────────────────────────────
        comp_vals = {f: atelier.id for f in legacy_fields if company[f]}
        if exp_zone and reconditioned:
            comp_vals["engine_location_deliverable_id"] = reconditioned.id
        if comp_vals:
            company.write(comp_vals)

        # ── 5) Re-parente la Réception sous le stock racine ───────────────
        recep = company.engine_picking_type_reception_id.default_location_dest_id
        if not recep:
            pt = PickingType.search([
                ("code", "=", "incoming"),
                ("company_id", "=", company.id),
                ("default_location_src_id.usage", "=", "customer"),
            ], limit=1, order="id")
            recep = pt.default_location_dest_id
        if recep and stock_root and recep.location_id.id != stock_root.id:
            recep.write({"location_id": stock_root.id})
            _logger.info(
                "[37.20.0] Réception %s re-parentée sous %s.",
                recep.name, stock_root.complete_name,
            )

        # ── 6) Archive les zones repliées + vues parentes vides ───────────
        to_archive = folded | exp_zone
        if to_archive:
            to_archive.write({"active": False})
            _logger.info(
                "[37.20.0] %s zone(s) atelier archivée(s) : %s.",
                len(to_archive), to_archive.mapped("complete_name"),
            )
        # Vues désormais vides (Diagnostique, Moteurs en cours de réparation)
        for view_name in ("Diagnostique", "Moteurs en cours de réparation"):
            v = Location.search([
                ("company_id", "=", company.id),
                ("name", "=", view_name),
                ("usage", "=", "view"),
            ], limit=1)
            if v and not v.child_ids.filtered(lambda c: c.active):
                v.active = False
                _logger.info("[37.20.0] Vue vide archivée : %s.", view_name)

    _logger.info("[37.20.0] Emplacements simplifiés — terminé.")
