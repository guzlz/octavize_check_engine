"""v19.0.38.147.0 (Augustin, refonte 2026-06-08) — Inc 0 socle réception.

1. RÉCEPTION SOUS STOCK : le quai Input natif (renommé « Réception ») est créé
   SOUS la vue entrepôt → le démontage (qui réserve via child_of(lot_stock)) ne
   trouve PAS le moteur reçu (réservation=0, dry-run prouvé). On le re-parente
   SOUS lot_stock + on le réactive. Idempotent.
2. ONE_STEP DÉFINITIF : la réception 2-étapes (v38.116) est abandonnée — on
   repasse tout entrepôt moteur resté en two_steps → one_step (le hook post_init
   ne tourne pas à l'upgrade ; cette migration couvre le staging existant).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def _is_engine_company(company):
    if hasattr(company, "engine_workshop_enabled"):
        return bool(company.engine_workshop_enabled)
    if hasattr(company, "_is_engine_company"):
        return company._is_engine_company()
    return True


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Warehouse = env["stock.warehouse"]
    fixed_loc = 0
    fixed_steps = 0
    for wh in Warehouse.search([]):
        company = wh.company_id
        if company and not _is_engine_company(company):
            continue
        # 1. Réception (quai Input) sous lot_stock + active
        loc = wh.wh_input_stock_loc_id
        if loc and wh.lot_stock_id:
            vals = {}
            if not loc.active:
                vals["active"] = True
            if loc.location_id != wh.lot_stock_id:
                vals["location_id"] = wh.lot_stock_id.id
            if vals:
                loc.sudo().write(vals)
                fixed_loc += 1
                _logger.info(
                    "[147] Réception %s (id=%s) → sous Stock %s + active (wh=%s)",
                    loc.complete_name, loc.id, wh.lot_stock_id.id, wh.code,
                )
        # 2. one_step défensif
        if "reception_steps" in wh._fields and wh.reception_steps == "two_steps":
            wh.sudo().write({"reception_steps": "one_step"})
            fixed_steps += 1
            _logger.info("[147] WH %s : reception_steps two_steps→one_step", wh.code)
    # 3. Dédoublonnage de la séquence engine.refurbish.order (constatée en double,
    #    toutes deux GLOBAL prefix REF/%(range_year)s/). On garde celle portée par
    #    l'xmlid canonique, on supprime les autres (les séquences sont résolues par
    #    code → aucune FK record, suppression sûre).
    Seq = env["ir.sequence"]
    canonical = env.ref(
        "octavize_check_engine.seq_engine_refurbish_order",
        raise_if_not_found=False,
    )
    dups = Seq.search([("code", "=", "engine.refurbish.order")])
    if canonical and len(dups) > 1:
        to_drop = dups - canonical
        if to_drop:
            _logger.info(
                "[147] Séquence engine.refurbish.order en double : suppression de %s "
                "(garde %s)", to_drop.ids, canonical.id,
            )
            to_drop.sudo().unlink()

    # 4. Archivage de la route mrp morte « CHECK ENGINE: Fabriquer » (0 règle,
    #    0 produit — résidu du drop mrp). Archive seulement si réellement inerte.
    Route = env["stock.route"]
    Product = env["product.template"]
    for route in Route.search([("name", "ilike", "Fabriquer")]):
        if route.rule_ids:
            continue
        if Product.search_count([("route_ids", "in", route.id)]):
            continue
        route.sudo().write({"active": False})
        _logger.info("[147] Route morte archivée : %s (id=%s)", route.name, route.id)

    _logger.info(
        "[147] Inc 0 socle réception : %s emplacements re-parentés, %s entrepôts one_step.",
        fixed_loc, fixed_steps,
    )
