# -*- coding: utf-8 -*-
"""v19.0.36.87.0 (2026-05-31) — « BOM = pièces, process template = opérations »
(décision Augustin 2026-05-31).

Supprime les OPÉRATIONS DE ROUTING portées par les BOM engine (BOM moteur 72
op « Fabrication », BOM kits Culasse B1/B2/Bloc op 69/70/71). Avant : ces
opérations créaient les WO Fab/Rectif au action_confirm de la MO → doublon de
configuration avec le process template (qui porte déjà poste + picking type +
CQ + déplacement chariot sur chaque step).

Désormais (cf wizard launch v87.0) le WO est créé EXPLICITEMENT depuis le step
pour toutes les MO. action_confirm ne doit donc PLUS créer de WO depuis le
routing → on retire les opérations. Le bom_id reste sur les MO Fab/Rectif pour
la MATIÈRE (move_raw = consommation des pièces, move_finished = produit le
kit/moteur) ; seules les opérations de routing partent.

Cible : toutes les mrp.routing.workcenter dont le poste est en company 3
(= postes engine ; CHKEN n'a que de l'engine). Idempotent.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    ops = env["mrp.routing.workcenter"].search([
        ("workcenter_id.company_id", "=", 3),
    ])
    if not ops:
        _logger.info("[87.0] Aucune opération de routing engine à supprimer.")
        return
    # Défensif : délier les éventuels WO pointant ces opérations avant unlink
    # (FK operation_id). En base propre il n'y en a aucun, mais on sécurise.
    wos = env["mrp.workorder"].search([("operation_id", "in", ops.ids)])
    if wos:
        wos.write({"operation_id": False})
        _logger.info("[87.0] %s WO déliés de leur opération routing.", len(wos))
    names = ", ".join("%s/%s" % (o.bom_id.display_name or "?", o.name) for o in ops)
    count = len(ops)
    ops.unlink()
    _logger.info("[87.0] %s opération(s) de routing BOM engine supprimée(s) : %s",
                 count, names)
