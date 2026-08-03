# -*- coding: utf-8 -*-
"""v19.0.37.23.0 (Inc 6 refonte) — retire la décision morte consommer_chemises_bloc.

Les chemises sont désormais une « demande de pièce » dédiée (engine.control.*.
part.request) intégrée à l'onglet Lignes. L'ancienne décision Oui/Non
`consommer_chemises_bloc` (Sprint 7) n'est plus lue par personne → on la supprime
(template + sessions). skip_rectif_bloc_me est conservée (lue par l'orchestrateur).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    total = 0
    # NB : 2 modèles distincts → on les traite séparément (un recordset ne peut
    # pas unionner des modèles différents : « inconsistent models »).
    for model in (
        "engine.control.template.operation.decision",
        "engine.control.session.operation.decision",
    ):
        recs = env[model].search([
            ("decision_code", "=", "consommer_chemises_bloc"),
        ])
        if recs:
            total += len(recs)
            recs.unlink()
    if total:
        _logger.info(
            "[37.23.0] %s décision(s) morte(s) consommer_chemises_bloc "
            "supprimée(s).", total,
        )
