# -*- coding: utf-8 -*-
"""v19.0.38.281.0 — Étiquette sous-ensemble : retour PDF (v280) → ZPL Browser Print.

Le rapport `action_subassembly_label_zebra` (même xmlid) repasse de qweb-pdf
(paperformat 50×30) à qweb-text (flux ZPL ^XA…^XZ). Le record ir.actions.report
est mis à jour en place par le rechargement du fichier de data. Reste à purger le
paperformat 50×30 seedé en v280, retiré du XML en v281 (sinon ir.model.data
orphelin + paperformat mort).

On dénoue d'abord la FK ir_act_report_xml.paperformat_id (table SQL = ir_act_report_xml,
modèle ORM = ir.actions.report) pour éviter un blocage FK. Idempotent.
"""
import logging

_logger = logging.getLogger(__name__)

STALE_XMLID = "paperformat_subassembly_zebra_50x30"


def migrate(cr, version):
    cr.execute(
        "SELECT res_id FROM ir_model_data "
        "WHERE module = 'octavize_check_engine' AND name = %s",
        (STALE_XMLID,),
    )
    row = cr.fetchone()
    if not row:
        _logger.info("[v281] paperformat %s déjà absent — rien à purger.", STALE_XMLID)
        return
    pf_id = row[0]

    cr.execute(
        "UPDATE ir_act_report_xml SET paperformat_id = NULL WHERE paperformat_id = %s",
        (pf_id,),
    )
    cr.execute("DELETE FROM report_paperformat WHERE id = %s", (pf_id,))
    cr.execute(
        "DELETE FROM ir_model_data "
        "WHERE module = 'octavize_check_engine' AND name = %s",
        (STALE_XMLID,),
    )
    _logger.info(
        "[v281] paperformat %s (id=%s) purgé + FK rapport dénouée (retour ZPL).",
        STALE_XMLID, pf_id,
    )
