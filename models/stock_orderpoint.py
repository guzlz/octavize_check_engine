from collections import defaultdict

from odoo import api, fields, models


class StockWarehouseOrderpoint(models.Model):
    """v19.0.38.34.0 — Libellé du bouton de réassort selon la route résolue.

    Le bouton natif `action_replenish` s'appelle toujours « Commander » (Order),
    même quand la règle déclenchée n'est pas un achat. Pour notre route de
    reconditionnement (règle `action='refurbish'`, make-to-stock), on veut
    afficher « Fabriquer » — le clic crée un engine.refurbish.order, pas un
    achat. Les vraies pièces achetées gardent « Commander ».
    """

    _inherit = "stock.warehouse.orderpoint"

    is_refurbish_route = fields.Boolean(
        string="Réassort par reconditionnement",
        compute="_compute_is_refurbish_route",
        help="Vrai quand le réassort de ce produit passe par reconditionnement "
             "(et non un achat) : le bouton de réassort devient « Fabriquer ».",
    )

    @api.depends("rule_ids")
    def _compute_is_refurbish_route(self):
        for orderpoint in self:
            orderpoint.is_refurbish_route = (
                "refurbish" in orderpoint.rule_ids.mapped("action")
            )

    def _quantity_in_progress(self):
        """v19.0.38.262.0 — compte les OF de FABRICATION MAGASIN en cours dans
        l'en-cours de réassort. mrp ajoutait cet override pour les MO (sans lui,
        l'orderpoint ne « voit » pas la fabrication lancée) ; l'OF refurbish ne
        crée aucun move prévisionnel de produit fini avant le produce → sans cet
        override, CHAQUE run du planificateur recréait un OF moteur en doublon
        (vécu E2E nuit : REF/2026/0220 doublon de 0219 au 2e run). Seuls les OF
        magasin_batch comptent : un OF client (matching/garantie/ES) produit le
        moteur DU CLIENT (owner), jamais du stock société."""
        res = super()._quantity_in_progress()
        if not self:
            return res
        orders = self.env["engine.refurbish.order"].search([
            ("state", "in", ("draft", "confirmed", "in_progress")),
            ("workflow_type", "=", "magasin_batch"),
            ("refurbished_product_id", "in", self.product_id.ids),
            ("company_id", "in", self.company_id.ids),
        ])
        by_key = defaultdict(float)
        for o in orders:
            by_key[(o.refurbished_product_id.id, o.company_id.id)] += (
                o.product_qty or 0.0
            )
        for op in self:
            res[op.id] += by_key.get((op.product_id.id, op.company_id.id), 0.0)
        return res
