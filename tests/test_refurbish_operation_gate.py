# -*- coding: utf-8 -*-
"""v19.0.38.38.0 — Gate de démarrage des opérations + normalisation des états.

Verrouille :
  - item 1 : engine.refurbish.order.state utilise `in_progress` (PAS `progress`)
    et expose l'état terminal NoGo `refused` ;
  - item 6 : button_start refuse une opération hors séquence (prédécesseur non
    terminé) ; autorise une fois le prédécesseur terminé.

Données minimales (pas de BOM requise) : on crée l'OF + ses opérations à la main.
"""
from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestRefurbishOperationGate(TransactionCase):

    def setUp(self):
        super().setUp()
        self.chken = self.env["res.company"].search(
            [("name", "=", "CHECK ENGINE")], limit=1
        )
        if not self.chken:
            self.skipTest("Company CHECK ENGINE absente.")
        self.product = self.env["product.product"].create({
            "name": "TEST GATE MOTEUR v38.38",
            "type": "consu",
            "is_storable": True,
            "tracking": "serial",
        })
        self.order = self.env["engine.refurbish.order"].create({
            "refurbished_product_id": self.product.id,
            "workflow_type": "matching",
            "company_id": self.chken.id,
        })
        Op = self.env["engine.refurbish.operation"]
        self.decompose = Op.create({
            "refurbish_order_id": self.order.id, "name": "Démontage",
            "operation_type": "decompose", "sequence": 10, "state": "ready",
        })
        self.sablage = Op.create({
            "refurbish_order_id": self.order.id, "name": "Sablage",
            "operation_type": "sablage", "sequence": 20, "state": "pending",
        })

    def test_order_state_uses_in_progress_not_progress(self):
        states = dict(
            self.env["engine.refurbish.order"]._fields["state"].selection
        )
        self.assertIn("in_progress", states,
                      "L'OF doit avoir l'état 'in_progress'.")
        self.assertNotIn("progress", states,
                         "L'OF ne doit PAS avoir 'progress' (= état opération).")
        self.assertIn("refused", states,
                      "L'OF doit exposer l'état terminal NoGo 'refused'.")

    def test_cannot_start_out_of_sequence(self):
        # Sablage avant que le Démontage soit terminé → bloqué.
        self.assertTrue(
            self.sablage._engine_start_blocking_reason(),
            "Le sablage ne doit pas pouvoir démarrer avant le démontage.",
        )
        with self.assertRaises(UserError):
            self.sablage.button_start()

    def test_can_start_after_predecessor_done(self):
        self.decompose.state = "done"
        # Pas de dossier sur cet OF de test → la gate « Go client » du sablage
        # ne s'applique pas ; seul l'ordonnancement compte.
        self.assertFalse(
            self.sablage._engine_start_blocking_reason(),
            "Le sablage doit être démarrable une fois le démontage terminé.",
        )

    def test_refresh_promotes_ready_after_predecessor(self):
        # pending → ready quand le prédécesseur est terminé (label ↔ gate).
        self.assertEqual(self.sablage.state, "pending")
        self.decompose.state = "done"
        self.order.operation_ids._engine_refresh_ready_states()
        self.assertEqual(
            self.sablage.state, "ready",
            "Le sablage doit passer ready après terminaison du démontage.",
        )
