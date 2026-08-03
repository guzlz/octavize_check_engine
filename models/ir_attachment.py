# -*- coding: utf-8 -*-
"""v3.8 (PLAN_V3 §1.6 / §2 Mission v3.8) — hook ir.attachment.create qui pose
documents.document.folder_id selon le res_model + dossier_id de l'attachment.

But métier : tous les rapports atelier (Fiche Réception, Diagnostic, RT
Bloc/Culasse/Vilo, CQ Final, Bon de livraison, Certificat Garantie) générés
via ir.actions.report avec attachment_use=True créent automatiquement un
ir.attachment. Ce hook les rattache au folder Documents du dossier moteur
sans avoir à toucher chaque rapport individuellement.

Modèles supportés : engine.dossier, mrp.production, stock.picking, sale.order,
stock.lot. La résolution dossier passe par les Many2one `dossier_id` posés sur
ces modèles par engine_core.

v3.23-t (2026-05-14) : DROP du resolver repair.order (le field engine_dossier_id
sur repair.order n'existe plus suite à la suppression de models/repair_order.py).
"""

import logging

from odoo import api, models

_logger = logging.getLogger(__name__)

_DOSSIER_RESOLVERS = {
    "engine.dossier": lambda env, res_id: env["engine.dossier"].browse(res_id),
    "engine.refurbish.order": lambda env, res_id: env["engine.refurbish.order"].browse(res_id).dossier_id,
    "stock.picking": lambda env, res_id: env["stock.picking"].browse(res_id).dossier_id,
    "sale.order": lambda env, res_id: env["sale.order"].browse(res_id).dossier_id,
    "stock.lot": lambda env, res_id: _resolve_motor_dossier(env, res_id),
}


def _resolve_motor_dossier(env, res_id):
    """stock.lot → dossier le plus récent."""
    motor = env["stock.lot"].browse(res_id)
    if not motor or not motor.dossier_ids:
        return env["engine.dossier"]
    return motor.dossier_ids[:1]


class IrAttachment(models.Model):
    _inherit = "ir.attachment"

    @api.model_create_multi
    def create(self, vals_list):
        attachments = super().create(vals_list)
        # Hook v3.8 : pour chaque attachment lié à un modèle dossier-aware,
        # tente de poser le folder_id du dossier sur le documents.document
        # correspondant. On ne crée pas le documents.document ici (c'est le
        # rôle de l'install module documents qui le fait via @api.model_create_multi
        # sur ir.attachment) — on agit en post-process pour lier au folder.
        Doc = self.env["documents.document"]
        for att in attachments:
            try:
                self._engine_link_to_dossier_folder(att, Doc)
            except Exception as e:
                _logger.debug(
                    "v3.8 : skip link folder pour ir.attachment %s : %s",
                    att.id, e,
                )
        return attachments

    @api.model
    def _engine_link_to_dossier_folder(self, attachment, Doc):
        """Tente de poser folder_id sur le documents.document correspondant.

        Skipped si :
        - res_model pas dans la liste supportée
        - pas de dossier résolu
        - dossier sans documents_folder_id
        - documents.document déjà lié à un autre folder
        """
        if not attachment.res_model or attachment.res_model not in _DOSSIER_RESOLVERS:
            return
        if not attachment.res_id:
            return
        try:
            dossier = _DOSSIER_RESOLVERS[attachment.res_model](self.env, attachment.res_id)
        except Exception:
            return
        if not dossier or not dossier.documents_folder_id:
            return
        # Trouver le documents.document lié à cet attachment
        doc = Doc.search([("attachment_id", "=", attachment.id)], limit=1)
        if not doc:
            return
        if doc.folder_id and doc.folder_id == dossier.documents_folder_id:
            return  # déjà bien posé
        try:
            doc.sudo().write({"folder_id": dossier.documents_folder_id.id})
            _logger.debug(
                "v3.8 : documents.document %s rattaché au folder %s (dossier %s).",
                doc.id, dossier.documents_folder_id.name, dossier.ref,
            )
        except Exception as e:
            _logger.debug(
                "v3.8 : échec rattachement folder pour doc %s : %s", doc.id, e,
            )
