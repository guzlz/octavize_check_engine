from odoo import fields, models


class BarcodeRule(models.Model):
    _inherit = 'barcode.rule'

    # v19.0.38.160.0 (Lot 3b drop chariots) — valeur 'motor_chariot' RETIRÉE
    # (plus de chariot logiciel ni de code-barres chariot CHM-).
    type = fields.Selection(
        selection_add=[
            ('motor', 'Motor'),
            ('motor_subassembly', 'Motor Sub-Assembly'),
        ],
        ondelete={
            'motor': 'set default',
            'motor_subassembly': 'set default',
        },
    )
