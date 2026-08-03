# -*- coding: utf-8 -*-
"""v19.0.36.42.0 (2026-05-30) — Inc A : mode d'activation des étapes optionnelles.

Pose engine.process.template.step.optional_activation sur les étapes existantes
pour corriger la sémantique inversée de l'ancien wizard (où Rectif Bloc n'était
créé QUE si « skip_rectif_bloc_me » était coché — l'inverse du métier).

Règles (revue_process §2 phase F + §6 B1 + §B5) :
  - Rectif Bloc (signal skip_rectif_bloc_me) → 'signal_off' : créé par défaut,
    sauté seulement pour la famille ME.
  - Rectif Vilebrequin → 'verdict_rectif' : créé si le vilo a un verdict
    « à réparer » au CQ valo (plus de case manuelle).
  - Autres étapes optionnelles (cochage opérateur GARANTIE/USINAGE) → 'signal_on'
    (comportement inchangé : créées si leur signal est coché).

Idempotent.
"""
import logging

from odoo import SUPERUSER_ID
from odoo.api import Environment

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = Environment(cr, SUPERUSER_ID, {})
    Step = env["engine.process.template.step"]
    steps = Step.search([("is_optional", "=", True)])
    updated = 0
    for step in steps:
        if step.optional_signal_code == "skip_rectif_bloc_me":
            activation = "signal_off"
        elif step.step_role == "rectif_vilo":
            activation = "verdict_rectif"
        else:
            activation = "signal_on"
        if step.optional_activation != activation:
            step.optional_activation = activation
            updated += 1
    _logger.info(
        "[v36.42 Inc A] optional_activation posé sur %s/%s étapes optionnelles.",
        updated, len(steps),
    )
