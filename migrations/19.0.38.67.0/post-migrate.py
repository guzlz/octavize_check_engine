# -*- coding: utf-8 -*-
"""Post-migrate v19.0.38.67.0 — refonte paramétrage des TYPES de contrôle.

Inc 1 (fondation config) de la remise en état UX des contrôles :
A. Backfill des nouveaux champs de déclenchement (trigger_step / trigger_subassembly
   / for_*) sur les 7 types existants. Nécessaire car le data XML est noupdate=1
   (les records existants ne sont PAS réécrits à l'upgrade ; seule une install
   fraîche les crée avec ces valeurs).
B. Drop des 4 colonnes mortes remplacées (trigger / workcenter_id /
   include_stabilots / require_validated_to_finish_wo) — plus aucun lecteur
   (Python ni JS), retirées du modèle + du form dans le même commit.
C. Purge des 2 menus + actions cassés pointant vers des modèles droppés
   (engine.control.category « Catégories », engine.control.tolerance
   « Tolérances par moteur ») — clic = erreur.
"""

import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)

# code type -> (trigger_step, trigger_subassembly|False, {flags for_* à True})
_TRIGGER_BY_CODE = {
    "valorisation": ("decompose", False, {"for_matching", "for_es", "for_garantie"}),
    "cq_post_sablage": ("sablage", False, set()),
    "rectif_vilebrequin": ("rectif", "vilebrequin", set()),
    "rectif_culasse": ("rectif", "culasse", set()),
    "rectif_bloc": ("rectif", "bloc", set()),
    "cq_final": ("assembly", False, set()),
    "cq_valo_usinage": ("decompose", False, {"for_usinage"}),
}

_ALL_FLAGS = ("for_matching", "for_es", "for_usinage", "for_garantie")
_DEAD_COLUMNS = (
    "trigger", "workcenter_id", "include_stabilots",
    "require_validated_to_finish_wo",
)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    # A. Backfill déclenchement sur les types existants (par code).
    # Défensif : ces champs ont été RETIRÉS du modèle en v38.68.0 (mapping
    # hardcodé). Si une base passe directement de <38.67 à ≥38.68, le modèle
    # n'a plus ces champs → on saute le backfill (sans casser l'upgrade).
    CType = env["engine.control.type"].with_context(active_test=False)
    if "trigger_step" in CType._fields:
        for code, (step, sub, flags_on) in _TRIGGER_BY_CODE.items():
            ctype = CType.search([("code", "=", code)], limit=1)
            if not ctype:
                continue
            vals = {"trigger_step": step, "trigger_subassembly": sub or False}
            for flag in _ALL_FLAGS:
                vals[flag] = flag in flags_on
            ctype.write(vals)
        _logger.info(
            "[v38.67.0] déclenchement backfillé sur %s type(s) de contrôle.",
            len(_TRIGGER_BY_CODE),
        )

    # B. Drop des colonnes mortes (quoter "trigger" = mot réservé SQL).
    for col in _DEAD_COLUMNS:
        cr.execute(
            'ALTER TABLE engine_control_type DROP COLUMN IF EXISTS "%s"' % col
        )
    _logger.info("[v38.67.0] colonnes mortes droppées : %s.", ", ".join(_DEAD_COLUMNS))

    # C. Purge des 2 menus + actions cassés (modèles droppés).
    actions = env["ir.actions.act_window"].search([
        ("res_model", "in", ["engine.control.category", "engine.control.tolerance"]),
    ])
    menus = env["ir.ui.menu"]
    for act in actions:
        menus |= env["ir.ui.menu"].search(
            [("action", "=", "ir.actions.act_window,%d" % act.id)],
        )
    n_m, n_a = len(menus), len(actions)
    menus.unlink()
    actions.unlink()
    _logger.info(
        "[v38.67.0] menus cassés purgés : %s menu(s) + %s action(s) "
        "(engine.control.category / .tolerance).", n_m, n_a,
    )
