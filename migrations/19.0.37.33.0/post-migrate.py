# -*- coding: utf-8 -*-
"""v19.0.37.33.0 (go-live P0-D) — Désactive les étapes de scan obsolètes.

Les engine.scan.step en base portent des références MORTES (module historique
`grev_od_engine_core.*` d'avant le renommage, conservées car le seed est
noupdate=1 et n'a jamais réécrit les records existants) et des concepts droppés
(Métrologie/QC séparés, chariot extraction, validation du picking d'arrivée
incompatible avec le chariot immobile). Un scan via l'app Barcode native pouvait
matcher une de ces steps et planter (ValueError _for_xml_id) ou ouvrir un wizard
inexistant devant l'opérateur.

Pour le go-live, le scan métier est hors périmètre (formation sans scan ; le
scan du dashboard passe par resolve_barcode, indépendant des steps). On désactive
donc toutes les steps. Le seed étant noupdate=1, la désactivation n'est PAS
écrasée à l'upgrade. Re-seed propre sur stock_barcode_mrp natif = phase 2.

Idempotent.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Step = env["engine.scan.step"]
    if "active" not in Step._fields:
        _logger.info("[37.33.0] engine.scan.step sans champ active — skip.")
        return
    steps = Step.with_context(active_test=False).search([("active", "=", True)])
    if steps:
        steps.write({"active": False})
        _logger.info("[37.33.0] %s engine.scan.step désactivées.", len(steps))
    else:
        _logger.info("[37.33.0] Aucune engine.scan.step active — rien à faire.")
