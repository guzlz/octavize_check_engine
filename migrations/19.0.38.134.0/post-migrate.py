"""v19.0.38.134.0 — Cycle chariot↔magasin entre rectifs (spec Augustin 2026-06-07).

preparation_state ne dépend plus du flag engine_magasin_arrived (qui restait collé
après un retour en rectif → chariot affiché « en magasin » alors qu'il était
reparti). La colonne magasin dérive maintenant de la LOCALISATION réelle + de
l'état des opérations (rectif en cours, etc.).

preparation_state est stocké → Odoo ne le recalcule pas tout seul au changement de
logique. On nettoie le flag collé (chariots PAS physiquement au magasin) puis on
force le recompute pour que chaque chariot retombe dans la bonne colonne.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    chariots = env["stock.package"].search([
        ("chariot_type", "!=", False),
        ("state", "=", "in_use"),
    ])
    if not chariots:
        return
    # Nettoie le flag « arrivé magasin » resté collé pour les chariots qui ne sont
    # PLUS physiquement au magasin (repartis en rectif). Le flag n'est plus lu par
    # le compute, mais on le remet en cohérence avec la réalité.
    stale = chariots.filtered(
        lambda c: c.engine_magasin_arrived and not c._engine_is_at_magasin()
    )
    if stale:
        stale.engine_magasin_arrived = False
        _logger.info(
            "[38.134] engine_magasin_arrived nettoyé sur %s chariot(s) collé(s).",
            len(stale),
        )
    chariots._compute_preparation_state()
    chariots.flush_recordset(["preparation_state"])
    _logger.info(
        "[38.134] preparation_state recalculé pour %s chariot(s).",
        len(chariots),
    )
