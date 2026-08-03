"""v19.0.38.102.0 — Dédoublonnage des options de contrôle qualité.

Un bug de seeding (double création : override create de la ligne + bloc explicite)
a empilé les options de verdict (Conforme/À réparer/À remplacer) sur de nombreuses
template lines : 6, 9 voire 12 pills au lieu de 3 (cf affichage « vilebrequin »
dédoublé). On nettoie : pour chaque (line_id, name, verdict_mapping, sequence), on
garde l'option la plus ANCIENNE (id mini), on re-pointe les mesures qui visaient un
doublon vers celle conservée, puis on supprime les doublons. Idempotent.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Option = env["engine.control.template.option"]
    Measure = env["engine.control.measure"]

    options = Option.search([], order="id")
    keep_by_key = {}
    remap = {}  # {dup_id: keep_id}
    for opt in options:
        key = (
            opt.line_id.id, opt.name or "", opt.verdict_mapping or "",
            opt.sequence or 0,
        )
        if key in keep_by_key:
            remap[opt.id] = keep_by_key[key]
        else:
            keep_by_key[key] = opt.id

    if not remap:
        _logger.info("[38.102] aucun doublon d'option CQ — rien à faire.")
        return

    dup_ids = list(remap.keys())
    # Re-pointe les mesures saisies vers l'option conservée (préserve les verdicts).
    measures = Measure.search([("value_option_id", "in", dup_ids)])
    for m in measures:
        m.value_option_id = remap[m.value_option_id.id]
    _logger.info(
        "[38.102] %s mesure(s) re-pointée(s) vers l'option conservée.",
        len(measures),
    )

    Option.browse(dup_ids).unlink()
    _logger.info(
        "[38.102] %s option(s) CQ dupliquée(s) supprimée(s) (sur %s au total).",
        len(dup_ids), len(options),
    )
