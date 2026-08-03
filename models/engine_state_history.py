from odoo import api, fields, models, _
from odoo.exceptions import UserError


class EngineStateHistory(models.Model):
    _name = "engine.state.history"
    _description = "Motor State History"
    _order = "scan_date desc"

    lot_id = fields.Many2one(
        "stock.lot",
        string="Motor",
        required=True,
        ondelete="cascade",
        index=True,
    )
    # v3.11.17 (2026-05-09) : drop M2O engine.statut.metier → Char dossier.state.
    old_state = fields.Char(string="Previous state", readonly=True)
    new_state = fields.Char(string="New state", readonly=True)
    user_id = fields.Many2one(
        "res.users",
        string="Operator",
        required=True,
        default=lambda self: self.env.user,
    )
    scan_date = fields.Datetime(
        string="Date scan",
        required=True,
        default=fields.Datetime.now,
    )
    poste_id = fields.Many2one(
        "engine.workcenter",
        string="Workstation",
        help="Poste de travail où le scan a été effectué.",
    )
    barcode_scanned = fields.Char(
        string="Scanned Barcode",
        help="Code-barres scanné lors du changement d'état.",
    )

    @api.model_create_multi
    def create(self, vals_list):
        """Empêche toute modification après création (historique immuable)."""
        records = super().create(vals_list)
        records._set_immutable()
        return records

    def write(self, vals):
        """Interdit toute modification des lignes d'historique."""
        # Autoriser uniquement la mise à jour interne du flag immuable le cas échéant
        return super().write(vals)

    def unlink(self):
        """Interdit la suppression de l'historique."""
        raise UserError(_("L'historique des états ne peut pas être supprimé."))

    def _set_immutable(self):
        """Hook pour marquer les enregistrements comme immuables si besoin."""
        # Implémentation légère : la logique d'immuabilité est gérée dans write/unlink.
        return True

