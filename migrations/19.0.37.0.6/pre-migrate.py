# -*- coding: utf-8 -*-
"""v19.0.37.0.6 (2026-06-01) — Purge SQL des artefacts multi-OF (GOAL 2).

Single-OF : 1 seule MO carrier par dossier. Deux résidus legacy du multi-OF
sont supprimés ici, AVANT le chargement du nouveau code (pre-migrate), pour ne
laisser aucune trace en base :

1. Colonne `mrp_production.engine_mo_role` (Selection qui étiquetait le rôle de
   chaque MO scindée). En single-OF le rôle vit sur le step du WO
   (engine_launch_step_id + step_role) → champ Python supprimé
   (models/mrp_production_mo_role.py), colonne + ir.model.fields droppés ici.

2. Wizard `engine.production.launch.wizard` (UI manuelle de lancement multi-MO).
   Le lancement est désormais automatique au bouton « Go client »
   (engine.dossier.action_validate_pre_of → orchestrator.activate_after_go).
   Fichiers retirés du module ; on nettoie défensivement les records ORM
   (vue / action / ACL / ir.model) + la table transient, au cas où l'orphan
   cleanup natif d'Odoo ne couvrirait pas tout.

Idempotent : ré-exécutable sans erreur (IF EXISTS + guards env.ref).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

# (module, xmlid) des records du wizard launch multi-MO à purger.
_WIZARD_XMLIDS = (
    ("octavize_check_engine", "action_engine_production_launch_wizard"),
    ("octavize_check_engine", "engine_production_launch_wizard_form"),
    ("octavize_check_engine", "access_engine_production_launch_wizard_user"),
)


def _get_env(cr):
    return api.Environment(cr, SUPERUSER_ID, {})


def migrate(cr, version):
    if not version:
        return
    env = _get_env(cr)

    # 1. Colonne engine_mo_role (multi-OF) -------------------------------------
    cr.execute(
        "ALTER TABLE mrp_production DROP COLUMN IF EXISTS engine_mo_role"
    )
    cr.execute(
        "DELETE FROM ir_model_fields "
        "WHERE model = 'mrp.production' AND name = 'engine_mo_role'"
    )
    _logger.info("v37.0.6 : colonne mrp_production.engine_mo_role droppée.")

    # 2. Wizard launch multi-MO ------------------------------------------------
    # Vue / action / ACL : records de modèles CORE (présents au registre même
    # si la classe TransientModel a disparu) → unlink ORM propre (cascades FK).
    for module, name in _WIZARD_XMLIDS:
        rec = env.ref("%s.%s" % (module, name), raise_if_not_found=False)
        if rec:
            try:
                rec.unlink()
            except Exception as exc:  # noqa: BLE001 - défensif migration
                _logger.warning(
                    "v37.0.6 : unlink %s.%s échoué (%s), fallback SQL.",
                    module, name, exc,
                )

    # ir.model : unlink ORM (ir.model est core/au registre même si la classe
    # TransientModel a disparu). Son unlink drope la table + cascade FK sur
    # ir_model_fields / ir_model_access / contraintes.
    wizard_model = env["ir.model"].search(
        [("model", "=", "engine.production.launch.wizard")]
    )
    if wizard_model:
        try:
            wizard_model.unlink()
        except Exception as exc:  # noqa: BLE001 - fallback SQL défensif
            _logger.warning(
                "v37.0.6 : ir.model unlink wizard échoué (%s), fallback SQL.",
                exc,
            )
            cr.execute(
                "DELETE FROM ir_model_fields "
                "WHERE model = 'engine.production.launch.wizard'"
            )
            cr.execute(
                "DELETE FROM ir_model "
                "WHERE model = 'engine.production.launch.wizard'"
            )
    cr.execute("DROP TABLE IF EXISTS engine_production_launch_wizard")
    _logger.info(
        "v37.0.6 : wizard engine.production.launch.wizard purgé (records + table)."
    )
