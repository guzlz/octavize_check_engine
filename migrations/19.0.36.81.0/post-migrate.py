# -*- coding: utf-8 -*-
"""v19.0.36.81.0 (2026-05-31) — Consolidation des picking types MO : 1 SEUL par
type d'opération (plus de duplicata par flux MATCHING/ES/Usinage/Garantie).

Décision Augustin 2026-05-31. Cible = 4 types d'opération (activité), partagés
par tous les flux :
  - Diagnostique          (PT 88 « Cycle moteur », = PT de réception/diag R1,
                           pointé par company.engine_picking_type_diagnostic_id)
  - Réparation / Sablage  (PT 102)
  - Rectification         (PT 103)  — 1 seul pour culasse B1/B2 + bloc + vilo
  - Fabrication           (PT 107)

Actions :
  1. Reconfigure/renomme les 4 PT conservés (nom métier + locations + séquence
     d'activité, plus de préfixe de flux).
  2. Re-pointe TOUS les steps de process (tous flux) sur ces 4 PT, par rôle.
  3. Garantit company.engine_picking_type_diagnostic_id = 88.
  4. Supprime (ou archive si FK) les 10 PT duplicata par flux.

Base wipée (0 MO) → aucun mouvement ne référence ces PT, drop sûr.
Idempotent.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

# PT conservés : id -> (nom, src_loc, dest_loc, sequence_code, prefix séquence)
_KEEP = {
    88: ("Diagnostique", 171, 162, "OF", None),               # réception/diag (séquence inchangée)
    102: ("Réparation / Sablage", 162, 49, "SABL", "OF/SABL/"),
    103: ("Rectification", 51, 158, "RECT", "OF/RECT/"),
    107: ("Fabrication", 130, 172, "FAB", "OF/FAB/"),
}
# rôle de step -> PT conservé
_ROLE_TO_PT = {
    "demontage": 88,
    "sablage": 102,
    "rectif_bloc": 103,
    "rectif_culasse_b1": 103,
    "rectif_culasse_b2": 103,
    "rectif_vilo": 103,
    "rectif_autre": 103,
    "fab_moteur": 107,
}
# PT duplicata par flux à supprimer
_DROP_PT = [101, 105, 106, 108, 109, 110, 111, 112, 113, 114]


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    PT = env["stock.picking.type"]

    # 1. Reconfigure les 4 conservés.
    for pid, (name, src, dest, seq_code, prefix) in _KEEP.items():
        pt = PT.browse(pid)
        if not pt.exists():
            _logger.warning("[81.0] PT %s absent — skip.", pid)
            continue
        vals = {
            "name": name,
            "default_location_src_id": src,
            "default_location_dest_id": dest,
            "sequence_code": seq_code,
        }
        pt.write(vals)
        if prefix and pt.sequence_id:
            pt.sequence_id.write({"prefix": prefix})
        _logger.info("[81.0] PT %s reconfiguré : %s (%s→%s, seq %s).",
                     pid, name, src, dest, seq_code)

    # 2. Re-pointe tous les steps par rôle.
    Step = env["engine.process.template.step"]
    repointed = 0
    for step in Step.search([]):
        target = _ROLE_TO_PT.get(step.step_role)
        if target and step.picking_type_id.id != target:
            step.picking_type_id = target
            repointed += 1
    _logger.info("[81.0] %s step(s) re-pointé(s) sur les 4 PT.", repointed)

    # 3. Alias diagnostic company = 88.
    company = env["res.company"].browse(3)
    if company.exists() and company.engine_picking_type_diagnostic_id.id != 88:
        company.engine_picking_type_diagnostic_id = 88
        _logger.info("[81.0] company.engine_picking_type_diagnostic_id → 88.")

    # 4. Supprime (ou archive) les duplicata par flux.
    dropped, archived = [], []
    for pid in _DROP_PT:
        pt = PT.browse(pid)
        if not pt.exists():
            continue
        try:
            with env.cr.savepoint():
                pt.unlink()
            dropped.append(pid)
        except Exception:  # noqa: BLE001 — FK résiduelle → archive
            try:
                pt.active = False
                archived.append(pid)
            except Exception:  # noqa: BLE001
                _logger.exception("[81.0] PT %s : ni drop ni archive.", pid)
    _logger.info("[81.0] PT duplicata supprimés=%s | archivés=%s", dropped, archived)
