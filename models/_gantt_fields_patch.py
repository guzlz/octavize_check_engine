# -*- coding: utf-8 -*-
"""Patch global : bug Odoo natif `_get_view_fields` pour les vues Gantt.

Bug constaté en Odoo 19 (2026-05-09) :

  Le composant client `PlanningGanttModel.dateStopFieldIsDate` plante avec
  `Cannot read properties of undefined (reading 'type')` car
  `metaData.fields[dateStopField]` (= `end_datetime` ou autre) est absent
  du payload retourné par `get_views()`.

Cause :
  `web_gantt/models/ir_ui_view.py` définit un override censé ajouter
  TOUS les fields du model au payload quand `view_type == 'gantt'` :

      def _get_view_fields(self, view_type, models):
          if view_type == 'gantt':
              models[self._name] = list(self._fields.keys())
              return models

  Mais ce code utilise `self._name` qui réfère à `'ir.ui.view'`, pas au
  model cible (`planning.slot`, `engine.dossier`, etc.). Conséquence :
  les fields du model cible ne sont JAMAIS ajoutés ; le client reçoit
  uniquement les fields référencés explicitement dans `<field>` enfants
  du `<gantt>`. Les fields déclarés en attributs (`date_start`,
  `date_stop`, `progress`, `color`, etc.) sont absents, et le composant
  Gantt plante.

Pourquoi un monkey-patch et pas un override Odoo classique ?

  L'override `web_gantt._get_view_fields` est défini sur `ir.ui.view`
  mais appelé via `self._get_view_fields(...)` dans
  `_get_view_cache` où `self` est le model du record (planning.slot,
  engine.dossier, etc.). Le MRO de ces modèles ne contient PAS la
  classe `web_gantt.IrUiView`, donc l'override n'est jamais résolu.

  Solution propre : patcher directement `base.IrUiView._get_view_fields`
  (la version qui EST dans le MRO de tous les modèles). On le fait via
  monkey-patch au load du module pour patcher tous les modèles d'un
  coup, sans avoir à override `_get_view_fields` sur chaque modèle
  individuellement.

Sera obsolète si Odoo fixe ce bug nativement (à surveiller en upgrade).
"""

import logging

from odoo.addons.base.models import ir_ui_view as _base_ir_ui_view

_logger = logging.getLogger(__name__)


# `_get_view_fields` est défini sur la classe `Base` (AbstractModel) du
# fichier ir_ui_view.py, pas sur IrUiView. C'est cette classe Base qui
# est dans le MRO de tous les modèles (via héritage abstrait Odoo).
_BaseClass = _base_ir_ui_view.Base
_original_get_view_fields = _BaseClass._get_view_fields


def _patched_get_view_fields(self, view_type, models):
    """Override `_get_view_fields` qui injecte TOUS les fields du model
    cible quand la vue est de type Gantt — peu importe quel model est
    `self` (ir.ui.view, planning.slot, engine.dossier, ...).
    """
    if view_type == "gantt":
        for model_name in list(models.keys()):
            if model_name in self.env:
                models[model_name] = list(self.env[model_name]._fields.keys())
        return models
    return _original_get_view_fields(self, view_type, models)


# Patch unique (idempotent au cas où le module serait rechargé).
if not getattr(_BaseClass, "_grev_gantt_fields_patched", False):
    _BaseClass._get_view_fields = _patched_get_view_fields
    _BaseClass._grev_gantt_fields_patched = True
    _logger.info(
        "v3.11.23 : monkey-patch Base._get_view_fields (gantt) appliqué."
    )
