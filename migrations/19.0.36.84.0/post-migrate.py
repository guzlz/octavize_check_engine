# -*- coding: utf-8 -*-
"""v19.0.36.84.0 (2026-05-31) — 3 corrections pour le test MATCHING E2E live.

1. ACTIVE les templates CQ qui pilotent une étape de process mais sont restés
   en state='draft'. Symptôme : au button_start du WO Démontage, la session CQ
   « Démontage / Valorisation » n'était JAMAIS créée (Augustin : « je n'ai pas
   le CQ valorisation qui s'ouvre »). Cause : engine.control.template._match_for_workorder
   ne considère que les templates state='active' ; or le seul template du type
   Démontage (« RT Diagnostic M97.01 Evo 2 ») était en draft → 0 candidat.

2. VIDE la liste d'employés autorisés des postes de travail engine
   (mrp.workcenter.employee_ids). Deux postes (Diagnostique, Réparation/sablage)
   avaient une liste restreinte d'opérateurs seedés → tout user hors liste
   (dont l'admin) était bloqué au button_start (« Vous n'êtes pas autorisé à
   travailler sur l'ordre de travail », natif mrp_workorder:247). Liste vide =
   tout le monde autorisé (sémantique native).

3. PASSE les petites pièces de tracking='serial' à 'none'. Restent en série :
   les moteurs entiers (catégorie « Moteurs ») et les 3 grosses pièces
   rectifiables (engine_rectif_mode = bloc/culasse/vilebrequin). Décision
   Augustin 2026-05-31 : pas de n° de série sur les petites pièces (bagues,
   vis, rondelles, spis, poulies, coussinets, carters palier, pompe,
   séparateur, arbres à cames). Double bénéfice :
     - supprime les SN parasites sur le chariot ;
     - corrige la collision de série au démontage : l'unbuild des 2 culasses
       (Banc 1 + Banc 2) régénérait un même SN sur une pièce partagée (« Bague
       AAC ») → 2e unbuild bloqué en draft (ValidationError « numéro de série
       déjà assigné »).
   Flip via SQL pour contourner le garde-fou ORM (changement de tracking
   interdit s'il existe des quants) — le wipe qui suit nettoie les quants série.

Idempotent.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

_BIG_RECTIF_MODES = ("bloc", "culasse", "vilebrequin")


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    # 1. Active les templates CQ pilotés par une étape de process, restés draft.
    step_ct = env["engine.process.template.step"].search([
        ("engine_control_type_id", "!=", False),
    ]).mapped("engine_control_type_id")
    if step_ct:
        to_activate = env["engine.control.template"].search([
            ("control_type_id", "in", step_ct.ids),
            ("state", "=", "draft"),
        ])
        if to_activate:
            to_activate.write({"state": "active"})
            _logger.info(
                "[84.0] %s template(s) CQ activé(s) : %s",
                len(to_activate), ", ".join(to_activate.mapped("name")),
            )

    # 2. Vide les employés autorisés sur tous les postes engine (company 3).
    wc = env["mrp.workcenter"].search([("company_id", "=", 3)])
    wc_restricted = wc.filtered(lambda w: w.employee_ids)
    if wc_restricted:
        wc_restricted.write({"employee_ids": [(5, 0, 0)]})
        _logger.info(
            "[84.0] employés autorisés vidés sur %s poste(s) : %s",
            len(wc_restricted), ", ".join(wc_restricted.mapped("name")),
        )

    # 3. tracking 'serial' -> 'none' sur les petites pièces.
    serial_prods = env["product.product"].search([("tracking", "=", "serial")])
    small = serial_prods.filtered(
        lambda p: (p.engine_rectif_mode not in _BIG_RECTIF_MODES)
        and "Moteurs" not in (p.categ_id.complete_name or "")
    )
    tmpl_ids = tuple(set(small.mapped("product_tmpl_id").ids))
    if tmpl_ids:
        cr.execute(
            "UPDATE product_template SET tracking = 'none' WHERE id IN %s",
            (tmpl_ids,),
        )
        _logger.info(
            "[84.0] tracking 'serial'->'none' sur %s template(s) petites pièces.",
            len(tmpl_ids),
        )
