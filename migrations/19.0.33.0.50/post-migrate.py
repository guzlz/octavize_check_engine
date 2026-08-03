# -*- coding: utf-8 -*-
"""Post-migrate v19.0.33.0.50 (A4) — pré-coche `is_assembly_kit=True` sur
les 9 Kits finaux M97.01.

Le flag remplace l'heuristique mot-clé `_STRUCTURAL_PHANTOM_KEYWORDS`
du wizard prépa chariot. L'admin métier peut ensuite cocher d'autres
kits depuis la fiche produit (onglet CHECK ENGINE).

Liste des Kits finaux M97.01 (cf inventaire 2026-05-25 via MCP) :
- Kit Bloc moteur Porsche
- Kit Culasse Porsche
- Kit Vilebrequin Porsche
- Kit IMS / Carter palier Porsche
- Kit Distribution M97.01
- Kit Joints Bloc M97.01
- Kit Obturation M97.01
- Kit Pompe huile principale Porsche
- Kit visserie

Les phantoms STRUCTURELS (Long bloc Porsche M97.01, Kit Short bloc
Porsche M97.01) restent à False — le walker doit descendre dedans.

Note v19 : product.template.name est translatable (jsonb). Passe par
l'ORM pour matcher proprement.
"""

import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    kit_names = (
        "Kit Bloc moteur Porsche",
        "Kit Culasse Porsche",
        "Kit Vilebrequin Porsche",
        "Kit IMS / Carter palier Porsche",
        "Kit Distribution M97.01",
        "Kit Joints Bloc M97.01",
        "Kit Obturation M97.01",
        "Kit Pompe huile principale Porsche",
        "Kit visserie",
    )
    Tmpl = env["product.template"]
    if "is_assembly_kit" not in Tmpl._fields:
        _logger.warning(
            "[v33.0.50] Champ is_assembly_kit absent sur product.template. "
            "Skip migration (probablement bootstrap).",
        )
        return
    # v19 product.template.name est jsonb (translatable). L'opérateur
    # `=` peut rater certaines variantes selon la lang_id de la session.
    # On utilise `=ilike` qui matche le texte affiché courant — plus
    # robuste pour cette pré-coche one-shot.
    updated = 0
    for kn in kit_names:
        recs = Tmpl.with_context(active_test=False).search(
            [("name", "=ilike", kn)],
        )
        if not recs:
            _logger.warning(
                "[v33.0.50] Kit '%s' introuvable — skip.", kn,
            )
            continue
        to_update = recs.filtered(lambda r: not r.is_assembly_kit)
        if to_update:
            to_update.write({"is_assembly_kit": True})
            updated += len(to_update)
            _logger.info(
                "[v33.0.50] is_assembly_kit=True posé sur %s (ids=%s)",
                kn, to_update.ids,
            )
    _logger.info(
        "[v33.0.50] A4 migration : %s template(s) mis à jour sur %s "
        "candidats.", updated, len(kit_names),
    )
