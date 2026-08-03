# -*- coding: utf-8 -*-
"""v19.0.38.38.0 — NoGo client (refus diagnostic) sur le modèle propriétaire.

Verrouille item 2 : engine.refurbish.order.action_reject_pre_of (port du défunt
wizard mrp) passe l'OF en état terminal `refused` (≠ cancel) et le dossier en
`refuse`, en annulant les opérations non terminées.

Cas testé = NoGo AVANT démontage (pas de chariot, pas de moteur en stock) : le
retour client est un no-op (rien à renvoyer), mais l'arrêt métier doit aboutir.
La création de dossier est gardée (skipTest) car elle a des effets de bord
(folder Documents) selon la configuration de l'instance.
"""
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestNoGoRefurbish(TransactionCase):

    def setUp(self):
        super().setUp()
        self.chken = self.env["res.company"].search(
            [("name", "=", "CHECK ENGINE")], limit=1
        )
        if not self.chken:
            self.skipTest("Company CHECK ENGINE absente.")
        self.product = self.env["product.product"].create({
            "name": "TEST NOGO MOTEUR v38.38",
            "type": "consu", "is_storable": True, "tracking": "serial",
        })
        partner = self.env["res.partner"].create({"name": "TEST NOGO CLIENT"})
        try:
            self.dossier = self.env["engine.dossier"].create({
                "partner_id": partner.id,
                "type_OF": "MATCHING",
                "product_kind": "moteur",
                "company_id": self.chken.id,
                # motor_serie_id requis pour un dossier MATCHING.
                "motor_serie_id": self.product.product_tmpl_id.id,
                "motor_model_id": self.product.id,
            })
        except Exception as exc:  # noqa: BLE001
            self.skipTest("Création dossier impossible dans cet env : %s" % exc)
        self.order = self.env["engine.refurbish.order"].create({
            "refurbished_product_id": self.product.id,
            "workflow_type": "matching",
            "company_id": self.chken.id,
            "dossier_id": self.dossier.id,
        })

    def test_reject_sets_refused_and_refuse(self):
        # Pré-condition : NoGo encore applicable.
        self.assertTrue(self.dossier.can_cancel)
        op = self.env["engine.refurbish.operation"].create({
            "order_id": self.order.id, "name": "Démontage",
            "operation_type": "decompose", "sequence": 10, "state": "ready",
        })
        self.order.action_reject_pre_of()
        self.assertEqual(
            self.order.state, "refused",
            "L'OF doit passer en état terminal NoGo 'refused' (≠ cancel).",
        )
        self.assertEqual(
            self.dossier.state, "refuse",
            "Le dossier doit passer en 'refuse'.",
        )
        self.assertEqual(
            op.state, "cancel",
            "Les opérations non terminées doivent être annulées au NoGo.",
        )

    def test_reject_blocked_after_point_of_no_return(self):
        # Une fois la fabrication engagée, le NoGo classique n'est plus possible.
        self.dossier.state = "assemblage"
        self.assertFalse(self.dossier.can_cancel)
        from odoo.exceptions import UserError
        with self.assertRaises(UserError):
            self.order.action_reject_pre_of()
