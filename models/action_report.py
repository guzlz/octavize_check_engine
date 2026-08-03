# -*- coding: utf-8 -*-
from collections import OrderedDict
from zlib import error as zlib_error

from odoo import api, fields, models, _
from odoo.exceptions import UserError
from odoo.tools import pdf


class IrActionsReport(models.Model):
    _inherit = 'ir.actions.report'

    def _is_invoice_report(self, report_ref):
        result = False
        try:
            report = self._get_report(report_ref)
            result = (report.is_invoice_report and report.model == 'account.move') or report.report_name == 'account.report_invoice'
        except Exception as e:
            pass
        return result