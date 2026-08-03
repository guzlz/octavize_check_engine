# Part of Octavize CHECK ENGINE.
"""v19.0.38.53.0 — Normalise le nom des modèles de contrôle « valorisation »
rattachés à un produit : « RT » + nom de la variante (nouveau compute
_compute_template_name). Le champ name étant computed-EDITABLE, Odoo ne le
recalcule pas tout seul à l'upgrade → on force le recompute ici. Les modèles
STANDARD (sans product_id) ne sont pas touchés (compute n'assigne rien).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    tpls = env["engine.control.template"].search([
        ("control_type_code", "=", "valorisation"),
        ("product_id", "!=", False),
    ])
    if not tpls:
        return
    tpls.invalidate_recordset(["name"])
    tpls._compute_template_name()
    tpls.flush_recordset(["name"])
    _logger.info(
        "[38.53.0] %s modèle(s) de contrôle valorisation renommé(s) « RT <produit> »",
        len(tpls),
    )
