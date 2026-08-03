# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class EngineWarrantyProblemWizard(models.TransientModel):
    """Plan 04 §3.3 - wizard 'Problème trouvé' sur WO Démontage Garantie."""

    _name = "engine.warranty.problem.wizard"
    _description = "Identification de la pièce fautive (Garantie)"

    dossier_id = fields.Many2one(
        "engine.dossier",
        string="Dossier",
        required=True,
        default=lambda self: self.env.context.get("default_dossier_id"),
        readonly=True,
    )
    available_lot_ids = fields.Many2many(
        "stock.lot",
        compute="_compute_available_lot_ids",
        string="Lots démontés disponibles",
    )
    piece_identified_id = fields.Many2one(
        "stock.lot",
        string="Pièce fautive identifiée",
        required=True,
        domain="[('id', 'in', available_lot_ids)]",
    )
    cause_identified = fields.Text(
        string="Cause identifiée",
        required=True,
    )

    @api.depends("dossier_id")
    def _compute_available_lot_ids(self):
        # v19.0.38.171.0 — réf morte chariot retirée (stock.package.dossier_id
        # droppé v38.160). Les lots disponibles = lots produits/consommés par les
        # OF du dossier (pièces démontées au WIP, owner client), plus de chariot.
        for wiz in self:
            lots = self.env["stock.lot"]
            if not wiz.dossier_id:
                wiz.available_lot_ids = lots
                continue
            for prod in wiz.dossier_id.production_ids:
                lots |= prod.move_ids.mapped("lot_ids")
            wiz.available_lot_ids = lots

    def action_confirm(self):
        self.ensure_one()
        if not self.dossier_id:
            raise UserError(_("Aucun dossier associé au wizard."))
        self.dossier_id.write({
            "piece_identified_id": self.piece_identified_id.id,
            "cause_identified": self.cause_identified,
            "partial_disassembly": True,
            "state": "cq_demontage",
        })
        self.dossier_id.message_post(
            body=_(
                "Problème trouvé : pièce fautive %(lot)s — cause : %(cause)s.",
                lot=self.piece_identified_id.display_name,
                cause=self.cause_identified,
            ),
            subtype_xmlid="mail.mt_note",
        )
        return {
            "type": "ir.actions.act_window",
            "res_model": "engine.dossier",
            "res_id": self.dossier_id.id,
            "view_mode": "form",
            "target": "current",
        }
