# -*- coding: utf-8 -*-
"""v19.0.36.15.0 (2026-05-29) — Sprint 1 MAT-3 : activité de vérification
planification valorisation (mail.activity natif + auto-close).

Décision Augustin 2026-05-29 (arbitrage B1/MAT-3) : au mark_done du picking
REC-MOT (réception moteur), planifier une mail.activity native sur le dossier
pour que le R-prod vérifie que la MO Démontage a bien date_planned_start +
opérateur. L'activité se ferme automatiquement au button_start du WO
Valorisation (Démontage).

Greffe ADDITIVE (fichiers inherit séparés, pas d'édition des gros modèles) :
- stock.picking.button_validate : hook post-super → planifie l'activité quand
  un picking is_motor_reception passe done.
- mrp.workorder.button_start : hook post-super → auto-close l'activité ouverte
  du dossier quand le WO Démontage démarre.

Type d'activité : mail.mail_activity_data_todo (générique To-Do natif). Pas de
type custom (simplicité, cf feedback_simplicite_parametrage). Idempotent :
ne crée pas de doublon si une activité du même résumé est déjà ouverte.
"""
import logging

from odoo import _, models

_logger = logging.getLogger(__name__)

_MAT3_SUMMARY = "Vérifier la planification de la valorisation"


class StockPickingMat3(models.Model):
    _inherit = "stock.picking"

    def button_validate(self):
        res = super().button_validate()
        # Après validation : planifier l'activité de vérif sur les dossiers
        # des pickings de réception moteur qui viennent de passer done.
        for picking in self.filtered(
            lambda p: p.state == "done" and p.is_motor_reception and p.dossier_id
        ):
            try:
                picking.dossier_id._mat3_schedule_verif_activity()
            except Exception:  # noqa: BLE001
                _logger.exception(
                    "[MAT-3] planification activité vérif a échoué pour "
                    "dossier %s (picking %s).",
                    picking.dossier_id.id, picking.id,
                )
        return res


class EngineDossierMat3(models.Model):
    _inherit = "engine.dossier"

    def _mat3_schedule_verif_activity(self):
        """Planifie l'activité To-Do « vérifier la planification valo »
        sur le dossier (idempotent : skip si déjà ouverte)."""
        self.ensure_one()
        Activity = self.env["mail.activity"]
        model_id = self.env["ir.model"]._get_id("engine.dossier")
        existing = Activity.search_count([
            ("res_model_id", "=", model_id),
            ("res_id", "=", self.id),
            ("summary", "=", _MAT3_SUMMARY),
        ])
        if existing:
            return
        self.activity_schedule(
            "mail.mail_activity_data_todo",
            summary=_(_MAT3_SUMMARY),
            note=_(
                "Vérifier que la MO Démontage du dossier porte une date de "
                "début planifiée et un opérateur assigné. L'activité se ferme "
                "automatiquement au démarrage du WO Valorisation."
            ),
        )

    def _mat3_close_verif_activity(self):
        """Ferme (done) l'activité de vérif ouverte sur le dossier."""
        self.ensure_one()
        Activity = self.env["mail.activity"]
        model_id = self.env["ir.model"]._get_id("engine.dossier")
        activities = Activity.search([
            ("res_model_id", "=", model_id),
            ("res_id", "=", self.id),
            ("summary", "=", _MAT3_SUMMARY),
        ])
        if activities:
            activities.action_feedback(
                feedback=_("Planification valorisation vérifiée (auto au "
                           "démarrage du WO Valorisation).")
            )


# v19.0.38.12.0 (drop mrp — étape D) : la classe MrpWorkorderMat3
# (_inherit mrp.workorder ; auto-close de l'activité au button_start du WO
# Démontage) est SUPPRIMÉE. L'auto-close sera re-greffé sur
# engine.refurbish.operation.button_start (op decompose) en F. Les classes
# StockPickingMat3 (planif au mark_done réception) + EngineDossierMat3
# (helpers activité) restent valides (stock.picking / engine.dossier survivent).
