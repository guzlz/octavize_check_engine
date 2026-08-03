# -*- coding: utf-8 -*-
"""Post-migrate v19.0.38.57.0 — purge du cruft « Matrice tarifaire ».

L'ancien drop de `engine.tariff` (migration 19.0.36.61.0) a supprimé le modèle
mais a laissé l'action fenêtre (res_model='engine.tariff') et le menu qui la
cible — tous deux SANS xmlid (créés à la main / par migration), donc non
nettoyés par l'orphan-cleanup du module. Résultat : un item « Matrice tarifaire »
en vrac sous Réglages qui pointe vers un modèle inexistant (clic → erreur).

On purge action + menus pendants. Idempotent (no-op si déjà propre, ex. install
fraîche prod où ce cruft n'a jamais existé)."""

import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    actions = env["ir.actions.act_window"].search(
        [("res_model", "=", "engine.tariff")],
    )
    menus = env["ir.ui.menu"]
    for act in actions:
        menus |= env["ir.ui.menu"].search(
            [("action", "=", "ir.actions.act_window,%d" % act.id)],
        )
    n_menus, n_actions = len(menus), len(actions)
    menus.unlink()
    actions.unlink()
    _logger.info(
        "[v38.57.0] purge cruft engine.tariff : %s menu(s) + %s action(s) "
        "supprimé(s).", n_menus, n_actions,
    )
