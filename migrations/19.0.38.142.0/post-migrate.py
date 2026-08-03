# -*- coding: utf-8 -*-
"""v19.0.38.142.0 (2026-06-08) — Purge des créneaux planning orphelins.

Contexte : un `planning.slot` est créé/lié à chaque opération
(engine.refurbish.operation) et retiré quand l'opération passe done/cancel
(hook write). MAIS une SUPPRESSION d'OF/opération (wipe de test, re-seed)
contournait ce hook : l'ancien `ondelete="set null"` laissait le slot derrière,
déconnecté (refurbish_operation_id ET engine_dossier_id à False), et rien ne le
nettoyait → accumulation (19 résidus constatés le 2026-06-08, issus de dossiers
de test supprimés).

Le FK passe en `ondelete="cascade"` (ferme la fuite à la source). Ce pass purge
les résidus DÉJÀ présents (idempotent) :
  - slots déconnectés : aucune opération ET aucun dossier ;
  - slots collés à une opération terminée/annulée (hook raté avant ce fix).

Ne touche PAS les slots créés à la main depuis le dossier (en attente d'op :
refurbish_operation_id vide mais engine_dossier_id renseigné).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Slot = env["planning.slot"]

    disconnected = Slot.search([
        ("refurbish_operation_id", "=", False),
        ("engine_dossier_id", "=", False),
        ("engine_dossier_step", "!=", False),
    ])
    stale_done = Slot.search([
        ("refurbish_operation_id", "!=", False),
        ("operation_state", "in", ("done", "cancel")),
    ])

    to_purge = disconnected | stale_done
    count = len(to_purge)
    if to_purge:
        to_purge.with_context(_skip_planning_sync=True).unlink()
    _logger.info(
        "[38.142] créneaux planning orphelins purgés : %s (déconnectés %s + "
        "ops terminées %s).",
        count, len(disconnected), len(stale_done),
    )
