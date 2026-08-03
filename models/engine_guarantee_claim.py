# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).
"""v19.0.38.169.0 (Lot F) — Réclamations garantie (RMA).

Couche additive AU-DESSUS du dossier GARANTIE. Le dossier reste le pivot
opérationnel d'UNE intervention ; la réclamation (claim / RMA) est un parent
OPTIONNEL qui trace la demande client (panne signalée → validation → prise en
charge) et regroupe les éventuels dossiers GARANTIE ouverts pour la traiter
(plusieurs interventions sur le même moteur = plusieurs dossiers, une seule
réclamation).

Garde-fou : si aucune réclamation n'est créée, le flux GARANTIE fonctionne
exactement comme avant (cf engine.warranty.open.wizard). La réclamation ne
crée/lie rien tant qu'on ne passe pas par le helper dossier._link_to_warranty_claim().
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class EngineGuaranteeClaim(models.Model):
    _name = "engine.guarantee.claim"
    _description = "Réclamation garantie (RMA)"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"

    name = fields.Char(
        string="Référence RMA",
        copy=False,
        readonly=True,
        index=True,
        default=lambda self: _("Nouveau"),
    )
    partner_id = fields.Many2one(
        "res.partner",
        string="Client",
        required=True,
        tracking=True,
    )
    lot_id = fields.Many2one(
        "stock.lot",
        string="Moteur concerné",
        tracking=True,
        help="Lot série du moteur sur lequel la panne est signalée.",
    )
    motor_model_id = fields.Many2one(
        "product.product",
        string="Modèle moteur",
        compute="_compute_motor_model_id",
        store=True,
        readonly=False,
        help="Variante moteur concernée (remontée du lot, modifiable).",
    )
    origin_dossier_id = fields.Many2one(
        "engine.dossier",
        string="Dossier d'origine",
        tracking=True,
        domain="[('type_OF', 'in', ['MATCHING', 'ES', 'GARANTIE'])]",
        help="Dossier MATCHING / ES / GARANTIE qui a fourni le moteur.",
    )
    warranty_tier_id = fields.Many2one(
        "engine.warranty.tier",
        string="Palier de garantie",
        compute="_compute_warranty_tier_id",
        store=True,
        readonly=False,
        help="Palier M9 du moteur, hérité du dossier d'origine (modifiable).",
    )
    date_claim = fields.Date(
        string="Date de réclamation",
        default=fields.Date.context_today,
        tracking=True,
    )
    symptom_description = fields.Text(
        string="Panne signalée",
        help="Description du défaut signalé par le client.",
    )
    state = fields.Selection(
        selection=[
            ("new", "Nouvelle"),
            ("approved", "Prise en charge"),
            ("rejected", "Refusée"),
            ("closed", "Clôturée"),
        ],
        default="new",
        required=True,
        tracking=True,
    )
    decision_note = fields.Text(
        string="Note de décision",
        help="Motifs de la prise en charge / du refus de la réclamation.",
    )
    claim_line_ids = fields.One2many(
        "engine.guarantee.claim.line",
        "claim_id",
        string="Pièces / défauts réclamés",
    )
    dossier_ids = fields.One2many(
        "engine.dossier",
        "warranty_claim_id",
        string="Dossiers garantie",
        help="Dossiers GARANTIE ouverts pour traiter cette réclamation.",
    )
    dossier_count = fields.Integer(
        string="Nb dossiers",
        compute="_compute_dossier_count",
    )
    company_id = fields.Many2one(
        "res.company",
        string="Société",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    currency_id = fields.Many2one(
        "res.currency",
        related="company_id.currency_id",
        readonly=True,
    )
    estimated_cost = fields.Monetary(
        string="Coût estimé",
        currency_field="currency_id",
    )
    actual_cost = fields.Monetary(
        string="Coût réel",
        currency_field="currency_id",
    )

    # ─── Computes ───────────────────────────────────────────────────
    @api.depends("lot_id", "lot_id.motor_model_id")
    def _compute_motor_model_id(self):
        for claim in self:
            if claim.lot_id and claim.lot_id.motor_model_id:
                claim.motor_model_id = claim.lot_id.motor_model_id
            elif not claim.motor_model_id:
                claim.motor_model_id = False

    @api.depends("origin_dossier_id", "origin_dossier_id.warranty_tier_id")
    def _compute_warranty_tier_id(self):
        for claim in self:
            # Ne pas écraser un choix manuel déjà posé.
            if claim.warranty_tier_id:
                continue
            origin = claim.origin_dossier_id
            claim.warranty_tier_id = origin.warranty_tier_id if origin else False

    @api.depends("dossier_ids")
    def _compute_dossier_count(self):
        for claim in self:
            claim.dossier_count = len(claim.dossier_ids)

    # ─── Création (séquence RMA) ────────────────────────────────────
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", _("Nouveau")) == _("Nouveau"):
                seq = self.env["ir.sequence"].next_by_code(
                    "engine.guarantee.claim"
                )
                vals["name"] = seq or _("Nouveau")
        return super().create(vals_list)

    # ─── Actions workflow ───────────────────────────────────────────
    def action_approve(self):
        """new → approved : la réclamation est prise en charge."""
        for claim in self:
            if claim.state != "new":
                raise UserError(
                    _("Seule une réclamation « Nouvelle » peut être prise en "
                      "charge (état actuel : %s).") % claim.state
                )
            claim.state = "approved"

    def action_reject(self):
        """new → rejected : la réclamation est refusée (motif requis)."""
        for claim in self:
            if claim.state != "new":
                raise UserError(
                    _("Seule une réclamation « Nouvelle » peut être refusée "
                      "(état actuel : %s).") % claim.state
                )
            if not (claim.decision_note or "").strip():
                raise UserError(
                    _("Renseigner la note de décision (motif du refus) avant "
                      "de refuser la réclamation.")
                )
            claim.state = "rejected"

    def action_close(self):
        """approved → closed : la prise en charge est terminée."""
        for claim in self:
            if claim.state != "approved":
                raise UserError(
                    _("Seule une réclamation prise en charge peut être clôturée "
                      "(état actuel : %s).") % claim.state
                )
            claim.state = "closed"

    def action_view_dossiers(self):
        """Smart button → dossiers GARANTIE liés à la réclamation."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Dossiers garantie"),
            "res_model": "engine.dossier",
            "domain": [("warranty_claim_id", "=", self.id)],
            "view_mode": "list,form",
            "context": {
                "default_warranty_claim_id": self.id,
                "default_type_OF": "GARANTIE",
                "default_partner_id": self.partner_id.id,
                "default_lot_id": self.lot_id.id if self.lot_id else False,
            },
        }


class EngineGuaranteeClaimLine(models.Model):
    _name = "engine.guarantee.claim.line"
    _description = "Ligne de réclamation garantie"
    _order = "id"

    claim_id = fields.Many2one(
        "engine.guarantee.claim",
        string="Réclamation",
        required=True,
        ondelete="cascade",
        index=True,
    )
    product_id = fields.Many2one(
        "product.product",
        string="Pièce / sous-ensemble",
        help="Pièce ou sous-ensemble réclamé (optionnel).",
    )
    description = fields.Char(
        string="Symptôme / pièce",
        help="Description du défaut ou de la pièce réclamée.",
    )
    lot_id = fields.Many2one(
        "stock.lot",
        string="Lot",
    )
    company_id = fields.Many2one(
        "res.company",
        related="claim_id.company_id",
        store=True,
        index=True,
    )
