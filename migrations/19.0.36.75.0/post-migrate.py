# -*- coding: utf-8 -*-
"""v19.0.36.75.0 (2026-05-31) — FIX GARANTIE : alignement des étapes Rectif sur
MATCHING (le flux GARANTIE ne créait aucune MO Rectif).

Constat (audit conformité 2026-05-31, vérifié MCP) : le plan de process
« GARANTIE Moteur Porsche » avait ses étapes Sablage / Rectif Culasse B1 /
Rectif Bloc en mode `signal_on` câblé sur des codes de signal INEXISTANTS au
catalogue (« sablage », « rectif_culasse », « rectif_bloc ») → la condition
`_engine_step_active` ne matchait jamais → ces MO n'étaient JAMAIS créées. De
plus l'étape Rectif Culasse B2 était carrément ABSENTE (1 seule culasse
rectifiée au lieu de 2).

Spec §5 : « GARANTIE = workflow identique au MATCHING sauf la couche
commerciale ». Le cochage manuel par signal (B1) n'est de toute façon pas
encore câblé (modèles de décision vides), donc `signal_on` resterait cassé.
On aligne donc l'activation des rectifs GARANTIE EXACTEMENT sur MATCHING :
  - Sablage           → forcé (is_optional=False)
  - Rectif Culasse B1 → forcé
  - Rectif Culasse B2 → CRÉÉE (manquante), forcée
  - Rectif Bloc       → signal_off / skip_rectif_bloc_me (passe sauf famille ME)
  - Rectif Vilo       → verdict_rectif (déjà correct, inchangé)

Idempotent : réécrit les mêmes valeurs et ne recrée pas B2 si déjà présente.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Template = env["engine.process.template"]
    Step = env["engine.process.template.step"]

    template = Template.search([("name", "=", "GARANTIE Moteur Porsche")], limit=1)
    if not template:
        _logger.warning("[75.0] Plan GARANTIE introuvable — rien à faire.")
        return

    steps = template.step_ids
    by_role = {s.step_role: s for s in steps}

    # 1. Sablage → forcé.
    sablage = by_role.get("sablage")
    if sablage:
        sablage.write({"is_optional": False, "optional_signal_code": False})
        _logger.info("[75.0] GARANTIE Sablage → forcé (is_optional=False).")

    # 2. Rectif Culasse B1 → forcé.
    culasse_b1 = by_role.get("rectif_culasse_b1")
    if culasse_b1:
        culasse_b1.write({"is_optional": False, "optional_signal_code": False})
        _logger.info("[75.0] GARANTIE Rectif Culasse B1 → forcé.")

    # 3. Rectif Culasse B2 → créée si absente (copie de B1, role/produit B2).
    if not by_role.get("rectif_culasse_b2") and culasse_b1:
        b2 = culasse_b1.copy({
            "step_role": "rectif_culasse_b2",
            "product_target": "subassembly_kit_culasse_b2",
            "name": "Rectif Culasse B2",
            "sequence": culasse_b1.sequence + 5,
            "is_optional": False,
            "optional_signal_code": False,
        })
        _logger.info("[75.0] GARANTIE Rectif Culasse B2 CRÉÉE (step %s).", b2.id)
    else:
        _logger.info("[75.0] GARANTIE Rectif Culasse B2 déjà présente — skip.")

    # 4. Rectif Bloc → signal_off / skip_rectif_bloc_me (comme MATCHING).
    bloc = by_role.get("rectif_bloc")
    if bloc:
        bloc.write({
            "is_optional": True,
            "optional_activation": "signal_off",
            "optional_signal_code": "skip_rectif_bloc_me",
        })
        _logger.info("[75.0] GARANTIE Rectif Bloc → signal_off/skip_rectif_bloc_me.")

    # 5. Rectif Vilo : déjà verdict_rectif — pas touché.
    _logger.info("[75.0] FIX GARANTIE terminé.")
