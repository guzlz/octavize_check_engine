# Part of Octavize CHECK ENGINE.
"""v19.0.38.23.3 — Règle de FABRICATION MAGASIN (make-to-stock) `action='refurbish'`.

mrp ayant été désinstallé, la route « Fabriquer » native + sa règle
`action='manufacture'` (→ `_run_manufacture` → mrp.production) n'existent plus.
On recrée le mécanisme côté reconditionnement : une règle `action='refurbish'`
qui, au déclenchement d'un besoin (règle de réappro / orderpoint, ou MTO), crée
un `engine.refurbish.order` make-to-stock (`workflow_type='magasin_batch'`) au
lieu d'un achat — donc on NE coche JAMAIS « Acheter » sur un moteur (on le
fabrique depuis le stock magasin).

Calque fidèle de `mrp.stock_rule._run_manufacture`. Le dispatch est natif :
`stock.rule.run()` appelle `getattr(self.env['stock.rule'], '_run_%s' % action)`.
"""
import logging
from collections import defaultdict

from odoo import SUPERUSER_ID, _, api, fields, models

_logger = logging.getLogger(__name__)


class StockRule(models.Model):
    _inherit = "stock.rule"

    action = fields.Selection(
        selection_add=[("refurbish", "Reconditionner (fabrication magasin)")],
        ondelete={"refurbish": "cascade"},
    )

    def _compute_picking_type_code_domain(self):
        super()._compute_picking_type_code_domain()
        for rule in self:
            if rule.action == "refurbish":
                rule.picking_type_code_domain = (
                    rule.picking_type_code_domain or []) + ["refurbish"]

    @api.model
    def _run_refurbish(self, procurements):
        """Un besoin de produit-à-BOM (moteur, sous-ensemble) → un
        `engine.refurbish.order` make-to-stock 'magasin_batch'.

        Appelé par `stock.rule.run()` via le dispatch natif `_run_<action>`.
        Calque de `mrp.stock_rule._run_manufacture` (groupage par société,
        création SUPERUSER+with_company car déclenché par un planificateur/MTO
        sans droits MO, puis confirmation).
        """
        Order = self.env["engine.refurbish.order"]
        EngineBom = self.env["engine.bom"]
        items_by_company = defaultdict(list)
        for procurement, rule in procurements:
            if procurement.product_uom.compare(procurement.product_qty, 0) <= 0:
                # Pas d'OF pour une quantité négative (comme _run_manufacture).
                continue
            company = procurement.company_id
            bom = procurement.values.get("bom_id")
            if not bom:
                bom = EngineBom._engine_bom_find(
                    procurement.product_id, company_id=company.id)
            if not bom:
                _logger.warning(
                    "[refurbish] Aucune nomenclature engine pour %s (société %s) "
                    "— besoin de réappro NON honoré (route Reconditionnement sans "
                    "BOM ?).", procurement.product_id.display_name, company.name)
                continue
            # v19.0.38.162.0 (Inc 3B) — contexte procurement MTO vs MTS. Un besoin
            # tiré par un OF carrier (sous-ensemble to_repair au Go client) porte
            # `parent_refurbish_order_id` (+ owner + workflow) dans procurement.values
            # → le sous-OF hérite du flux et du propriétaire (matching/garantie =
            # owner client). Un besoin d'orderpoint (réappro magasin) n'a PAS de
            # parent → reste `magasin_batch` owner CHKEN (comportement historique
            # strictement inchangé : tous les .get() défaut = ancien comportement).
            pvals = procurement.values or {}
            parent_of_id = pvals.get("parent_refurbish_order_id")
            workflow = pvals.get("engine_workflow_type")
            owner_id = pvals.get("owner_id")
            if parent_of_id:
                parent_of = Order.browse(parent_of_id)
                if not workflow:
                    workflow = parent_of.workflow_type
                if owner_id is None:
                    owner_id = parent_of.owner_id.id or False
            # INVARIANT MÉTIER : un produit suivi à la série (moteur, gros
            # sous-ensemble) = 1 unité par OF → un besoin de N → N OF de qté 1.
            # Produit non sérialisé (kit/consommable) = 1 OF de qté N (comme
            # _run_manufacture).
            vals = {
                "refurbished_product_id": procurement.product_id.id,
                "workflow_type": workflow or "magasin_batch",
                "bom_id": bom.id,
                "company_id": company.id,
                "origin": procurement.origin or "",
                "parent_refurbish_order_id": parent_of_id or False,
                "owner_id": owner_id or False,
            }
            if procurement.product_id.tracking == "serial":
                units = int(round(procurement.product_qty))
                for _i in range(max(units, 1)):
                    items_by_company[company.id].append(
                        (dict(vals, product_qty=1.0), procurement))
            else:
                items_by_company[company.id].append(
                    (dict(vals, product_qty=procurement.product_qty), procurement))

        for company_id, items in items_by_company.items():
            orders = Order.with_user(SUPERUSER_ID).sudo().with_company(
                company_id).create([vals for vals, _proc in items])
            orders.action_confirm()
            _logger.info(
                "[refurbish] %s OF magasin (fabrication stock) créés société %s : %s",
                len(orders), company_id, orders.mapped("name"))
        return True
