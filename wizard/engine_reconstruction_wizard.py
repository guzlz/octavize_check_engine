# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class EngineReconstructionWizard(models.TransientModel):
    """Plan 06 Job 3 — wizard reconstruction Magasin (clic carte moteur)."""

    _name = "engine.reconstruction.wizard"
    _description = "Reconstruction moteur depuis le Magasin"

    product_template_id = fields.Many2one(
        "product.template",
        string="Type de moteur reconditionné",
        required=True,
        default=lambda self: self.env.context.get("default_product_template_id"),
        domain="[('is_engine_recondit', '=', True)]",
    )
    constructibility_state = fields.Selection(
        selection=[
            ("buildable", "Assemblable"),
            ("mixed", "Mixte (rectifications nécessaires)"),
            ("missing_parts", "Pièces manquantes"),
        ],
        compute="_compute_constructibility_state",
    )
    bom_breakdown_html = fields.Html(
        string="Détail des composants",
        compute="_compute_bom_breakdown_html",
        sanitize=False,
    )
    quantity = fields.Integer(string="Quantité à produire", default=1)
    max_units = fields.Integer(
        string="Maximum constructible",
        related="product_template_id.constructible_units",
        readonly=True,
    )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _get_bom(self):
        self.ensure_one()
        tmpl = self.product_template_id
        if not tmpl:
            return self.env["engine.bom"]
        # v19.0.37.0.7 (GOAL 3) : un product.template moteur peut porter
        # plusieurs variantes (ex M97.01 EVO 1 / EVO 2) dont une seule a une
        # BOM. product_variant_id renvoie la 1ère variante, qui n'est pas
        # forcément celle qui porte la BOM → on essaie toutes les variantes
        # jusqu'à trouver une BOM. Fallback : BOM définie au niveau template.
        Bom = self.env["engine.bom"]
        company_id = self.env.company.id
        for variant in (tmpl.product_variant_ids or tmpl.product_variant_id):
            bom_map = Bom._bom_find(variant, company_id=company_id)
            bom = bom_map.get(variant)
            if bom:
                return bom
        # Dernier recours : BOM template-level (product_id vide).
        bom = Bom.search([
            ("product_tmpl_id", "=", tmpl.id),
            ("product_id", "=", False),
            "|", ("company_id", "=", company_id), ("company_id", "=", False),
        ], limit=1)
        return bom or Bom

    def _get_repaired_pool(self):
        """Sprint 14.85 : remplace _get_ready_location() (champ unique
        engine_location_warehouse_ready_id droppe) par le pool dynamique."""
        return self.env.company.engine_location_repaired_ids

    def _bom_components_status(self):
        """Returns list of dicts {product, qty_required, qty_available, qty_missing,
        pending_ops_count, status}.
        """
        self.ensure_one()
        bom = self._get_bom()
        result = []
        if not bom:
            return result
        company = self.env.company
        repaired_pool = self._get_repaired_pool()
        qty_factor = self.quantity or 1
        for line in bom.bom_line_ids:
            product = line.product_id
            if not product:
                continue
            required = line.product_qty * qty_factor
            available = 0.0
            if repaired_pool:
                available = company._engine_qty_repaired_for_product(product)
            missing = max(required - available, 0.0)
            # Pending rectif operations on lots of this product.
            # v19.0.35.0.30 — pending_operation_count dropé v3.24-n,
            # remplacé par repair_state='to_repair'.
            pending_lot_ops = 0
            if repaired_pool:
                pending_lot_ops = self.env["stock.lot"].search_count([
                    ("product_id", "=", product.id),
                    ("repair_state", "=", "to_repair"),
                ])
            if missing <= 0 and pending_lot_ops == 0:
                status = "ok"
            elif missing <= 0 and pending_lot_ops > 0:
                status = "rectif"
            else:
                status = "missing"
            result.append({
                "product": product,
                "qty_required": required,
                "qty_available": available,
                "qty_missing": missing,
                "pending_lot_ops": pending_lot_ops,
                "status": status,
            })
        return result

    # ------------------------------------------------------------------
    # Compute
    # ------------------------------------------------------------------
    @api.depends("product_template_id", "quantity")
    def _compute_constructibility_state(self):
        for wiz in self:
            wiz.constructibility_state = "missing_parts"
            if not wiz.product_template_id:
                continue
            comps = wiz._bom_components_status()
            if not comps:
                wiz.constructibility_state = "missing_parts"
                continue
            if any(c["status"] == "missing" for c in comps):
                wiz.constructibility_state = "missing_parts"
            elif any(c["status"] == "rectif" for c in comps):
                wiz.constructibility_state = "mixed"
            else:
                wiz.constructibility_state = "buildable"

    @api.depends("product_template_id", "quantity")
    def _compute_bom_breakdown_html(self):
        for wiz in self:
            comps = wiz._bom_components_status() if wiz.product_template_id else []
            if not comps:
                wiz.bom_breakdown_html = (
                    "<p><i>%s</i></p>" % _("Aucune BOM disponible pour cette série.")
                )
                continue
            rows = []
            for c in comps:
                badge_class = {
                    "ok": "text-bg-success",
                    "rectif": "text-bg-warning",
                    "missing": "text-bg-danger",
                }.get(c["status"], "text-bg-secondary")
                badge_label = {
                    "ok": _("Disponible"),
                    "rectif": _("À rectifier"),
                    "missing": _("Manquant"),
                }.get(c["status"], "")
                rows.append(
                    "<tr>"
                    "<td>%s</td>"
                    "<td class='text-end'>%.2f</td>"
                    "<td class='text-end'>%.2f</td>"
                    "<td class='text-end'>%.2f</td>"
                    "<td class='text-end'>%d</td>"
                    "<td><span class='badge %s'>%s</span></td>"
                    "</tr>" % (
                        c["product"].display_name,
                        c["qty_required"],
                        c["qty_available"],
                        c["qty_missing"],
                        c["pending_lot_ops"],
                        badge_class,
                        badge_label,
                    )
                )
            wiz.bom_breakdown_html = (
                "<table class='table table-sm'>"
                "<thead><tr>"
                "<th>%s</th><th class='text-end'>%s</th>"
                "<th class='text-end'>%s</th><th class='text-end'>%s</th>"
                "<th class='text-end'>%s</th><th>%s</th>"
                "</tr></thead><tbody>%s</tbody></table>" % (
                    _("Composant"),
                    _("Requis"),
                    _("Dispo"),
                    _("Manquant"),
                    _("Lots à rectifier"),
                    _("Statut"),
                    "".join(rows),
                )
            )

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def _create_assembly_mo(self, qty, with_rectif_workorders=False):
        """v19.0.38.39.0 (drop mrp) — crée l'OF de fabrication magasin sur le
        modèle propriétaire.

        Recâblage : on crée un engine.refurbish.order `magasin_batch`
        (refurbished_product_id + bom_id) puis on `action_confirm()` — qui instancie
        les opérations DEPUIS le routing engine.bom (filtré flux), exactement
        comme la réception le fait pour les autres flux. Les rectifications
        éventuelles sont portées par les opérations rectif du routing (les vides
        s'auto-annulent au dispatch des verdicts) : plus de construction manuelle
        de WO via des xmlids de workcenters mrp disparus, plus d'alias
        refurbished_product_id/is_reconstruction/operation_ids posés au create.

        `with_rectif_workorders` est conservé pour la compat d'appel mais n'agit
        plus sur la structure : le routing BOM décide des opérations.
        """
        self.ensure_one()
        bom = self._get_bom()
        if not bom:
            raise UserError(_("Aucune BOM trouvée pour ce type de moteur."))
        mo_company = bom.company_id or self.env.company
        target = bom.product_id or self.product_template_id.product_variant_id
        mo = self.env["engine.refurbish.order"].with_company(mo_company).create({
            "refurbished_product_id": target.id,
            "product_qty": qty,
            "bom_id": bom.id,
            "workflow_type": "magasin_batch",  # → is_reconstruction computed=True
            "company_id": mo_company.id,
        })
        mo.action_confirm()
        return mo

    def action_create_assembly_mo(self):
        self.ensure_one()
        if self.constructibility_state != "buildable":
            raise UserError(_("Cette action n'est disponible que pour un moteur entièrement assemblable."))
        mo = self._create_assembly_mo(self.quantity or 1, with_rectif_workorders=False)
        return {
            "type": "ir.actions.act_window",
            "res_model": "engine.refurbish.order",
            "res_id": mo.id,
            "view_mode": "form",
            "target": "current",
        }

    def action_create_mixed_mo(self):
        self.ensure_one()
        if self.constructibility_state != "mixed":
            raise UserError(_("Cette action n'est disponible qu'en cas de rectifications nécessaires."))
        mo = self._create_assembly_mo(self.quantity or 1, with_rectif_workorders=True)
        return {
            "type": "ir.actions.act_window",
            "res_model": "engine.refurbish.order",
            "res_id": mo.id,
            "view_mode": "form",
            "target": "current",
        }

    def action_create_rfq(self):
        """Spec §E2 — création auto demande d'achat + notification du vendeur.

        v19.0.37.0.7 (GOAL 3 Option A, Augustin 2026-06-01) :
          - Cible TOUTES les pièces avec qty_missing > 0 qui ont un fournisseur
            principal (bucket `a_commander` ET `missing` confondus), plus
            seulement le status 'missing'. Avant, on ratait les pièces dont le
            fournisseur est connu mais le stock vide.
          - Gate assoupli : l'action marche dès qu'il existe >= 1 pièce
            qty_missing>0 avec seller (plus de blocage sur constructibility_state
            == 'missing_parts', qui ratait l'état 'mixed').
          - Idempotence raisonnable : ne recrée pas une RFQ draft pour le même
            fournisseur + même moteur le même jour (origin identique).
          - Notification : message_post + activité To-Do sur chaque PO assignée
            à l'acheteur (user_id du PO = env.user par défaut), résumé «
            Confirmer la demande d'achat pièces moteur X ».
        """
        self.ensure_one()
        comps = self._bom_components_status()
        # Toutes les pièces réellement manquantes (peu importe le bucket
        # missing/a_commander) : on regroupe par fournisseur principal.
        to_order = [c for c in comps if c.get("qty_missing", 0) > 0]
        if not to_order:
            raise UserError(_("Aucune pièce manquante détectée."))

        grouped = {}
        no_supplier = []
        for c in to_order:
            product = c["product"]
            seller = product.seller_ids[:1]
            if seller and seller.partner_id:
                grouped.setdefault(seller.partner_id.id, []).append((product, c["qty_missing"]))
            else:
                no_supplier.append(product)

        if not grouped:
            # Aucune pièce commandable (toutes sans fournisseur) : on bloque
            # avec un message actionnable.
            raise UserError(_(
                "Aucun fournisseur principal défini sur les pièces manquantes : %s",
                ", ".join(p.display_name for p in no_supplier),
            ))

        # v19.0.31.0.50 : pose company_id explicite + with_company() pour que
        # warehouse/incoterm/journal soient résolus dans la bonne company.
        po_company = self.env.company
        Purchase = self.env["purchase.order"].with_company(po_company)
        motor_name = self.product_template_id.display_name or _("moteur")
        origin = _("Magasin — pièces moteur %s") % motor_name
        today = fields.Date.today()
        first_po = None
        created = Purchase.browse()
        skipped_suppliers = []
        for partner_id, lines in grouped.items():
            # Idempotence : si une RFQ draft existe déjà aujourd'hui pour ce
            # fournisseur + ce moteur (même origin), on ne la recrée pas.
            existing = Purchase.search([
                ("partner_id", "=", partner_id),
                ("state", "in", ("draft", "sent")),
                ("origin", "=", origin),
                ("create_date", ">=", "%s 00:00:00" % today),
            ], limit=1)
            if existing:
                if first_po is None:
                    first_po = existing
                skipped_suppliers.append(existing.partner_id.display_name)
                continue
            po = Purchase.create({
                "partner_id": partner_id,
                "company_id": po_company.id,
                "origin": origin,
                # state natif Odoo = draft par défaut. Sprint 14 P0 Phase B
                # (Augustin 2026-04-30) : engine_rfq_state custom supprimé.
                "order_line": [
                    (0, 0, {
                        "product_id": product.id,
                        "product_qty": qty,
                        "name": product.display_name,
                    })
                    for product, qty in lines
                ],
            })
            created |= po
            if first_po is None:
                first_po = po
            # Notification §E2 : trace + activité To-Do assignée à l'acheteur.
            po.message_post(body=_(
                "Demande d'achat générée automatiquement depuis le Magasin "
                "pour les pièces manquantes du moteur %s.",
                motor_name,
            ))
            buyer = po.user_id or self.env.user
            try:
                po.activity_schedule(
                    "mail.mail_activity_data_todo",
                    summary=_("Confirmer la demande d'achat pièces moteur %s") % motor_name,
                    note=_("Vérifier et confirmer cette demande de prix auprès du fournisseur."),
                    user_id=buyer.id,
                )
            except Exception:
                # L'activité est un bonus de notification : si le type
                # d'activité n'est pas résoluble, on ne bloque pas la création.
                pass

        # Avertissement non bloquant sur les pièces sans fournisseur.
        if no_supplier and first_po is not None:
            first_po.message_post(body=_(
                "⚠ Pièces sans fournisseur principal (à approvisionner "
                "manuellement) : %s",
                ", ".join(p.display_name for p in no_supplier),
            ))

        return {
            "type": "ir.actions.act_window",
            "res_model": "purchase.order",
            "res_id": first_po.id,
            "view_mode": "form",
            "target": "current",
        }
