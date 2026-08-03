# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).

# Augustin 2026-05-03 — wizard "Préparation assemblage" pour le magasin.
#
# Ouvert depuis le dashboard magasin (sub_magasin > Constructibilité, click
# sur une carte variant moteur). Affiche, pour chaque pièce de la BOM, les
# trois stocks pertinents (Neuf / Déjà rectifié / Lots à rectifier) plus la
# disponibilité fournisseur, et laisse le magasin choisir librement la
# source à utiliser par ligne (radio). Le bouton "Confirmer la préparation"
# applique les choix : envoie en rectification les lots cochés "Rectifier",
# crée des RFQ pour les pièces "Commander", puis ouvre le wizard de
# reconstruction (assemblage) si tout le reste est couvert.

from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import UserError


SOURCE_PRIORITY = ("neuf", "rectifie", "rectifier", "commander")


class EngineAssemblyPreparationWizard(models.TransientModel):
    _name = "engine.assembly.preparation.wizard"
    _description = "Préparation assemblage moteur (magasin)"

    motor_variant_id = fields.Many2one(
        "product.product",
        string="Variant moteur",
        required=True,
        domain="[('product_tmpl_id.is_engine_recondit', '=', True)]",
    )
    motor_template_id = fields.Many2one(
        "product.template",
        related="motor_variant_id.product_tmpl_id",
        string="Type de moteur",
        readonly=True,
    )
    quantity = fields.Integer(string="Quantité moteur", default=1)

    line_ids = fields.One2many(
        "engine.assembly.preparation.wizard.line",
        "wizard_id",
        string="Pièces BOM",
    )

    proposed_action = fields.Selection(
        selection=[
            ("place_assembly", "Placer + Assembler"),
            ("rectif_assembly", "Rectifier + Assembler"),
            ("rfq_rectif_assembly", "Commander + Rectifier + Assembler"),
            ("blocked", "Choix incomplets"),
        ],
        compute="_compute_proposed_action",
        help="Action déduite des sources choisies sur chaque pièce.",
    )
    proposed_action_label = fields.Char(compute="_compute_proposed_action")

    # ------------------------------------------------------------------
    # Constructeurs
    # ------------------------------------------------------------------
    @api.model
    def open_for_variant(self, variant_id, quantity=1):
        """Crée + ouvre le wizard prérempli pour un variant."""
        Variant = self.env["product.product"].browse(variant_id)
        if not Variant.exists():
            raise UserError(_("Variant moteur introuvable."))
        wizard = self.create({
            "motor_variant_id": variant_id,
            "quantity": quantity or 1,
        })
        wizard._populate_lines()
        return {
            "type": "ir.actions.act_window",
            "name": _("Préparer l'assemblage — %s") % Variant.display_name,
            "res_model": self._name,
            "res_id": wizard.id,
            "view_mode": "form",
            "target": "new",
        }

    def _populate_lines(self):
        """Construit les lignes wizard à partir de la BOM du variant."""
        self.ensure_one()
        Bom = self.env["engine.bom"]
        Lot = self.env["stock.lot"]
        variant = self.motor_variant_id
        if not variant:
            return
        bom = Bom._bom_find(variant, company_id=self.env.company.id).get(variant)
        if not bom:
            raise UserError(_("Aucune BOM trouvée pour ce variant moteur."))
        try:
            lines = bom._get_exploded_bom_lines_for_checklist()
        except Exception:
            lines = bom.bom_line_ids

        company = self.env.company
        magasin_loc = getattr(company, "engine_location_magasin_id", False)
        # Sprint 14.85 : retire fallback engine_location_warehouse_ready_id
        # (champ droppe). Pool repaired sert si magasin_loc absent.
        has_repair_state = "repair_state" in Lot._fields

        line_vals = []
        qty_factor = self.quantity or 1
        for line in lines:
            product = line.product_id
            if not product:
                continue
            qty_required = (
                float(getattr(line, "product_qty", 1.0) or 1.0) * qty_factor
            )

            if magasin_loc:
                qty_neuf = product.with_context(location=magasin_loc.id).qty_available
            elif company.engine_location_repaired_ids:
                qty_neuf = company._engine_qty_repaired_for_product(product)
            else:
                qty_neuf = product.qty_available

            qty_rectifie = 0.0
            qty_to_repair = 0.0
            if has_repair_state:
                lots_rectifie = Lot.search([
                    ("product_id", "=", product.id),
                    ("repair_state", "=", "repaired"),
                ])
                qty_rectifie = sum(
                    getattr(l, "product_qty", 1.0) or 1.0 for l in lots_rectifie
                )
                lots_to_repair = Lot.search([
                    ("product_id", "=", product.id),
                    ("repair_state", "=", "to_repair"),
                ])
                qty_to_repair = sum(
                    getattr(l, "product_qty", 1.0) or 1.0 for l in lots_to_repair
                )

            has_supplier = bool(product.seller_ids)

            # Pré-sélection automatique de la meilleure source disponible
            source = self._pick_default_source(
                qty_required, qty_neuf, qty_rectifie, qty_to_repair, has_supplier
            )

            line_vals.append((0, 0, {
                "product_id": product.id,
                "qty_required": qty_required,
                "qty_neuf_available": qty_neuf,
                "qty_rectifie_available": qty_rectifie,
                "qty_to_repair_available": qty_to_repair,
                "has_supplier": has_supplier,
                "source": source,
            }))
        self.write({"line_ids": line_vals})

    @api.model
    def _pick_default_source(self, qty_req, qty_neuf, qty_rect, qty_to_rep, has_supp):
        """Priorité : neuf > rectifié > rectifier (lots dispo) > commander > attente.

        Augustin 2026-05-03 : `attente` couvre le cas "pas de stock du tout
        et pas de fournisseur configure" — on laisse le magasin valider
        quand meme la preparation pour les autres pieces, ces lignes
        seront flaggees mais ne bloquent pas le wizard.
        """
        if qty_neuf >= qty_req:
            return "neuf"
        if qty_rect >= qty_req:
            return "rectifie"
        if (qty_neuf + qty_rect + qty_to_rep) >= qty_req:
            return "rectifier"
        if has_supp:
            return "commander"
        return "attente"

    # ------------------------------------------------------------------
    # Compute
    # ------------------------------------------------------------------
    @api.depends("line_ids.source", "line_ids.source_invalid")
    def _compute_proposed_action(self):
        labels = {
            "place_assembly":      _("Placer sur chariot + Assembler"),
            "rectif_assembly":     _("Rectifier les pièces choisies + Assembler"),
            "rfq_rectif_assembly": _("Commander + Rectifier + Assembler"),
            "with_pending":        _("Confirmer (certaines pièces restent à traiter)"),
            "blocked":             _("Compléter la sélection avant de continuer"),
        }
        for wiz in self:
            sources = set(wiz.line_ids.mapped("source"))
            invalid = any(wiz.line_ids.mapped("source_invalid"))
            # `attente` ne bloque pas mais ajoute un suffixe au label.
            has_attente = "attente" in sources
            actionable = sources - {"attente", False}
            if invalid or not actionable:
                wiz.proposed_action = "blocked"
            elif "commander" in sources:
                wiz.proposed_action = "rfq_rectif_assembly"
            elif "rectifier" in sources:
                wiz.proposed_action = "rectif_assembly"
            else:
                wiz.proposed_action = "place_assembly"
            label = labels.get(wiz.proposed_action, "")
            if has_attente and wiz.proposed_action != "blocked":
                label = "%s — %s" % (
                    label,
                    _("%d pièce(s) en attente") % sum(
                        1 for s in wiz.line_ids.mapped("source") if s == "attente"
                    ),
                )
            wiz.proposed_action_label = label

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def action_confirm(self):
        """Confirme la préparation : applique les choix de source ligne par
        ligne, puis enchaine sur l'action métier appropriée.

        - Lignes `commander` → crée des RFQ (group by fournisseur primaire)
        - Lignes `rectifier` → ouvre wizard rectif sur les lots ciblés
        - Lignes `neuf`/`rectifie` → place implicite (gestion via wizard
          reconstruction qui suit)

        L'enchainement strict est :
        1. Si commander : créer RFQs et retourner action liste.
           (Le magasin enchainera Rectif puis Assemblage à réception.)
        2. Sinon si rectifier : ouvrir wizard envoi-rectif pré-rempli.
           (L'assemblage se lancera quand les pièces reviennent rectifiées.)
        3. Sinon (tout neuf/rectifié) : ouvrir le wizard de reconstruction
           pour création immédiate de l'OF d'assemblage.
        """
        self.ensure_one()
        # `attente` est explicite, pas une ligne invalide. On ne bloque que
        # sur `source_invalid` (ex `commander` sans fournisseur) ou source
        # vide.
        invalid_lines = self.line_ids.filtered(lambda l: l.source_invalid)
        unset_lines = self.line_ids.filtered(lambda l: not l.source)
        if invalid_lines or unset_lines:
            raise UserError(_(
                "%d ligne(s) à corriger avant de confirmer (source invalide ou non choisie).",
                len(invalid_lines) + len(unset_lines),
            ))

        # 1. Commander (uniquement les lignes avec un fournisseur configure)
        order_lines = self.line_ids.filtered(
            lambda l: l.source == "commander" and l.has_supplier
        )
        if order_lines:
            return self._create_rfqs(order_lines)

        # 2. Rectifier
        rectif_lines = self.line_ids.filtered(lambda l: l.source == "rectifier")
        if rectif_lines:
            return self._open_rectif_wizard(rectif_lines)

        # 3. Tout dispo (neuf + rectifié) → wizard reconstruction
        return self._open_reconstruction_wizard()

    def _create_rfqs(self, order_lines):
        """Groupe par fournisseur primaire et crée des RFQ (purchase.order)
        pour les pièces sélectionnées en `commander`."""
        Purchase = self.env["purchase.order"]
        by_supplier = defaultdict(list)
        no_supplier = []
        for line in order_lines:
            product = line.product_id
            seller = product.seller_ids[:1]
            if not seller:
                no_supplier.append(product)
                continue
            qty_missing = max(
                line.qty_required
                - line.qty_neuf_available
                - line.qty_rectifie_available
                - line.qty_to_repair_available,
                line.qty_required,
            ) if line.source == "commander" else line.qty_required
            # Pour "commander" pur on commande la qty manquante après tout
            # ce qu'on a déjà en stock + lots dispo.
            qty_to_order = max(
                line.qty_required
                - line.qty_neuf_available
                - line.qty_rectifie_available,
                0.0,
            )
            if qty_to_order <= 0:
                qty_to_order = line.qty_required
            by_supplier[seller.partner_id.id].append((product, qty_to_order))

        if no_supplier:
            raise UserError(_(
                "Pas de fournisseur principal défini pour : %s",
                ", ".join(p.display_name for p in no_supplier),
            ))

        created = Purchase.browse()
        for partner_id, items in by_supplier.items():
            po = Purchase.create({
                "partner_id": partner_id,
                "origin": _("Magasin — Préparation assemblage %s") % self.motor_variant_id.display_name,
                "order_line": [
                    (0, 0, {
                        "product_id": product.id,
                        "product_qty": qty,
                        "name": product.display_name,
                    })
                    for product, qty in items
                ],
            })
            created |= po
        return {
            "type": "ir.actions.act_window",
            "name": _("RFQ créées (%s)") % len(created),
            "res_model": "purchase.order",
            "view_mode": "list,form",
            "domain": [("id", "in", created.ids)],
            "target": "current",
        }

    def _open_rectif_wizard(self, rectif_lines):
        """Ouvre le wizard `engine.send.to.rectification.wizard` prérempli
        avec les lots `to_repair` des produits sélectionnés en `rectifier`."""
        Lot = self.env["stock.lot"]
        lots = Lot.browse()
        for line in rectif_lines:
            product_lots = Lot.search([
                ("product_id", "=", line.product_id.id),
                ("repair_state", "=", "to_repair"),
            ], limit=int(line.qty_required - line.qty_neuf_available - line.qty_rectifie_available))
            lots |= product_lots
        if not lots:
            raise UserError(_(
                "Aucun lot 'à rectifier' trouvé pour les produits sélectionnés.",
            ))
        return {
            "type": "ir.actions.act_window",
            "name": _("Envoyer en rectification"),
            "res_model": "engine.send.to.rectification.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_is_pool_rectif": True,
                "default_lot_ids": [(6, 0, lots.ids)],
                "magasin_motor_variant_id": self.motor_variant_id.id,
            },
        }

    def _open_reconstruction_wizard(self):
        """Tout couvert (neuf/rectifié) : ouvre le wizard de reconstruction
        existant pour créer l'OF d'assemblage."""
        if not self.motor_template_id:
            raise UserError(_("Template moteur introuvable."))
        if hasattr(self.motor_template_id, "open_reconstruction_wizard"):
            return self.motor_template_id.open_reconstruction_wizard()
        return {
            "type": "ir.actions.act_window",
            "res_model": "engine.reconstruction.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_product_template_id": self.motor_template_id.id,
                "default_quantity": self.quantity or 1,
            },
        }


class EngineAssemblyPreparationWizardLine(models.TransientModel):
    _name = "engine.assembly.preparation.wizard.line"
    _description = "Ligne préparation assemblage"
    _order = "id"

    wizard_id = fields.Many2one(
        "engine.assembly.preparation.wizard",
        ondelete="cascade",
        required=True,
    )
    product_id = fields.Many2one(
        "product.product",
        string="Pièce",
        required=True,
        readonly=True,
    )
    product_default_code = fields.Char(
        related="product_id.default_code",
        string="Réf.",
        readonly=True,
    )
    qty_required = fields.Float(string="Requis", readonly=True)
    qty_neuf_available = fields.Float(string="Stock neuf dispo", readonly=True)
    qty_rectifie_available = fields.Float(string="Déjà rectifié dispo", readonly=True)
    qty_to_repair_available = fields.Float(string="Lots à rectifier dispo", readonly=True)
    has_supplier = fields.Boolean(string="Fournisseur dispo", readonly=True)

    source = fields.Selection(
        selection=[
            ("neuf",      "Stock neuf"),
            ("rectifie",  "Déjà rectifié"),
            ("rectifier", "Rectifier"),
            ("commander", "Commander"),
            # Augustin 2026-05-03 : `attente` = piece manquante non resolvable
            # immediatement (pas de stock, pas de fournisseur). Le magasin
            # peut quand meme avancer sur les autres lignes.
            ("attente",   "À traiter plus tard"),
        ],
        string="Source",
        help="D'où vient la pièce pour cette ligne. Grisé : stock insuffisant.",
    )
    source_invalid = fields.Boolean(
        compute="_compute_source_invalid",
        help="Vrai quand la source choisie n'a pas le stock requis.",
    )
    qty_missing_label = fields.Char(
        compute="_compute_source_invalid",
        help="Quantité manquante pour la source choisie.",
    )

    @api.depends(
        "source",
        "qty_required",
        "qty_neuf_available",
        "qty_rectifie_available",
        "qty_to_repair_available",
        "has_supplier",
    )
    def _compute_source_invalid(self):
        for line in self:
            invalid = False
            label = ""
            req = line.qty_required
            if line.source == "neuf":
                if line.qty_neuf_available < req:
                    invalid = True
                    label = _("Manque %.0f en stock neuf") % (req - line.qty_neuf_available)
            elif line.source == "rectifie":
                if line.qty_rectifie_available < req:
                    invalid = True
                    label = _("Manque %.0f rectifié") % (req - line.qty_rectifie_available)
            elif line.source == "rectifier":
                covered = (
                    line.qty_neuf_available
                    + line.qty_rectifie_available
                    + line.qty_to_repair_available
                )
                if covered < req:
                    invalid = True
                    label = _("Manque %.0f même après rectification") % (req - covered)
            elif line.source == "commander":
                if not line.has_supplier:
                    # Pas bloquant pour le wizard : l'utilisateur peut
                    # configurer le fournisseur plus tard ou laisser en
                    # attente. On affiche un avertissement.
                    label = _("Pas de fournisseur — créer avant de commander")
                else:
                    qty_to_order = max(
                        req - line.qty_neuf_available - line.qty_rectifie_available,
                        0.0,
                    )
                    label = _("Commander %.0f auprès du fournisseur") % qty_to_order if qty_to_order > 0 else _("OK")
            elif line.source == "attente":
                # Pas bloquant : ligne deferree. Permet de progresser sur
                # le reste sans qu'une piece manquante non-resolvable bloque
                # le bouton Confirmer.
                label = _("À traiter plus tard (manquant)")
            else:  # source vide
                invalid = True
                label = _("Choix requis")
            line.source_invalid = invalid
            line.qty_missing_label = label
