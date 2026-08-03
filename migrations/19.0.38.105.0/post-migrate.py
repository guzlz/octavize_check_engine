"""v19.0.38.105.0 — Purge des lignes catch-all « sous-ensemble assemblé ».

Le catch-all des sessions de valorisation listait aussi les NŒUDS D'ASSEMBLAGE
(Culasse assemblée B1/B2, Short bloc…) qui n'existent PAS sur le chariot après
démontage (éclatés en feuilles). Corrigé à la source (_create_session_lines_from
_template), mais les sessions DÉJÀ ouvertes portent encore ces lignes. On les
retire des sessions non clôturées (un produit avec sous-BOM = assemblage).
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
        ("session_id.state", "not in", ("validated", "cancelled")),
    ])
    to_remove = Line.browse()
    for line in catchall_lines:
        product = line.product_id
        company_id = (
            line.session_id.company_id.id or env.company.id
        )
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
            "[38.105] %s ligne(s) catch-all « assemblage » purgée(s).", n,
        )
    else:
        _logger.info("[38.105] aucune ligne catch-all assemblage à purger.")
