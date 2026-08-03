# -*- coding: utf-8 -*-
"""v19.0.38.188.0 — Inc A (refonte zones) : zones distinctes par poste.

Découverte staging : les zones « granulaires » avaient été REPLIÉES+ARCHIVÉES sur
un Atelier unique (loc 173) à l'ère WIP-unique ; tous les postes (et les 4 champs
zone de res.company) pointaient sur cet Atelier. La refonte recrée des zones
DISTINCTES (Valorisation/Sablage/Rectification/Fabrication) comme ENFANTS de
l'Atelier, et pointe chaque POSTE sur la sienne (location_id) — sans toucher les
champs société (lus par 13 fichiers ; child_of(Atelier) reste cohérent).

Backfill : pour chaque poste dont location_id est VIDE ou pointe l'Atelier unique
(valeur stale pré-refonte), on (ré)assigne la zone distincte dérivée du type
d'étape via _engine_default_zone_location. N'écrase PAS une zone distincte déjà
choisie manuellement par l'admin. cf [[feedback_module_self_provision_install]].
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID

    env = api.Environment(cr, SUPERUSER_ID, {})
    workcenters = env["engine.workcenter"].with_context(active_test=False).search([])
    posed = 0
    for wc in workcenters:
        company = wc.company_id
        atelier = (
            company._get_engine_atelier_location()
            if company and hasattr(company, "_get_engine_atelier_location") else False
        )
        # Stale = vide OU pointant l'Atelier unique (zones repliées pré-refonte).
        is_stale = (not wc.location_id) or (
            atelier and wc.location_id.id == atelier.id
        )
        if not is_stale:
            continue  # zone distincte déjà choisie → respecter
        wc.location_id = False  # reset pour forcer la re-résolution distincte
        wc._engine_default_zone_location()
        if wc.location_id and (not atelier or wc.location_id.id != atelier.id):
            posed += 1
    _logger.info(
        "[38.188] Inc A — zones distinctes (enfants Atelier) posées sur %s poste(s).",
        posed,
    )
