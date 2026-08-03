from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestRefactor2026Models(TransactionCase):
    """Garde-fous des modèles/champs livrés (refactor 2026 + drop mrp).

    v19.0.38.39.0 — réécrit pour le module 100% propriétaire : les anciens
    asserts sur mrp.routing.workcenter / mrp.production / mrp.bom (modèles
    désinstallés) sont retirés (couverts par test_zero_mrp_runtime). On garde les
    invariants encore pertinents sur engine.* + dossier.
    """

    # ─── Modèles propriétaires présents (drop-in mrp) ───
    def test_refurbish_models_present(self):
        for model in ("engine.refurbish.order", "engine.refurbish.operation",
                      "engine.bom", "engine.workcenter"):
            self.assertIn(model, self.env, "%s doit exister." % model)

    def test_process_template_step_dropped(self):
        """Chariot immobile + génération native : engine.process.template.step
        reste DROPPÉ (plus de steps de process custom)."""
        self.assertNotIn(
            "engine.process.template.step", self.env,
            "engine.process.template.step doit être DROPPÉ.",
        )

    # ─── S5 : costing analytique ───
    def test_s5_dossier_analytic_account(self):
        self.assertIn("analytic_account_id", self.env["engine.dossier"]._fields)

    # ─── S3 : réassort moteur = orderpoint natif ───
    def test_s3_native_orderpoint_available(self):
        self.assertIn("stock.warehouse.orderpoint", self.env)

    # ─── S8 : charte couleurs ───
    def test_s8_report_color_model_and_field(self):
        self.assertIn("engine.report.color", self.env)
        self.assertIn("report_color_hex", self.env["engine.dossier"]._fields)

    # ─── S10 : multi-marque ───
    def test_s10_product_kind(self):
        field = self.env["engine.dossier"]._fields.get("product_kind")
        self.assertTrue(field, "engine.dossier.product_kind doit exister (S10).")
        self.assertEqual(field.required, True)

    # ─── Inc 6 : consommation des pièces = 100% NATIF Odoo ───
    def test_no_custom_cq_consumption_models(self):
        for dropped in (
            "engine.control.template.operation.decision",
            "engine.control.session.operation.decision",
            "engine.control.session.piece.signal",
            "engine.control.template.part.request",
            "engine.control.session.part.request",
        ):
            self.assertNotIn(
                dropped, self.env, "%s doit être supprimé (Inc 6 natif)." % dropped,
            )

    # ─── S2 : garantie ───
    def test_s2_warranty_coverage_and_tier(self):
        self.assertIn("engine.warranty.coverage", self.env)
        self.assertIn("warranty_tier_id", self.env["engine.dossier"]._fields)
