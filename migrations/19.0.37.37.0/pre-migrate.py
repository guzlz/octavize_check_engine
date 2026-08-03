# Part of Octavize CHECK ENGINE.
"""v19.0.37.37.0 — Purge des 3 wizards morts.

Modèles supprimés (orphelins, aucun appelant — audit dette P2) :
  - engine.usinage.piece.scan.wizard (bouton retiré v33.0.67, doublon réception D1)
  - engine.sandblasting.schedule.wizard
  - engine.rectif.finish.wizard

On supprime ICI (pre-migrate, ancien registre encore chargé) les vues + l'action
qui pointent vers ces modèles, AVANT que le nouveau code (qui ne déclare plus ces
modèles) ne se charge. Sinon une vue dont le modèle n'existe plus peut faire
échouer la validation au load (cf feedback_odoo19_drop_field_stale_view, m'a
piégé 3×). La désinstallation des fichiers .py/_views.xml + lignes ACL/manifest
est faite côté code ; le nettoyage orphan d'Odoo s'occupe du reste (ir.model,
ir.model.access).
"""
from odoo import SUPERUSER_ID, api

_STALE_XMLIDS = [
    "octavize_check_engine.engine_usinage_piece_scan_wizard_form_view",
    "octavize_check_engine.engine_usinage_piece_scan_wizard_action",
    "octavize_check_engine.view_engine_sandblasting_schedule_wizard_form",
    "octavize_check_engine.view_engine_rectif_finish_wizard_form",
]


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    for xmlid in _STALE_XMLIDS:
        rec = env.ref(xmlid, raise_if_not_found=False)
        if rec:
            rec.unlink()
