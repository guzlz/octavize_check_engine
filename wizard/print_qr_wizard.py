from odoo import api, fields, models, _


class EngineMotorPrintQrWizard(models.TransientModel):
    _name = 'engine.motor.print.qr.wizard'
    _description = 'Wizard Impression QR Code Moteur'

    motor_ids = fields.Many2many(
        comodel_name='stock.lot',
        string='Moteurs',
        required=True,
    )
    label_quantity = fields.Integer(
        string='Quantité par moteur',
        default=1,
        help='Nombre d\'étiquettes à imprimer par moteur.',
    )

    @api.model
    def default_get(self, fields_list):
        """Pre-fill motor_ids from active_ids context."""
        res = super().default_get(fields_list)
        if self.env.context.get('active_model') in ('stock.lot', 'engine.motor'):
            active_ids = self.env.context.get('active_ids', [])
            if active_ids:
                res['motor_ids'] = [(6, 0, active_ids)]
        return res

    def action_print(self):
        """Generate and return the reception bundle report (fiche + code-barres
        + fiche OF). v19.0.38.234.0 — le QR label séparé est supprimé ; on
        réimprime le PDF condensé de réception pour les moteurs sélectionnés."""
        self.ensure_one()
        return self.env.ref(
            'octavize_check_engine.action_report_engine_reception_bundle'
        ).report_action(self.motor_ids)

    def action_print_and_close(self):
        """Print the QR label and close the wizard."""
        return self.action_print()
