# -*- coding: utf-8 -*-
"""v19.0.38.251.0 (2026-06-10) — Drop du rapport custom « planche A4 étiquettes
pièces » (reports/engine_lot_labels_sheet.xml, v38.230) : remplacé par le rapport
NATIF stock.action_report_lot_label (R3 natif > custom). Le custom rendait les
codes-barres via une URL /report/barcode en <img> que wkhtmltopdf ne résolvait
pas → cases vides à l'impression.

Purge des ir.model.data + records cibles des 3 xmlids retirés du fichier supprimé
(action de rapport, template QWeb=ir.ui.view, paperformat), sinon records stale en
DB (cf [[feedback_odoo19_drop_field_stale_view]]). Pur SQL idempotent.
"""
import logging

_logger = logging.getLogger(__name__)

MODULE = "octavize_check_engine"

STALE_XMLIDS = (
    "action_lot_labels_sheet",      # ir.actions.report
    "lot_labels_sheet",             # ir.ui.view (template QWeb)
    "paperformat_lot_labels_a4",    # report.paperformat
)

MODEL_TABLE = {
    "ir.ui.view": "ir_ui_view",
    "ir.actions.report": "ir_act_report_xml",
    "report.paperformat": "report_paperformat",
}


def migrate(cr, version):
    for name in STALE_XMLIDS:
        cr.execute(
            "SELECT id, model, res_id FROM ir_model_data "
            "WHERE module = %s AND name = %s",
            (MODULE, name),
        )
        row = cr.fetchone()
        if not row:
            _logger.info("[38.251] xmlid %s.%s : déjà absent.", MODULE, name)
            continue
        imd_id, model, res_id = row
        table = MODEL_TABLE.get(model)
        if table:
            cr.execute("DELETE FROM %s WHERE id = %%s" % table, (res_id,))
            _logger.info(
                "[38.251] %s.%s : record %s(%s) supprimé (%s ligne).",
                MODULE, name, model, res_id, cr.rowcount,
            )
        cr.execute("DELETE FROM ir_model_data WHERE id = %s", (imd_id,))
