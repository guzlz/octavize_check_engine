# Part of Octavize CHECK ENGINE.
"""v19.0.38.85.0 — Wizard « Ajouter des pièces optionnelles » (chemises) au poste.

Ouvert depuis une opération de reconditionnement (typiquement le rectif bloc). Liste
les composants OPTIONNELS de la nomenclature du kit de l'opération
(engine.bom.line.optional, ex. chemises de bloc) et laisse l'opérateur — le
rectifieur, l'expert qui décide de chemiser — saisir la quantité réellement posée.
À la validation, délègue à engine.refurbish.order.engine_add_optional_parts :
consommation depuis le MAGASIN (hors chariot). Pas de facturation : les chemises
sont incluses dans le forfait service ; elles entrent dans le coût moteur.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class EngineAddOptionalPartWizard(models.TransientModel):
    _name = "engine.refurbish.add.optional.wizard"
    _description = "Ajouter des pièces optionnelles (chemises)"

    operation_id = fields.Many2one(
        "engine.refurbish.operation", string="Opération",
        required=True, readonly=True,
    )
    refurbish_order_id = fields.Many2one(
        related="operation_id.refurbish_order_id", string="OF", readonly=True,
    )
    line_ids = fields.One2many(
        "engine.refurbish.add.optional.wizard.line", "wizard_id",
        string="Pièces optionnelles",
    )

    @api.model
    def default_get(self, fields_list):
        defaults = super().default_get(fields_list)
        op_id = (
            defaults.get("operation_id")
            or self.env.context.get("default_operation_id")
            or self.env.context.get("active_id")
        )
        op = self.env["engine.refurbish.operation"].browse(op_id)
        if not op.exists():
            return defaults
        defaults["operation_id"] = op.id
        defaults["line_ids"] = self._build_lines_for_operation(op)
        return defaults

    @api.model
    def _build_lines_for_operation(self, op):
        """Lignes = composants OPTIONNELS de la BOM du kit de l'opération.

        v19.0.38.178.0 — pilotage par verdict : on n'ouvre ce wizard qu'au
        rectif du sous-ensemble (bloc), donc le bloc a un verdict repair/replace
        (sinon il ne serait pas rectifié). La quantité SUGGÉRÉE = quantité de la
        nomenclature (chemises attendues). La quantité posée reste à 0 par
        défaut (anti sur-conso) : le rectifieur applique la suggestion en 1 clic
        si les chemises montées sont absentes/HS, ou laisse 0 s'il les garde."""
        kit = op.kit_product_id
        if not kit:
            return []
        company_id = (op.company_id or self.env.company).id
        bom = self.env["engine.bom"]._engine_bom_find(kit, company_id=company_id)
        if not bom:
            return []
        return [
            (0, 0, {
                "product_id": bl.product_id.id,
                "qty": 0.0,
                "qty_suggested": bl.product_qty or 0.0,
            })
            for bl in bom.bom_line_ids.filtered("optional")
            if bl.product_id
        ]

    def action_take_suggested(self):
        """Reporte la quantité suggérée (nomenclature) sur la quantité posée —
        cas « chemises montées absentes/HS, on repose le jeu complet »."""
        self.ensure_one()
        for line in self.line_ids:
            line.qty = line.qty_suggested
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }

    def action_confirm(self):
        self.ensure_one()
        parts = [(line.product_id, line.qty)
                 for line in self.line_ids if line.qty > 0]
        if not parts:
            raise UserError(_(
                "Saisis une quantité (> 0) sur au moins une pièce à poser "
                "(ou « Reprendre la suggestion » si les chemises sont à remplacer)."
            ))
        self.operation_id.refurbish_order_id.engine_add_optional_parts(parts)
        return {"type": "ir.actions.act_window_close"}


class EngineAddOptionalPartWizardLine(models.TransientModel):
    _name = "engine.refurbish.add.optional.wizard.line"
    _description = "Ligne pièce optionnelle à poser"

    wizard_id = fields.Many2one(
        "engine.refurbish.add.optional.wizard",
        required=True, ondelete="cascade",
    )
    product_id = fields.Many2one(
        "product.product", string="Pièce", required=True, readonly=True,
    )
    qty = fields.Float(string="Quantité posée", default=0.0)
    qty_suggested = fields.Float(
        string="Suggérée (nomenclature)", readonly=True,
        help="Quantité attendue de la nomenclature du kit. Suggestion à reposer "
             "si les chemises montées sont absentes ou HS.",
    )
    qty_available = fields.Float(
        string="Dispo magasin", compute="_compute_qty_available",
        help="Quantité libre de cette pièce au magasin (réassort si insuffisant).",
    )

    @api.depends("product_id", "wizard_id.refurbish_order_id")
    def _compute_qty_available(self):
        for line in self:
            company = line.wizard_id.refurbish_order_id.company_id
            magasin = getattr(company, "engine_location_magasin_id", False)
            if magasin and line.product_id:
                line.qty_available = line.product_id.with_context(
                    location=magasin.id
                ).free_qty
            else:
                line.qty_available = 0.0
