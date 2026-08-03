"""v19.0.38.104.0 — Régénère le modèle STANDARD de valorisation depuis M97.01.

Augustin a remanié la valorisation M97.01 (vilebrequin : toutes les mesures
Tourillon/Maneton/Magnétoscopie/codes marquage intégrées au lieu de renvoyer au
template rectif). On veut que le STANDARD de référence (auto-fill des nouveaux
templates) reflète cette structure. Le payload data/standard_valorisation_payload
.json a été régénéré depuis le template M97.01 (produits vidés). Ici on FORCE le
re-seed du standard (wipe + restore), contrairement au hook noupdate. Idempotent
(rejouable : on repart toujours du JSON).
"""
import json
import logging

from odoo import SUPERUSER_ID, api
from odoo.tools import file_open

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    ctype = env.ref(
        "octavize_check_engine.control_type_valorisation",
        raise_if_not_found=False,
    )
    if not ctype:
        _logger.warning("[38.104] type de contrôle valorisation introuvable.")
        return
    ctype._ensure_standard_template()
    std = ctype.standard_template_id
    if not std:
        _logger.warning("[38.104] standard valorisation introuvable.")
        return
    try:
        with file_open(
            "octavize_check_engine/data/standard_valorisation_payload.json", "r",
        ) as f:
            payload = json.load(f)
    except Exception:  # noqa: BLE001
        _logger.exception("[38.104] lecture du payload valorisation échouée.")
        return
    if std.section_ids:
        std.section_ids.unlink()
    for root in payload:
        std.restore_subtree(root)
    _logger.info(
        "[38.104] standard valorisation régénéré depuis M97.01 (%s section(s)).",
        len(payload),
    )
