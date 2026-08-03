# -*- coding: utf-8 -*-
"""Post-migrate v19.0.38.42.0 — backfill des modèles standard de chaque type
de contrôle (structure figée JSON, pièces vides).

Le post_init_hook ne tourne qu'à l'install fraîche. Sur les bases existantes
(staging + toute prod déjà installée), les modèles standard des types — hors
Valorisation seedé en v38.32.0 — sont VIDES. On rejoue ici le seed.

Idempotent : _seed_standard_control ne touche QUE les standards encore vides
(les éditions admin survivent). Cf hooks.STANDARD_CONTROL_PAYLOADS.

Migration séparée de la purge (38.41.0) car staging est déjà passé en 38.41.0
et Odoo ne rejoue pas une migration à version installée identique."""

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
