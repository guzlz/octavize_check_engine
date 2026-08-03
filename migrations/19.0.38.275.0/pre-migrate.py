# -*- coding: utf-8 -*-
"""v19.0.38.275.0 — Bascule étiquette sous-ensemble : faux-zebra PDF → vrai ZPL.

Le rapport `action_subassembly_label_zebra` (même xmlid) passe de qweb-pdf
(paperformat 62×40 rendu wkhtmltopdf) à qweb-text (flux ZPL natif ^XA…^XZ,
50×30 mm). Le record ir.actions.report est mis à jour en place par le rechargement
du fichier de data (même xmlid). Reste à purger le paperformat seedé qui n'est
plus déclaré dans le XML (sinon ir.model.data orphelin + paperformat mort en DB).

On dénoue d'abord la FK ir.actions.report.paperformat_id → paperformat à supprimer
(au cas où le reload n'a pas encore réécrit le report) pour éviter un blocage FK.
Idempotent.
"""
import logging

_logger = logging.getLogger(__name__)

STALE_XMLID = "paperformat_subassembly_zebra_62x40"


def migrate(cr, version):
    cr.execute(
        "SELECT res_id FROM ir_model_data "
        "WHERE module = 'octavize_check_engine' AND name = %s",
        (STALE_XMLID,),
    )
    row = cr.fetchone()
    if not row:
        _logger.info("[v275] paperformat %s déjà absent — rien à purger.", STALE_XMLID)
        return
    pf_id = row[0]

    # Dénoue la FK des rapports qui pointaient encore ce paperformat.
    # Table SQL = ir_act_report_xml (le modèle ORM est ir.actions.report).
    cr.execute(
        "UPDATE ir_act_report_xml SET paperformat_id = NULL "
        "WHERE paperformat_id = %s",
        (pf_id,),
    )
    # Supprime le paperformat puis son pointeur ir.model.data.
    cr.execute("DELETE FROM report_paperformat WHERE id = %s", (pf_id,))
    cr.execute(
        "DELETE FROM ir_model_data "
        "WHERE module = 'octavize_check_engine' AND name = %s",
        (STALE_XMLID,),
    )
    _logger.info(
        "[v275] paperformat %s (id=%s) purgé + FK rapports dénouée (bascule ZPL).",
        STALE_XMLID, pf_id,
    )
