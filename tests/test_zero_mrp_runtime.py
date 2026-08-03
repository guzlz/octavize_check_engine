# -*- coding: utf-8 -*-
"""v19.0.38.38.0 — Garde-fou « zéro MRP runtime » (Codex étape 1 / règle 5).

mrp + mrp_workorder ont été DÉSINSTALLÉS : tout le reconditionnement vit sur
engine.refurbish.order / engine.refurbish.operation / engine.bom / engine.workcenter.
Ce test échoue si du code métier (models/ + wizard/) réintroduit une dépendance
runtime à mrp.* — typiquement après qu'un agent ait « recâblé » sur l'ancien
modèle par habitude.

Deux volets :
  1. test_no_mrp_runtime_reference — scan statique des sources (hors commentaires
     et hors migrations/, historique figé) ;
  2. test_mrp_uninstalled_models_absent — garde runtime : les modèles mrp.* ne
     sont plus dans le registry et stock.move n'a plus production_id.

Chaque motif porte une allowlist (chemins relatifs POSIX) ; l'objectif est de la
garder VIDE. Une entrée documente une dette résiduelle à retirer.
"""
import os
import re

from odoo.tests.common import TransactionCase, tagged


_FORBIDDEN = [
    {
        "key": "env_mrp_model",
        "regex": re.compile(r"""env\[\s*["']mrp\."""),
        "allow": set(),
        "why": "Accès runtime à un modèle mrp.* (KeyError : mrp désinstallé). "
               "Utiliser engine.refurbish.order / engine.refurbish.operation / "
               "engine.bom / engine.workcenter.",
    },
    {
        "key": "inherit_mrp",
        "regex": re.compile(r"""_inherit\s*=\s*(\[[^\]]*)?["']mrp\."""),
        "allow": set(),
        "why": "_inherit d'un modèle mrp.* (le modèle n'existe plus). "
               "Étendre le modèle propriétaire engine.*.",
    },
    {
        "key": "relation_to_mrp",
        "regex": re.compile(
            r"""fields\.(Many2one|One2many|Many2many)\(\s*["']mrp\."""
        ),
        "allow": set(),
        "why": "Relation (M2o/O2m/M2m) vers un modèle mrp.* inexistant. "
               "Pointer vers engine.refurbish.* / engine.bom.",
    },
    {
        "key": "mrp_manufacture_route",
        "regex": re.compile(r"mrp\.route_warehouse0_manufacture"),
        "allow": set(),
        "why": "Route mrp « Fabriquer » disparue (drop mrp). Utiliser la route "
               "propriétaire via res.company._ensure_engine_refurbish_route.",
    },
    {
        "key": "move_production_id",
        "regex": re.compile(r"\bmove\.production_id\b|\bm\.production_id\b"),
        "allow": set(),
        "why": "stock.move.production_id n'existe plus (champ ajouté par mrp). "
               "Remonter l'OF via stock.move.engine_refurbish_order_id.",
    },
    {
        "key": "mrp_production_group",
        "regex": re.compile(r"mrp\.production\.group"),
        "allow": set(),
        "why": "mrp.production.group n'existe plus (drop mrp).",
    },
    {
        "key": "dead_rectif_distinct_orders",
        "regex": re.compile(r"_create_rectif_distinct_orders"),
        "allow": set(),
        "why": "_create_rectif_distinct_orders n'existait que sur mrp.production. "
               "La rectif est portée par engine.refurbish.operation (verdict CQ).",
    },
]

_SCAN_DIRS = ("models", "wizard")


@tagged("post_install", "-at_install")
class TestZeroMrpRuntime(TransactionCase):
    """Verrouille la sortie de mrp : aucune dépendance runtime résiduelle."""

    @classmethod
    def _module_root(cls):
        return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    @classmethod
    def _iter_py_lines(cls):
        root = cls._module_root()
        for sub in _SCAN_DIRS:
            base = os.path.join(root, sub)
            for dirpath, _dirs, files in os.walk(base):
                for fname in files:
                    if not fname.endswith(".py"):
                        continue
                    full = os.path.join(dirpath, fname)
                    rel = os.path.relpath(full, root).replace(os.sep, "/")
                    with open(full, encoding="utf-8") as fh:
                        for i, line in enumerate(fh, start=1):
                            # Ignore les commentaires purs (docstrings « alias mrp »
                            # tolérées : elles documentent les alias compat).
                            if line.lstrip().startswith("#"):
                                continue
                            yield rel, i, line

    def test_no_mrp_runtime_reference(self):
        scanned = list(self._iter_py_lines())
        self.assertTrue(scanned, "Aucun fichier scanné — chemin module cassé ?")
        for spec in _FORBIDDEN:
            regex, allow = spec["regex"], spec["allow"]
            offenders = sorted({
                "%s:%d" % (rel, ln)
                for rel, ln, line in scanned
                if regex.search(line) and rel not in allow
            })
            self.assertFalse(
                offenders,
                "Référence MRP runtime « %s » réapparue (régression drop mrp) :\n"
                "  %s\n%s\n"
                "→ Recâbler sur le modèle propriétaire engine.* (le drop mrp est "
                "définitif)."
                % (spec["key"], "\n  ".join(offenders), spec["why"]),
            )

    def test_mrp_uninstalled_models_absent(self):
        """Garde runtime : les modèles mrp.* sont hors registry et stock.move
        n'expose plus production_id (champ mrp)."""
        for model in ("mrp.production", "mrp.workorder", "mrp.bom",
                      "mrp.routing.workcenter", "mrp.unbuild"):
            self.assertNotIn(
                model, self.env,
                "%s ne doit plus exister (mrp désinstallé)." % model,
            )
        self.assertNotIn(
            "production_id", self.env["stock.move"]._fields,
            "stock.move.production_id ne doit plus exister (champ mrp).",
        )

    def test_owner_refurbish_models_present(self):
        """Garde positif : les modèles propriétaires existent (sinon les refs
        recâblées n'ont rien sur quoi pointer)."""
        for model in ("engine.refurbish.order", "engine.refurbish.operation",
                      "engine.bom", "engine.workcenter"):
            self.assertIn(model, self.env, "%s doit exister." % model)
        # L'alias compat de remontée OF sur le move existe bien.
        self.assertIn(
            "engine_refurbish_order_id", self.env["stock.move"]._fields,
            "stock.move.engine_refurbish_order_id doit exister (remontée OF).",
        )
