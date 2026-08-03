# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).
"""Plan 02 ES - Job 2 : wizard de confirmation pour la livraison immediate.

Override commercial (etape 3bis du plan ES) : si le commercial declenche
manuellement la livraison du moteur recondit avant que le moteur ancien
client n'ait ete receptionne, on affiche une modal d'avertissement.
"""

from odoo import _, fields, models
from odoo.exceptions import UserError


class EngineEsEarlyDeliveryConfirmWizard(models.TransientModel):
    _name = "engine.es.early.delivery.confirm.wizard"
    _description = "ES Early Delivery Confirmation Wizard"

    dossier_id = fields.Many2one(
        "engine.dossier",
        string="Dossier",
        required=True,
        readonly=True,
    )
    partner_id = fields.Many2one(
        related="dossier_id.partner_id",
        string="Client",
        readonly=True,
    )
    motor_model_id = fields.Many2one(
        related="dossier_id.motor_model_id",
        string="Modele moteur",
        readonly=True,
    )
    warning_message = fields.Char(
        compute="_compute_warning_message",
    )

    def _compute_warning_message(self):
        for rec in self:
            rec.warning_message = _(
                "Le moteur du client n'a pas encore ete receptionne, "
                "souhaitez-vous tout de meme livrer le moteur reconditionne ?"
            )

    def action_confirm(self):
        self.ensure_one()
        if not self.dossier_id:
            raise UserError(_("Aucun dossier lie au wizard."))
        picking = self.dossier_id._create_es_delivery_picking()
        if not picking:
            return {"type": "ir.actions.act_window_close"}
        return {
            "type": "ir.actions.act_window",
            "name": _("Livraison moteur ES"),
            "res_model": "stock.picking",
            "res_id": picking.id,
            "view_mode": "form",
            "target": "current",
        }
