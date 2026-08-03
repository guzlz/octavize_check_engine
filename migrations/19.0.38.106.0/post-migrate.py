"""v19.0.38.106.0 — Purge catch-all « assemblage » SUR TOUTES les sessions.

La purge 38.105 épargnait les sessions validées/annulées. Mais ces lignes
catch-all « sous-ensemble assemblé » (Culasse assemblée, Short bloc) sont des
pièces FANTÔMES (jamais sur le chariot après démontage) — elles polluent aussi
les sessions déjà validées. Leur verdict était « keep » (sans effet dispatch),
donc les retirer ne change aucun reconditionnement : on nettoie partout.
Idempotent.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Bom = env["engine.bom"]
    Line = env["engine.control.line"]
    catchall_lines = Line.search([
        ("is_catchall", "=", True),
        ("display_type", "=", False),
        ("product_id", "!=", False),
    ])
    to_remove = Line.browse()
    for line in catchall_lines:
        product = line.product_id
        company_id = line.session_id.company_id.id or env.company.id
        try:
            sub = Bom._bom_find(product, company_id=company_id).get(product)
        except Exception:  # noqa: BLE001
            sub = False
        if sub and sub.bom_line_ids:
            to_remove |= line
    if to_remove:
        n = len(to_remove)
        to_remove.unlink()
        _logger.info(
            "[38.106] %s ligne(s) catch-all « assemblage » purgée(s) "
            "(tous états).", n,
        )
    else:
        _logger.info("[38.106] aucune ligne catch-all assemblage à purger.")
