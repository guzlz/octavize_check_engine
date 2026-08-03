# -*- coding: utf-8 -*-
"""v19.0.37.26.0 (Inc 6 natif) — drop du custom « Pièces à consommer ».

Décision Augustin : la consommation des pièces (ex chemises) passe par le NATIF
Odoo (composant ajouté sur l'OF à la rectif : operation_id + manual_consumption),
pas par un mécanisme custom au CQ. On supprime donc les modèles
engine.control.{template,session}.part.request + leurs vues.

Pre-migrate : drop CIBLÉ des vues référençant part_request_ids (chaîne très
spécifique) ou dont le model est part.request — recréées/désinstallées au XML.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute(
        """
        DELETE FROM ir_ui_view
        WHERE arch_db::text LIKE '%%part_request_ids%%'
           OR model IN (
               'engine.control.template.part.request',
               'engine.control.session.part.request'
           )
        """
    )
    _logger.info(
        "[37.26.0] %s vue(s) part_request supprimée(s) — modèles custom "
        "consommation droppés (consommation 100%% native).", cr.rowcount,
    )
