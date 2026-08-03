from odoo import models, fields, api, _
from odoo.tools.safe_eval import safe_eval

class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    product_line_domain_ids = fields.Many2many('product.product',relation='product_product_sale_order_line_domain_rel' ,compute="_get_product_line_domain")
    product_template_line_domain_ids = fields.Many2many('product.template',relation='product_template_product_sale_order_line_domain_rel' ,compute="_get_product_line_domain")

    # v28.0.13 (2026-05-16) : flag pour les lignes ajoutées par
    # engine.control.session._apply_business_effects_diag (sections
    # Remplacement / Réparation). Ces lignes référencent les produits
    # stockables de la BOM moteur pour les analyses de vente, mais elles
    # NE doivent PAS déclencher la création de pickings de livraison
    # client — les pièces sont consommées en interne par le WO Fabrication
    # via le chariot matching, pas expédiées.
    is_engine_replacement = fields.Boolean(
        string="Pièce de remplacement engine (informatif)",
        default=False,
        copy=False,
        help="La pièce ne déclenche aucune livraison : elle est consommée "
             "en interne par la fabrication. La ligne ne sert qu'à facturer "
             "et au reporting des ventes.",
    )

    # v19.0.33.0.63 (C3) — Flag pour exclure une ligne SO du discount
    # automatique 100% appliqué sur les SO GARANTIE. Permet de facturer
    # une intervention hors-garantie identifiée à l'atelier (ex: pièce
    # cassée par usure client, pas couverte par la garantie M9).
    engine_hors_garantie = fields.Boolean(
        string="Hors garantie (facturable)",
        default=False,
        copy=False,
        help="Exclut cette ligne de la remise 100 % des devis Garantie : "
             "elle reste facturée au client (intervention hors garantie).",
    )

    # v19.0.38.85.0 — Indicateur d'aide à la décision (PAS d'auto-prix).
    # Croise le palier de garantie du dossier avec la catégorie de couverture
    # M9 du produit (product.template.warranty_cost_category) via la matrice
    # engine.warranty.coverage. PUREMENT informatif : aucun effet sur le prix
    # ni la remise (décision verrouillée 2026-05-29, GAR-L1). Non stocké.
    warranty_coverage_state = fields.Selection(
        selection=[
            ("covered", "Couvert garantie"),
            ("not_covered", "Hors couverture"),
            ("unknown", "À vérifier"),
        ],
        string="Couverture garantie",
        compute="_compute_warranty_coverage_state",
    )

    @api.depends(
        "order_id.type_OF",
        "order_id.dossier_id.warranty_tier_id",
        "product_id",
    )
    def _compute_warranty_coverage_state(self):
        Coverage = self.env["engine.warranty.coverage"]
        for line in self:
            line.warranty_coverage_state = "unknown"
            order = line.order_id
            if not order or order.type_OF != "GARANTIE":
                continue
            tier = order.dossier_id.warranty_tier_id if order.dossier_id else False
            category = line.product_id.product_tmpl_id.warranty_cost_category
            if not tier or not category:
                continue
            rule = Coverage.search(
                [
                    ("tier_id", "=", tier.id),
                    ("category_op", "=", category),
                    ("category_piece_id", "=", False),
                ],
                limit=1,
            )
            if rule:
                line.warranty_coverage_state = (
                    "covered" if rule.covered else "not_covered"
                )

    def _action_launch_stock_rule(self, previous_product_uom_qty=False):
        """v28.0.13 — skip le procurement pour les lignes
        is_engine_replacement=True (consommées par le WO Fabrication via
        chariot matching).
        """
        bypassed = self.filtered("is_engine_replacement")
        if bypassed:
            self = self - bypassed
        if not self:
            return True
        return super()._action_launch_stock_rule(
            previous_product_uom_qty=previous_product_uom_qty,
        )

    @api.depends("product_id","order_id","order_id.product_line_domain")
    def _get_product_line_domain(self):
        """Compute allowed products on sale order lines from the order-level domain string."""
        Product = self.env["product.product"]
        for record in self:
            domain = []
            order = record.order_id

            if order and order.product_line_domain:
                try:
                    domain = safe_eval(order.product_line_domain)
                    if not isinstance(domain, (list, tuple)):
                        # Safety: ignore malformed values.
                        domain = []
                except Exception:
                    # In case of invalid domain expression, fall back to empty.
                    domain = []

            # Si aucun domaine valide n'est défini, retourner tous les produits.
            search_domain = domain or []
            products = Product.search(search_domain)
            product_ids = products.ids

            record.product_line_domain_ids = [(6, 0, product_ids)]
            product_template_ids = products.mapped('product_tmpl_id').ids
            record.product_template_line_domain_ids = [(6, 0, product_template_ids)]