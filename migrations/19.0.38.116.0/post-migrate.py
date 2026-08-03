"""v19.0.38.116.0 — Réception ACHATS en 2 étapes (séparation des rôles).

Le logisticien réceptionne le colis (Fournisseur→Réception), le magasinier le
range (Réception→Stock, étagère via putaway). On bascule les entrepôts des
sociétés moteur en two_steps (idempotent, only si one_step). cf
res.company._engine_ensure_two_step_reception. N'affecte pas la réception moteur
client (REC-MOT dédié) ni la fabrication.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    env["res.company"].search([])._engine_ensure_two_step_reception()
    _logger.info("[38.116] réception achats basculée en 2 étapes (sociétés moteur).")
