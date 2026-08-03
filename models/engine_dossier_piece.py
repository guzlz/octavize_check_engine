# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).

from odoo import _, api, fields, models

# v19.0.38.x — Mapping product.category -> préfixe barcode, par XMLID (robuste aux
# renommages FR/EN). AVANT : mapping par NOM anglais (« Engine Block »…) qui ne
# matchait jamais les catégories FR seedées → category_code restait vide.
CATEGORY_XMLID_TO_PREFIX = {
    "octavize_check_engine.category_engine_block": "BL",
    "octavize_check_engine.category_engine_head": "CU",
    "octavize_check_engine.category_engine_crankshaft": "VL",
    "octavize_check_engine.category_engine_ims": "IM",
    "octavize_check_engine.category_engine_piston": "PI",
}


class EngineDossierPiece(models.Model):
    """Plan 03 §3.1 — pièce à usiner d'un dossier USINAGE.

    Une ligne par pièce reçue (ou extraite d'un démontage). Porte les
    flags de traitement (démontage / métrologie / sablage), le verdict
    diagnostic, les opérations d'usinage sélectionnées et l'état de la
    pièce dans le flux.
    """

    _name = "engine.dossier.piece"
    _description = "Pièce à usiner (dossier Usinage)"
    _inherit = ["mail.thread"]
    _order = "sequence, id"

    dossier_id = fields.Many2one(
        "engine.dossier",
        required=True,
        ondelete="cascade",
        index=True,
        domain=[("type_OF", "=", "USINAGE")],
    )
    sequence = fields.Integer(default=10)
    product_id = fields.Many2one(
        "product.product", required=True, tracking=True,
    )
    qty = fields.Float(default=1.0, required=True)
    lot_id = fields.Many2one("stock.lot", tracking=True)
    barcode = fields.Char(related="lot_id.name", store=True, string="Barcode")
    category_code = fields.Char(
        compute="_compute_category_code", store=True,
        help="Préfixe de code-barres dérivé de la catégorie de la pièce "
             "(BL bloc, CU culasse, VL vilebrequin, etc.).",
    )

    # ─── Options de traitement ──────────────────────────────────────
    need_dismantling = fields.Boolean(
        string="Valorisation requise", default=False,
        help="Coché si la pièce reçue doit d'abord être démontée avant usinage.",
    )
    need_metrology = fields.Boolean(string="Métrologie requise", default=True)
    need_sandblasting = fields.Boolean(string="Sablage requis", default=False)

    # v3.24-n (2026-05-15) : DROP selected_operation_ids (M2m vers
    # engine.workorder.operation supprimé). La sélection des sous-ensembles à
    # rectifier passe désormais par les WO Rectif auto-créés à la réception
    # (engine_dossier._ensure_rectif_workorders_at_reception) + les sessions
    # engine.control.* pour la facturation.
    metrology_measures = fields.Text(
        help="Relevés métrologiques de la pièce (texte libre ou JSON).",
    )
    diagnostic_notes = fields.Text()

    # ─── État workflow pur (v19.0.33.0.76) ──────────────────────────
    # Augustin 2026-05-25 : revirement — pas de verdict 3-actions pour
    # Usinage (le diagnostic Usinage = mesures métrologiques qui chiffrent
    # les opérations rectif, pas une décision keep/repair/replace).
    # State = workflow pur aligné sur les WO de la MO USINAGE.
    #
    # Workflow USINAGE :
    #   expected   → reçue logistique (validate picking incoming)
    #   received   → WO Valo started = en cours de métrologie/diagnostic
    #              → CQ Valo validé   = opérations chiffrées (lignes SO)
    #   quoted     → accord client    = rectif lancée
    #   in_progress → WO Rectif done  = pièce rectifiée
    #   repaired   → picking outgoing validé = retour client effectif
    #   returned   → terminal livré
    state = fields.Selection(
        selection=[
            ("expected", "À recevoir"),
            ("received", "Reçue"),
            ("in_diagnosis", "Diagnostic en cours"),
            ("quoted", "Devis chiffré"),
            ("in_progress", "Rectif en cours"),
            ("repaired", "Rectifiée"),
            ("returned", "Retournée client"),
        ],
        default="expected",
        tracking=True,
        index=True,
    )

    # ─── Liens ──────────────────────────────────────────────────────
    # v19.0.33.0.110 (Augustin 2026-05-25) — refonte : 1 MO USINAGE par
    # pièce reçue (drop product=Moteur générique). L'historique des MO
    # créées pour cette pièce est exposé via O2m production_ids, ce qui
    # permet de recréer une nouvelle MO si la précédente est cancelée.
    production_ids = fields.One2many(
        "engine.refurbish.order",
        "engine_dossier_piece_id",
        string="MO Usinage",
        help="Tous les OF Usinage créés pour cette pièce. Une seule est "
             "active à la fois (les autres sont terminés ou annulés).",
    )
    production_id = fields.Many2one(
        "engine.refurbish.order",
        string="MO Usinage (active)",
        compute="_compute_active_production",
        store=True,
        help="OF Usinage en cours sur cette pièce (premier non terminé/annulé).",
    )

    @api.depends("production_ids.state")
    def _compute_active_production(self):
        for rec in self:
            active = rec.production_ids.filtered(
                lambda p: p.state not in ("cancel", "done")
            )[:1]
            rec.production_id = active

    parent_piece_id = fields.Many2one(
        "engine.dossier.piece",
        help="Si cette pièce a été extraite du démontage d'une pièce-mère.",
    )
    child_piece_ids = fields.One2many(
        "engine.dossier.piece", "parent_piece_id",
    )

    company_id = fields.Many2one(
        related="dossier_id.company_id", store=True, readonly=True,
    )

    @api.depends("product_id.categ_id")
    def _compute_category_code(self):
        # Résolution par XMLID (robuste aux renommages), remontée de hiérarchie.
        id_to_prefix = {}
        for xmlid, prefix in CATEGORY_XMLID_TO_PREFIX.items():
            categ_ref = self.env.ref(xmlid, raise_if_not_found=False)
            if categ_ref:
                id_to_prefix[categ_ref.id] = prefix
        for rec in self:
            categ = rec.product_id.categ_id
            code = ""
            while categ:
                if categ.id in id_to_prefix:
                    code = id_to_prefix[categ.id]
                    break
                categ = categ.parent_id
            rec.category_code = code

    def name_get(self):
        result = []
        for rec in self:
            parts = []
            if rec.barcode:
                parts.append(rec.barcode)
            if rec.product_id:
                parts.append(rec.product_id.display_name)
            result.append((rec.id, " — ".join(parts) or _("Pièce")))
        return result
