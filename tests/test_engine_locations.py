# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).
"""Phase A — vérifie la refonte arbre stock.location CHECK ENGINE.

Trois axes :
  * tous les champs res.company.engine_location_* attendus sont résolus
    pour la company CHKEN ;
  * une location pointée par un champ company avec ondelete='restrict'
    ne peut pas être supprimée silencieusement ;
  * aucun fichier .py vivant de models/ ou wizard/ ne contient plus
    d'env.ref direct vers les xml_ids de locations (hors la fabrique
    idempotente de res_company.py).
"""

import os
import re

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, tagged


EXPECTED_LOCATION_FIELDS = (
    "engine_location_repair_id",
    "engine_location_reconditioned_id",
    "engine_location_scrap_id",
    "engine_location_disassembly_bench_id",
    "engine_location_sandblasting_id",
    "engine_location_magasin_id",
    "engine_location_rectification_id",
    "engine_location_assembly_bench_id",
    # v19.0.31.0.23 : engine_location_reception_id DROPPÉ (fusion avec Valo).
)


@tagged("engine_locations", "post_install", "-at_install")
class TestEngineLocations(TransactionCase):
    def setUp(self):
        super().setUp()
        self.chken = self.env["res.company"].search(
            [("name", "=", "CHECK ENGINE")], limit=1,
        )
        if not self.chken:
            self.skipTest("Company CHECK ENGINE not present in this DB.")

    def test_engine_locations_resolved_via_company(self):
        """Chaque champ engine_location_*_id attendu doit être renseigné
        sur la company CHKEN (la fabrique idempotente
        _ensure_engine_locations_for_company doit avoir tourné au boot)."""
        for field_name in EXPECTED_LOCATION_FIELDS:
            self.assertTrue(
                hasattr(self.chken, field_name),
                "res.company doit exposer le champ %s" % field_name,
            )
            value = self.chken[field_name]
            self.assertTrue(
                bool(value),
                "company.%s doit être renseigné sur CHKEN" % field_name,
            )

    def test_drop_location_referenced_by_company_raises(self):
        """ondelete='restrict' sur engine_location_assembly_bench_id doit
        empêcher la suppression de la location pointée. (Seuls les 2 nouveaux
        champs créés en Phase A portent ondelete=restrict ; les legacy ne l'ont
        pas et sont hors scope de ce test.)"""
        loc = self.chken.engine_location_assembly_bench_id
        if not loc:
            self.skipTest("CHKEN n'a pas de engine_location_assembly_bench_id.")
        # On capte large : IntegrityError (psycopg2) ou UserError (Odoo).
        # En Odoo 19 le restrict remonte sous forme d'IntegrityError au
        # commit du savepoint, donc on tente l'unlink dans un savepoint.
        raised = False
        try:
            with self.env.cr.savepoint():
                loc.unlink()
        except Exception as exc:  # noqa: BLE001
            raised = True
            # On vérifie juste qu'on a bien levé quelque chose (intégrité
            # ou ACL ou UserError) — l'important c'est que la location
            # n'a PAS été supprimée.
            self.assertTrue(
                isinstance(exc, (UserError, Exception)),
                "L'unlink doit lever une exception, pas passer silencieusement.",
            )
        self.assertTrue(
            raised,
            "loc.unlink() devait raise car la location est référencée "
            "par res.company.engine_location_assembly_bench_id (ondelete=restrict).",
        )
        # Sanity check : la location existe toujours.
        self.assertTrue(
            loc.exists(),
            "La location protégée ne doit pas avoir été supprimée.",
        )

    def test_engine_scrap_location_is_native_inventory_usage(self):
        """v19.0.31.0.9 (Phase A9) : `engine_location_scrap_id` doit pointer
        sur la Scrap location native Odoo (usage='inventory'), pas sur un
        duplicate internal custom historique. Garantit l'alignement avec la
        sémantique stock.scrap (qui cible automatiquement les locations
        usage='inventory')."""
        scrap = self.chken.engine_location_scrap_id
        if not scrap:
            self.skipTest(
                "CHKEN n'a pas de engine_location_scrap_id (cas company "
                "neuve sans Scrap natif Odoo encore créé)."
            )
        self.assertEqual(
            scrap.usage,
            "inventory",
            "engine_location_scrap_id doit pointer sur le Scrap natif Odoo "
            "(usage='inventory'), pas sur une internal custom. Actuel : "
            "usage=%s, name=%s, id=%s" % (scrap.usage, scrap.name, scrap.id),
        )

    def test_no_envref_location_in_models(self):
        """Aucun fichier .py vivant de models/ et wizard/ ne doit
        contenir d'env.ref("octavize_check_engine.location_…") direct.
        Exception : res_company.py contient la fabrique idempotente qui
        utilise raise_if_not_found=False — toléré."""
        # Remonte au répertoire du module à partir du fichier de test.
        module_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        targets = [
            os.path.join(module_dir, "models"),
            os.path.join(module_dir, "wizard"),
        ]
        pattern = re.compile(
            r"""env\.ref\(\s*['"]octavize_check_engine\.location_"""
        )
        offenders = []
        for base in targets:
            if not os.path.isdir(base):
                continue
            for root, _dirs, files in os.walk(base):
                for fname in files:
                    if not fname.endswith(".py"):
                        continue
                    if fname == "res_company.py":
                        # Fabrique idempotente, autorisée.
                        continue
                    fpath = os.path.join(root, fname)
                    with open(fpath, "r", encoding="utf-8") as fh:
                        content = fh.read()
                    if pattern.search(content):
                        offenders.append(fpath)
        self.assertFalse(
            offenders,
            "env.ref vers une location toujours présent dans : %s" % offenders,
        )
