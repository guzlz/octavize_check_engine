# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).
"""v19.0.31.0.10 — tests de la refonte du lookup stock dashboard
constructibilité. La catégorisation passe de "tag d'étagère" à
"lot.repair_state". Tests sur company CHKEN si présente."""

from odoo.tests.common import TransactionCase, tagged


@tagged("engine_constructibility", "post_install", "-at_install")
class TestEngineConstructibility(TransactionCase):
    def setUp(self):
        super().setUp()
        self.chken = self.env["res.company"].search(
            [("name", "=", "CHECK ENGINE")], limit=1
        )
        if not self.chken:
            self.skipTest("Company CHECK ENGINE not present.")
        if not self.chken.engine_location_magasin_id:
            self.skipTest(
                "CHKEN n'a pas de engine_location_magasin_id configuré."
            )
        # Produit serializable (tracking=lot) pour pouvoir poser un lot
        # avec repair_state. On utilise un product custom de test.
        self.product = self.env["product.product"].create({
            "name": "TEST CONSTRUCT v31.0.10",
            "type": "consu",
            "is_storable": True,
            "tracking": "lot",
        })
        # Étagère cible : prend la 1ère sous-location du magasin.
        magasin = self.chken.engine_location_magasin_id
        sub = self.env["stock.location"].search(
            [("location_id", "child_of", magasin.id), ("usage", "=", "internal"), ("id", "!=", magasin.id)],
            limit=1,
        )
        self.test_location = sub or magasin
        self._created_lot_ids = []
        self._created_quant_ids = []

    def tearDown(self):
        # Cleanup : delete created quants + lots pour ne pas polluer.
        if self._created_quant_ids:
            self.env["stock.quant"].browse(self._created_quant_ids).sudo().unlink()
        if self._created_lot_ids:
            self.env["stock.lot"].browse(self._created_lot_ids).sudo().unlink()
        super().tearDown()

    def _seed_lot(self, repair_state, qty=1.0):
        """Crée un lot + un quant qty dans self.test_location."""
        lot = self.env["stock.lot"].create({
            "name": "TEST-%s-%s" % (repair_state, len(self._created_lot_ids)),
            "product_id": self.product.id,
            "company_id": self.chken.id,
            "repair_state": repair_state,
        })
        self._created_lot_ids.append(lot.id)
        quant = self.env["stock.quant"].sudo().create({
            "product_id": self.product.id,
            "lot_id": lot.id,
            "location_id": self.test_location.id,
            "quantity": qty,
        })
        self._created_quant_ids.append(quant.id)
        return lot

    def test_lot_none_counted_as_ready(self):
        self._seed_lot("none", qty=1.0)
        qty = self.chken._engine_qty_repaired_for_product(self.product)
        self.assertEqual(qty, 1.0)

    def test_lot_to_keep_counted_as_ready(self):
        self._seed_lot("to_keep", qty=1.0)
        qty = self.chken._engine_qty_repaired_for_product(self.product)
        self.assertEqual(qty, 1.0)

    def test_lot_repaired_counted_as_ready(self):
        self._seed_lot("repaired", qty=1.0)
        qty = self.chken._engine_qty_repaired_for_product(self.product)
        self.assertEqual(qty, 1.0)

    def test_lot_to_repair_counted_in_to_repair_not_ready(self):
        self._seed_lot("to_repair", qty=2.0)
        self.assertEqual(self.chken._engine_qty_repaired_for_product(self.product), 0.0)
        self.assertEqual(self.chken._engine_qty_to_repair_for_product(self.product), 2.0)

    def test_lot_replaced_and_to_scrap_ignored(self):
        self._seed_lot("replaced", qty=1.0)
        self._seed_lot("to_scrap", qty=1.0)
        self.assertEqual(self.chken._engine_qty_repaired_for_product(self.product), 0.0)
        self.assertEqual(self.chken._engine_qty_to_repair_for_product(self.product), 0.0)

    def test_mixed_lots_in_same_location(self):
        self._seed_lot("none", qty=1.0)
        self._seed_lot("repaired", qty=2.0)
        self._seed_lot("to_repair", qty=3.0)
        self._seed_lot("to_scrap", qty=99.0)
        self.assertEqual(self.chken._engine_qty_repaired_for_product(self.product), 3.0)
        self.assertEqual(self.chken._engine_qty_to_repair_for_product(self.product), 3.0)
