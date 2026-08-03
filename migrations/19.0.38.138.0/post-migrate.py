# -*- coding: utf-8 -*-
"""v19.0.38.138.0 (2026-06-08) — Routing par flux porté par le poste (serves_*).

Réintroduit le conditionnement du routing PAR FLUX (retiré en v38.92), mais sur
le POSTE (engine.workcenter.serves_matching/es/garantie/usinage/magasin_batch)
plutôt que sur chaque opération de BOM. Un OF n'instancie une opération que si
son poste dessert le flux de l'OF (cf engine.refurbish.order). Toute nomenclature
qui réutilise les postes hérite automatiquement du bon routing (reproductible).

Les 5 booléens sont neufs (défaut True). Ce pass pose les EXCEPTIONS standard sur
les postes existants, dérivées du type d'étape (idempotent, rejouable) :
  - démontage (decompose) : NE sert PAS la fabrication magasin.
  - rectification (rectif) + fabrication (assembly) : NE servent PAS l'ES (le
    dossier ES s'arrête à l'entrée magasin — spec §3 Phases D→H ; la rectif/refab
    est reprise par la fabrication magasin déconnectée, §3.bis).

NOTE : les OF ES déjà créés conservent leur routing complet (matching). Le filtre
ne s'applique qu'à la génération des opérations d'un OF (à la résolution BOM). Pour
tester le nouveau routing ES, créer un nouveau dossier ES.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    WC = env["engine.workcenter"]
    postes = WC.with_context(active_test=False).search([])
    touched = 0
    for wc in postes:
        flags = WC._engine_default_flow_flags(wc.operation_type)
        # N'écrit que si un défaut diffère de l'état courant (idempotent).
        delta = {k: v for k, v in flags.items() if wc[k] != v}
        if delta:
            wc.write(delta)
            touched += 1

    _logger.info(
        "[38.138] flux desservis (serves_*) backfillés sur %s/%s postes.",
        touched, len(postes),
    )
