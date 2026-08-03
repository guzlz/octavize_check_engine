# -*- coding: utf-8 -*-
"""Post-migrate v19.0.38.44.0 — backfill du standard CQ Valorisation Usinage.

cq_valo_usinage a été ajouté à STANDARD_CONTROL_PAYLOADS (commentaires libres :
État de la pièce / Réparation à faire / Temps nécessaire). On rejoue la boucle
de seed : idempotent, _seed_standard_control ne remplit que les standards encore
vides (les 6 autres, déjà seedés en 38.42.0, sont ignorés)."""

import logging

from odoo import api, SUPERUSER_ID

from odoo.addons.octavize_check_engine.hooks import (
    STANDARD_CONTROL_PAYLOADS,
    _seed_standard_control,
)

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    for type_xmlid, payload_filename in STANDARD_CONTROL_PAYLOADS.items():
        _seed_standard_control(env, type_xmlid, payload_filename)
