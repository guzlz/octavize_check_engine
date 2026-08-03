# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).

from odoo import fields, models


class EngineWarrantyTier(models.Model):
    """Plan 07 §2.3 — Niveaux de garantie M9 Porsche.

    3 niveaux : Start (inclus), Drive (banc moteur), Power (centre agréé).
    Référencé par engine.dossier (futur) et par le certificat M9.
    """

    _name = "engine.warranty.tier"
    _description = "Niveau de garantie M9"
    _order = "duration_months"

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, size=10)
    company_id = fields.Many2one(
        "res.company",
        string="Société",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    duration_months = fields.Integer(
        string="Durée (mois)",
        required=True,
    )
    price_included = fields.Boolean(
        string="Inclus dans le prix de base",
        default=False,
    )
    extra_price_incl_tax = fields.Float(
        string="Surcoût TTC (€)",
        digits=(12, 2),
    )
    description = fields.Text(translate=True)
    conditions_html = fields.Html(translate=True)
    active = fields.Boolean(default=True)

    _sql_constraints = [
        ("code_unique", "unique(code)", "Code de garantie déjà utilisé."),
    ]
