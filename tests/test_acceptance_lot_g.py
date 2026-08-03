# -*- coding: utf-8 -*-
"""LOT G (v19.0.38.169.0) — Tests d'acceptation des invariants cœur.

Filet CI AVANT le R2 navigateur. Couvre les 3 invariants de la refonte (chariots
supprimés → isolation par OWNER natif, rectif culasse en SOUS-OF avec gate
cascade, garde-fou ES anti sur-facturation) sans dépendre des seeds produit
(moteur 422 / BOM 72). Données minimales construites à la main.

  - TestOwnerIsolationLotG   : 2 clients, même produit/emplacement → la réservation
                               restreinte par owner (restrict_partner_id) ne croise
                               jamais les pièces de l'autre client.
  - TestSubOfCascadeGateLotG : la FAB carrier (assembly) reste BLOQUÉE tant qu'un
                               sous-OF (parent_refurbish_order_id) n'est pas
                               done/cancel ; débloquée une fois terminé.
  - TestEsNoOverbillLotG     : _es_included_product_ids LÈVE une ValidationError
                               quand le modèle moteur (ou sa BOM) manque, au lieu
                               de tout facturer en silence (garde-fou Lot A).
"""
from odoo.exceptions import UserError, ValidationError
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestOwnerIsolationLotG(TransactionCase):
    """Isolation par owner natif (remplace l'isolation par colis chariot)."""

    def setUp(self):
        super().setUp()
        self.chken = self.env["res.company"].search(
            [("name", "=", "CHECK ENGINE")], limit=1
        )
        if not self.chken:
            self.skipTest("Company CHECK ENGINE absente.")
        self.wh = self.env["stock.warehouse"].search(
            [("company_id", "=", self.chken.id)], limit=1
        )
        if not self.wh:
            self.skipTest("Aucun entrepôt CHKEN.")
        self.lot_stock = self.wh.lot_stock_id
        Loc = self.env["stock.location"]
        self.atelier = Loc.create({
            "name": "TEST OWNER WIP G", "usage": "internal",
            "location_id": self.lot_stock.id, "company_id": self.chken.id,
        })
        self.prod = self.env["product.product"].create({
            "name": "TEST OWNER PART G", "type": "consu", "is_storable": True,
        })
        self.prod_loc = self.chken.engine_location_production_id or self.lot_stock
        Partner = self.env["res.partner"]
        self.cA = Partner.create({"name": "OWNER A G", "company_id": self.chken.id})
        self.cB = Partner.create({"name": "OWNER B G", "company_id": self.chken.id})
        Quant = self.env["stock.quant"].sudo()
        # 1 pièce de A et 1 de B, MÊME produit, MÊME emplacement.
        Quant._update_available_quantity(self.prod, self.atelier, 1.0, owner_id=self.cA)
        Quant._update_available_quantity(self.prod, self.atelier, 1.0, owner_id=self.cB)

    def _reserve(self, owner):
        mv = self.env["stock.move"].create({
            "product_id": self.prod.id, "product_uom": self.prod.uom_id.id,
            "product_uom_qty": 1.0, "location_id": self.lot_stock.id,
            "location_dest_id": self.prod_loc.id, "company_id": self.chken.id,
            "restrict_partner_id": owner.id,
        })
        mv._action_confirm()
        mv._action_assign()
        return mv

    def test_reservation_does_not_cross_owners(self):
        mvA = self._reserve(self.cA)
        mvB = self._reserve(self.cB)
        ownersA = mvA.move_line_ids.mapped("owner_id")
        ownersB = mvB.move_line_ids.mapped("owner_id")
        self.assertTrue(mvA.move_line_ids, "Le move A doit réserver sa pièce owner=A.")
        self.assertTrue(mvB.move_line_ids, "Le move B doit réserver sa pièce owner=B.")
        self.assertEqual(
            ownersA, self.cA,
            "La réservation restreinte à A ne doit capter QUE des pièces owner=A.",
        )
        self.assertEqual(
            ownersB, self.cB,
            "La réservation restreinte à B ne doit capter QUE des pièces owner=B.",
        )
        self.assertNotIn(
            self.cB.id, ownersA.ids,
            "Le client A ne doit JAMAIS réserver une pièce owner=B (isolation).",
        )


@tagged("post_install", "-at_install")
class TestSubOfCascadeGateLotG(TransactionCase):
    """Gate cascade : la FAB carrier attend ses sous-OF (rectif culasse)."""

    def setUp(self):
        super().setUp()
        self.chken = self.env["res.company"].search(
            [("name", "=", "CHECK ENGINE")], limit=1
        )
        if not self.chken:
            self.skipTest("Company CHECK ENGINE absente.")
        self.motor = self.env["product.product"].create({
            "name": "TEST CASCADE MOTOR G", "type": "consu",
            "is_storable": True, "tracking": "serial",
        })
        self.subprod = self.env["product.product"].create({
            "name": "TEST CASCADE CULASSE G", "type": "consu", "is_storable": True,
        })
        RO = self.env["engine.refurbish.order"]
        self.carrier = RO.create({
            "refurbished_product_id": self.motor.id,
            "workflow_type": "matching", "company_id": self.chken.id,
        })
        Op = self.env["engine.refurbish.operation"]
        # Carrier : un prédécesseur (sablage) done + l'assembly (FAB) à tester.
        self.carrier_sabl = Op.create({
            "order_id": self.carrier.id, "name": "Sablage",
            "operation_type": "sablage", "sequence": 20, "state": "done",
        })
        self.carrier_fab = Op.create({
            "order_id": self.carrier.id, "name": "Assemblage final",
            "operation_type": "assembly", "sequence": 90, "state": "ready",
        })
        # Sous-OF rattaché au carrier (parent_refurbish_order_id).
        self.sub = RO.create({
            "refurbished_product_id": self.subprod.id,
            "workflow_type": "matching", "company_id": self.chken.id,
            "parent_refurbish_order_id": self.carrier.id,
        })

    def test_fab_blocked_while_subof_pending(self):
        self.assertIn(
            self.sub, self.carrier.child_refurbish_order_ids,
            "Le sous-OF doit être listé dans child_refurbish_order_ids du carrier.",
        )
        reason = self.carrier_fab._engine_start_blocking_reason()
        self.assertTrue(
            reason,
            "La FAB carrier doit être BLOQUÉE tant que le sous-OF n'est pas done.",
        )
        self.assertIn(
            "Sous-OF", reason,
            "La raison de blocage doit mentionner les sous-OF non terminés.",
        )
        with self.assertRaises(UserError):
            self.carrier_fab.button_start()

    def test_fab_unblocked_when_subof_done(self):
        # Sous-OF terminé (done) → la cascade ne bloque plus la FAB.
        self.sub.state = "done"
        reason = self.carrier_fab._engine_start_blocking_reason()
        self.assertFalse(
            reason,
            "La FAB carrier doit être débloquée une fois le sous-OF done "
            "(raison restante: %s)." % reason,
        )

    def test_fab_unblocked_when_subof_cancel(self):
        # Un sous-OF annulé (cancel) ne doit pas non plus bloquer la cascade.
        self.sub.state = "cancel"
        self.assertFalse(
            self.carrier_fab._engine_start_blocking_reason(),
            "Un sous-OF annulé ne doit pas bloquer la FAB carrier.",
        )


@tagged("post_install", "-at_install")
class TestEsNoOverbillLotG(TransactionCase):
    """Garde-fou ES (Lot A) : pas de sur-facturation silencieuse."""

    def setUp(self):
        super().setUp()
        self.chken = self.env["res.company"].search(
            [("name", "=", "CHECK ENGINE")], limit=1
        )
        if not self.chken:
            self.skipTest("Company CHECK ENGINE absente.")
        self.client = self.env["res.partner"].create({
            "name": "TEST ES CLIENT G", "company_id": self.chken.id,
        })
        # template_id est requis sur engine.control.session → on construit un
        # modèle minimal (type get-or-create) pour pouvoir instancier la session.
        ctype = self.env.ref(
            "octavize_check_engine.control_type_valorisation",
            raise_if_not_found=False,
        ) or self.env["engine.control.type"].create({
            "name": "TEST CT G", "code": "test_ct_g",
        })
        template = self.env["engine.control.template"].create({
            "name": "TEST TPL G", "control_type_id": ctype.id,
            "company_id": self.chken.id,
        })
        # Session : seul chemin d'appel de _es_included_product_ids
        # (cf docstring : aucun compute d'affichage ne le lit).
        self.session = self.env["engine.control.session"].create({
            "template_id": template.id, "is_preview": True,
        })

    def _es_dossier(self, motor_model=False):
        vals = {
            "type_OF": "ES", "partner_id": self.client.id,
            "company_id": self.chken.id,
        }
        if motor_model:
            vals["motor_model_id"] = motor_model.id
        return self.env["engine.dossier"].create(vals)

    def test_raises_when_motor_model_missing(self):
        dossier = self._es_dossier(motor_model=False)
        with self.assertRaises(
            ValidationError,
            msg="ES sans modèle moteur DOIT lever (anti sur-facturation), "
                "pas retourner un set vide qui facturerait toutes les pièces.",
        ):
            self.session._es_included_product_ids(dossier)

    def test_raises_when_model_has_no_bom(self):
        # Modèle moteur présent mais SANS BOM racine → même garde-fou
        # (impossible de savoir quelles pièces sont incluses au forfait ES).
        motor = self.env["product.product"].create({
            "name": "TEST ES MOTOR NO BOM G", "type": "consu", "is_storable": True,
        })
        dossier = self._es_dossier(motor_model=motor)
        with self.assertRaises(ValidationError):
            self.session._es_included_product_ids(dossier)
