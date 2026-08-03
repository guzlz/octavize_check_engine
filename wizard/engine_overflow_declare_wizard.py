# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class EngineOverflowDeclareWizard(models.TransientModel):
    """Déclaration d'une pièce en trop trouvée au démontage ES."""

    _name = "engine.overflow.declare.wizard"
    _description = "Déclarer pièce en trop (ES)"

    dossier_id = fields.Many2one(
        "engine.dossier",
        string="Dossier",
        required=True,
        default=lambda self: self.env.context.get("default_dossier_id"),
        readonly=True,
    )
    product_id = fields.Many2one(
        "product.product",
        string="Pièce",
        required=True,
    )
    quantity = fields.Float(
        string="Quantité",
        default=1.0,
        required=True,
    )
    description = fields.Text(string="Description")
    motif = fields.Selection(
        selection=[
            ("not_in_bom", "Hors BOM"),
            ("damaged", "Endommagée"),
            ("duplicate", "Doublon"),
            ("other", "Autre"),
        ],
        string="Motif",
        required=True,
        default="not_in_bom",
    )

    @api.constrains("quantity")
    def _check_quantity_positive(self):
        for wiz in self:
            if wiz.quantity <= 0:
                raise UserError(_("La quantité doit être strictement positive."))

    def action_declare(self):
        self.ensure_one()
        company = self.env.company
        overflow_loc = company.engine_location_overflow_id
        disassembly_loc = company.engine_location_disassembly_bench_id
        if not overflow_loc:
            raise UserError(_("L'emplacement 'Overflow Buffer' n'est pas configuré sur la société."))
        if not disassembly_loc:
            raise UserError(_("L'emplacement 'Disassembly Bench' n'est pas configuré sur la société."))

        lot = False
        if self.product_id.tracking != "none":
            lot = self.env["stock.lot"].create({
                "product_id": self.product_id.id,
                "company_id": company.id,
            })

        # v19.0.31.0.50 : pose company_id explicite + with_company().
        move_vals = {
            "product_id": self.product_id.id,
            "product_uom_qty": self.quantity,
            "product_uom": self.product_id.uom_id.id,
            "location_id": disassembly_loc.id,
            "location_dest_id": overflow_loc.id,
            "company_id": company.id,
        }
        move = self.env["stock.move"].with_company(company).create(move_vals)
        move._action_confirm()
        if lot:
            for ml in move.move_line_ids:
                ml.lot_id = lot.id

        self.dossier_id.message_post(
            body=_(
                "Pièce en trop déclarée : %(prod)s (qty %(qty)s) — motif : %(motif)s. %(desc)s",
                prod=self.product_id.display_name,
                qty=self.quantity,
                motif=dict(self._fields["motif"].selection).get(self.motif),
                desc=self.description or "",
            ),
            subtype_xmlid="mail.mt_note",
        )

        return {
            "type": "ir.actions.act_window",
            "name": _("Pièces en trop — Overflow"),
            "res_model": "stock.move",
            "view_mode": "list,form",
            "domain": [("location_dest_id", "=", overflow_loc.id)],
            "target": "current",
        }
