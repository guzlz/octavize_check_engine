# -*- coding: utf-8 -*-
"""Tests unitaires v3.23 — refonte engine.control.* tableaux imbriqués.

Tag : engine_v3_23 (run via : odoo-bin --test-tags engine_v3_23).
"""
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("engine_v3_23", "post_install", "-at_install")
class TestEngineControlV23(TransactionCase):
    """Tests des invariants v3.23 : seed, structure imbriquée, matching."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Template = cls.env["engine.control.template"]
        cls.Section = cls.env["engine.control.template.section"]
        cls.ProductGroup = cls.env["engine.control.template.product_group"]
        cls.Subsection = cls.env["engine.control.template.subsection"]
        cls.Line = cls.env["engine.control.template.line"]

    # v3.24-l-nonies (2026-05-15) : DROP test_seed_business_templates_exists +
    # test_v1_tolerances_correct + test_template_section_cascade +
    # test_only_one_catchall_per_template — utilisaient le field `code` qui est
    # supprimé. Plus de seeds XML (le user crée les templates via UI), donc
    # plus de matching par code dans les tests.

    # v3.24-l (2026-05-15) : DROP test_seed_rectif_vilo_variants — le model
    # engine.crankshaft.variant est supprimé, le ciblage par variant est
    # désormais sur product.template.attribute.value natif Odoo (cf
    # test product_tmpl_id + product_attribute_value_ids dédié).

    def test_no_legacy_models(self):
        """engine.control.category et engine.control.tolerance ont été droppés."""
        self.assertNotIn("engine.control.category", self.env)
        self.assertNotIn("engine.control.tolerance", self.env)

    def test_no_legacy_product_fields(self):
        """product.template legacy fields droppés."""
        Template = self.env["product.template"]
        self.assertNotIn("engine_control_rectif_macro", Template._fields)
        self.assertNotIn("is_engine_rectif_subassembly", Template._fields)
        # v3.24-n (2026-05-15) : engine_rectif_operation_id dropé (catalogue
        # engine.workorder.operation supprimé), remplacé par Selection
        # engine_rectif_mode.
        self.assertNotIn("engine_rectif_operation_id", Template._fields)
        self.assertIn("engine_rectif_mode", Template._fields)

    def test_subsection_positions_modes(self):
        """positions_mode est restreint à 2 valeurs : single / fixed."""
        valid = {"single", "fixed"}
        actual = set(dict(self.Subsection._fields["positions_mode"].selection).keys())
        self.assertEqual(actual, valid)

    def test_product_group_structure(self):
        """v3.23-p : 4 niveaux — section → product_group → subsection → line."""
        self.assertIn("engine.control.template.product_group", self.env)
        self.assertIn("product_group_id", self.Subsection._fields)
        # subsection.section_id devient related store via product_group_id
        self.assertIn("section_id", self.Subsection._fields)
        # target_mode + rectif_operation_id sur subsection : droppés (remontés sur product_group)
        self.assertNotIn("target_mode", self.Subsection._fields)
        self.assertNotIn("rectif_operation_id", self.Subsection._fields)

    # v3.24-l-nonies (2026-05-15) : DROP test_template_section_cascade et
    # test_only_one_catchall_per_template (créaient des templates avec
    # code+phase, fields supprimés).
