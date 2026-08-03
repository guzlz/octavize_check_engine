from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestEngineIsToReplace(TransactionCase):
    """v19.0.36.33.0 (S9) — garde-fou du helper stock.quant._engine_is_to_replace.

    Ce helper a remplacé le champ stocké engine_unified_status (droppé v24→v31).
    Il pilote les gates WO Fab + le scrap auto sablage. Ces tests vérifient
    qu'il est appelable et retourne False sur les branches déterministes
    (pas de dossier engine / qty<=0), = régression-guard du drop.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.ref("base.main_company")
        cls.Quant = cls.env["stock.quant"]

    def test_01_helper_exists_and_callable(self):
        """Le helper existe sur stock.quant et s'appelle sans crash."""
        self.assertTrue(
            hasattr(self.Quant, "_engine_is_to_replace"),
            "stock.quant._engine_is_to_replace doit exister (remplaçant du "
            "champ engine_unified_status droppé en S9).",
        )

    def test_02_field_engine_unified_status_dropped(self):
        """Le champ engine_unified_status ne doit PLUS exister (drop S9)."""
        self.assertNotIn(
            "engine_unified_status", self.Quant._fields,
            "engine_unified_status devait être droppé (S9) — remplacé par "
            "le helper non-stocké _engine_is_to_replace.",
        )

    def test_03_quant_without_dossier_is_not_to_replace(self):
        """Un quant sans dossier engine (stock magasin) → jamais to_replace."""
        product = self.env["product.product"].create({
            "name": "TEST piece S9 helper",
            "type": "consu",
            "is_storable": True,
        })
        loc = self.env["stock.location"].search(
            [("usage", "=", "internal"), ("company_id", "in",
              [self.company.id, False])], limit=1,
        )
        self.env["stock.quant"]._update_available_quantity(product, loc, 3.0)
        quant = self.env["stock.quant"].search([
            ("product_id", "=", product.id), ("location_id", "=", loc.id),
        ], limit=1)
        self.assertTrue(quant, "quant de test créé")
        self.assertFalse(
            quant._engine_is_to_replace(),
            "Un quant sans dossier engine ne doit jamais être 'to_replace'.",
        )

    def test_04_exclude_always_replace_param(self):
        """Le param exclude_always_replace (cas GARANTIE) est accepté."""
        product = self.env["product.product"].create({
            "name": "TEST piece S9 helper 2",
            "type": "consu",
            "is_storable": True,
        })
        loc = self.env["stock.location"].search(
            [("usage", "=", "internal"), ("company_id", "in",
              [self.company.id, False])], limit=1,
        )
        self.env["stock.quant"]._update_available_quantity(product, loc, 1.0)
        quant = self.env["stock.quant"].search([
            ("product_id", "=", product.id), ("location_id", "=", loc.id),
        ], limit=1)
        # Ne doit pas crasher avec le param + retourne False (pas de dossier).
        self.assertFalse(quant._engine_is_to_replace(exclude_always_replace=True))
