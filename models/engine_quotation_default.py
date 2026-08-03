# -*- coding: utf-8 -*-
"""Produits par défaut à pré-remplir sur un devis créé depuis un dossier.

v3.22.27 (2026-05-12) — décision Augustin : externaliser le hardcoding qui
vivait dans engine.dossier._prepare_quotation_context (MATCHING → produit
reconditionnement, ES → motor_model + reprise, USINAGE/GARANTIE → vide).

Modèle simple paramétrable depuis CHECK ENGINE > Configuration. Permet
d'ajouter / supprimer / réordonner des lignes par type d'OF sans toucher
au code. Le champ `product_source` permet de substituer dynamiquement le
moteur du dossier (cas ES) à la place d'un product_id figé.
"""
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class EngineQuotationDefaultLine(models.Model):
    _name = "engine.quotation.default.line"
    _description = "Devis — produits par défaut par type d'OF"
    _order = "type_OF, sequence, id"

    company_id = fields.Many2one(
        "res.company",
        string="Société",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    type_OF = fields.Selection(
        selection=[
            ("MATCHING", "Matching"),
            ("ES", "Échange Standard"),
            ("USINAGE", "Usinage"),
            ("GARANTIE", "Garantie"),
        ],
        string="Type d'OF",
        required=True,
        index=True,
    )
    sequence = fields.Integer(default=10)
    product_source = fields.Selection(
        selection=[
            ("fixed", "Produit fixe"),
            ("dossier_motor_model", "Moteur du dossier"),
            ("forfait_motor_code", "Forfait selon le moteur du dossier"),
            ("note", "Note (texte libre, non facturé)"),
        ],
        default="fixed",
        required=True,
        help=(
            "Comment choisir le produit ajouté au devis. « Produit fixe » : "
            "le produit ci-dessous. « Moteur du dossier » : le moteur saisi "
            "sur le dossier. « Forfait selon le moteur » : la variante du "
            "produit ci-dessous correspondant au code moteur du dossier. "
            "« Note » : une ligne de section/note non facturée (texte = champ "
            "Note), ex. mention « Reprise ancien moteur » en ES."
        ),
    )
    product_id = fields.Many2one(
        "product.product",
        string="Produit",
        ondelete="restrict",
        help="Produit ajouté au devis (ou gabarit selon la source choisie). "
             "Ignoré si la source est « Moteur du dossier ».",
    )
    product_uom_qty = fields.Float(
        string="Quantité",
        default=1.0,
        required=True,
        digits="Product Unit",
    )
    active = fields.Boolean(default=True)
    note = fields.Char(
        help="Note libre pour l'admin métier (rappel, contexte, etc.).",
    )

    name = fields.Char(compute="_compute_name", store=True)

    @api.depends("type_OF", "product_source", "product_id", "product_uom_qty")
    def _compute_name(self):
        for rec in self:
            if rec.product_source == "note":
                note = rec.note or _("Reprise de l'ancien moteur")
                rec.name = f"[{rec.type_OF or '?'}] Note : {note}"
                continue
            if rec.product_source == "dossier_motor_model":
                label = _("Moteur du dossier")
            else:
                label = rec.product_id.display_name or _("(non renseigné)")
            qty = rec.product_uom_qty or 1.0
            rec.name = f"[{rec.type_OF or '?'}] {label} × {qty:g}"

    @api.constrains("product_source", "product_id")
    def _check_product_required_for_fixed(self):
        for rec in self:
            if rec.product_source == "fixed" and not rec.product_id:
                raise ValidationError(_(
                    "Renseigner un produit pour la source 'Produit fixe' "
                    "(ligne %s).", rec.name or rec.type_OF,
                ))

    @api.model
    def _build_order_lines_for_dossier(self, dossier):
        """Retourne une liste de tuples (0, 0, vals) pour `sale.order.line`
        prêts à être injectés dans `default_order_line` d'un nouveau devis.

        Lit toutes les lignes actives matchant ``dossier.type_OF``, dans
        l'ordre `sequence`. Substitue le motor_model_id du dossier si la
        source l'exige.
        """
        if not dossier or not dossier.type_OF:
            return []
        lines = self.search([
            ("type_OF", "=", dossier.type_OF),
            ("active", "=", True),
        ], order="sequence, id")
        order_lines = []
        for line in lines:
            # Ligne note non facturée (ex. « Reprise ancien moteur » en ES) :
            # display_type='line_note', pas de produit ni de prix.
            if line.product_source == "note":
                order_lines.append((0, 0, {
                    "display_type": "line_note",
                    "name": line.note or _("Reprise de l'ancien moteur"),
                }))
                continue
            if line.product_source == "dossier_motor_model":
                if not dossier.motor_model_id:
                    continue
                product = dossier.motor_model_id
            elif line.product_source == "forfait_motor_code":
                product = line._resolve_forfait_variant(dossier)
            else:
                product = line.product_id
            if not product:
                continue
            order_lines.append((0, 0, {
                "product_id": product.id,
                "product_uom_qty": line.product_uom_qty or 1.0,
            }))
        return order_lines

    def _resolve_forfait_variant(self, dossier):
        """Résout la variante de forfait dont le code moteur == celui du dossier.

        `self.product_id` sert de gabarit : on prend son template (forfait
        reconditionnement / échange standard / montage, varianté par l'attribut
        'Code Moteur Porsche') et on cherche la variante dont la valeur
        d'attribut correspond au code moteur du dossier. Fallback sur
        `self.product_id` si aucune correspondance (forfait non encore varianté
        pour ce code) afin de ne jamais produire un devis vide.
        """
        self.ensure_one()
        gabarit = self.product_id
        if not gabarit:
            return self.env["product.product"]
        code = dossier._engine_motor_code() if dossier else False
        if not code:
            return gabarit
        variant = gabarit.product_tmpl_id.product_variant_ids.filtered(
            lambda v: code in v.product_template_attribute_value_ids.mapped("name")
        )[:1]
        return variant or gabarit
