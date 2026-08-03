# -*- coding: utf-8 -*-
"""v19.0.36.79.0 (2026-05-31) — Suppression de la vue orpheline Usinage.

Le fichier views/engine_dossier_usinage_views.xml et le modèle
engine_dossier_usinage.py (2 méthodes mortes) + les champs show_button_usinage_*
ont été supprimés (code mort). Mais le record ir.ui.view
`view_engine_dossier_form_usinage` (qui héritait le form dossier et ajoutait
les 2 champs show_button_usinage_* en invisible) persiste en DB avec son arch
STALE → la validation combinée du form engine.dossier échoue sur le champ
disparu, AVANT que le nettoyage des données orphelines ne s'exécute.

On supprime donc la vue orpheline (et toute vue résiduelle référençant ces
champs) en pré-migration, avant toute validation.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    view = env.ref(
        "octavize_check_engine.view_engine_dossier_form_usinage",
        raise_if_not_found=False,
    )
    if view:
        _logger.info("[79.0 pre] suppression vue orpheline Usinage (id %s).", view.id)
        view.unlink()

    # Belt-and-suspenders : toute autre vue référençant encore les champs morts.
    stale = env["ir.ui.view"].search([
        "|",
        ("arch_db", "like", "show_button_usinage_skip"),
        ("arch_db", "like", "show_button_usinage_create_delivery"),
    ])
    if stale:
        _logger.info("[79.0 pre] suppression %s vue(s) stale show_button_usinage : %s",
                     len(stale), stale.ids)
        stale.unlink()
