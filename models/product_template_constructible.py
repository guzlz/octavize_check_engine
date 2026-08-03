# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).

"""Plan 06 Magasin & Constructibilite - Job 2 (Kanban magasin minimal).

Extension product.template : calcul de la **constructibilite temps reel**
des moteurs reconditionnes a partir du pool magasin dynamique
(res.company.engine_location_repaired_ids — etageres avec
engine_repair_state_target='repaired' OU subassembly_type sans
repair_state_target = kits achat fournisseur).

Sprint 14.85 (Augustin 2026-05-06) : remplace l'ancien champ unique
engine_location_warehouse_ready_id (droppe car pointait vers location
archivee) par le pool dynamique resolu via res.company helper
_engine_qty_repaired_for_product.
"""

import logging

from odoo import _, api, fields, models


_logger = logging.getLogger(__name__)


class ProductTemplateConstructible(models.Model):
    """Constructibilite ES temps reel sur le type de moteur recondit."""

    _inherit = "product.template"

    is_constructible = fields.Boolean(
        string="Assemblable maintenant",
        compute="_compute_constructibility",
        store=True,
        help=(
            "Vrai si tous les composants de la BOM moteur sont en stock "
            "suffisant dans le magasin recondit pour en assembler au moins un."
        ),
    )
    constructible_units = fields.Integer(
        string="Nb assemblables",
        compute="_compute_constructibility",
        store=True,
        help=(
            "Nombre de moteurs assemblables avec le stock recondit courant "
            "(limité par le composant le plus rare)."
        ),
    )
    constructibility_last_compute = fields.Datetime(
        string="Dernier calcul constructibilite",
        compute="_compute_constructibility",
        store=True,
        readonly=True,
        copy=False,
    )

    # ------------------------------------------------------------------
    # Compute
    # ------------------------------------------------------------------
    @api.depends("bom_ids", "bom_ids.bom_line_ids", "bom_ids.bom_line_ids.product_qty")
    def _compute_constructibility(self):
        """Calcule (is_constructible, constructible_units) pour chaque template.

        Regles cle :
          - Pas un moteur recondit -> False / 0.
          - Pas de BOM trouvee -> False / 0.
          - Pas d'etagere "ready" configuree sur la societe -> False / 0.
          - Sinon : on **deroule recursivement les BOM phantom** (Kits) via
            bom._explode() pour obtenir la liste PLATE des composants reels
            a verifier. Pour chaque composant plat, on calcule
            qty_available_ready / qty_required ; le min sur tous les composants
            = constructible_units. is_constructible vrai si min >= 1.
        """
        company = self.env.company
        # Sprint 14.85 : pool magasin dynamique (M2M) au lieu de l'ancien
        # champ engine_location_warehouse_ready_id (droppe).
        repaired_pool = company.engine_location_repaired_ids
        BomModel = self.env["engine.bom"]
        compute_date = fields.Datetime.now()

        for tmpl in self:
            tmpl.is_constructible = False
            tmpl.constructible_units = 0
            tmpl.constructibility_last_compute = compute_date

            if not tmpl.is_engine_recondit:
                continue
            if not repaired_pool:
                continue

            variant = tmpl.product_variant_id
            if not variant:
                continue
            bom_map = BomModel._bom_find(variant, company_id=company.id)
            bom = bom_map.get(variant)
            if not bom or not bom.bom_line_ids:
                continue

            # Deroule manuellement les BOM phantom (Kits) en liste plate.
            # Inliné v2.0 : ancien helper engine.dashboard._flatten_bom_phantom
            # supprimé. Sera remplacé par orderpoint natif en v2.9.
            flat_lines = self._flatten_bom_phantom(bom, qty=1.0)

            # Aggrege par product (un produit peut apparaitre plusieurs fois)
            agg_qty = {}
            for entry in flat_lines:
                pid = entry["product"].id
                agg_qty[pid] = agg_qty.get(pid, 0.0) + entry["qty"]

            min_units = None
            all_ok = True
            ProductProduct = self.env["product.product"]
            for pid, qty_required in agg_qty.items():
                if qty_required <= 0:
                    continue
                product = ProductProduct.browse(pid)
                qty_available = company._engine_qty_repaired_for_product(product)
                ratio = int(qty_available // qty_required) if qty_required else 0
                if ratio < 1:
                    all_ok = False
                if min_units is None or ratio < min_units:
                    min_units = ratio

            tmpl.constructible_units = max(min_units or 0, 0)
            tmpl.is_constructible = bool(all_ok and (min_units or 0) >= 1)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _flatten_bom_phantom(self, bom, qty=1.0):
        """Déroule récursivement les BOM phantom (Kits) en liste plate.

        Inliné v2.0 depuis l'ancien engine.dashboard. Retourne une liste de
        dicts {"product": product.product, "qty": float} où chaque ligne BOM
        de type 'phantom' est remplacée par les lignes de sa BOM enfant
        (multipliée par la qté parente).
        """
        BomModel = self.env["engine.bom"]
        out = []
        for line in bom.bom_line_ids:
            line_qty = qty * line.product_qty
            # Cherche une BOM enfant phantom pour ce produit
            child_map = BomModel._bom_find(
                line.product_id, company_id=line.company_id.id or None
            )
            child_bom = child_map.get(line.product_id)
            if child_bom and child_bom.type == "phantom":
                out.extend(self._flatten_bom_phantom(child_bom, qty=line_qty))
            else:
                out.append({"product": line.product_id, "qty": line_qty})
        return out

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------
    @api.model
    def _cron_precompute_constructibility(self):
        """Rafraichit la constructibilite stockee des moteurs recondit."""
        engines = self.search([("is_engine_recondit", "=", True)])
        if engines:
            engines._compute_constructibility()
