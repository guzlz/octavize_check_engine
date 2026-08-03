# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).

from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class EnginePlanReceptionWizard(models.TransientModel):
    """Wizard léger pour planifier la réception d'un moteur.

    Crée le picking de réception en attente (état confirmed) sans lancer
    immédiatement le wizard de saisie du numéro de série. Le magasinier
    traitera la réception depuis son dashboard.
    """

    _name = "engine.plan.reception.wizard"
    _description = "Planifier la réception moteur"

    dossier_id = fields.Many2one("engine.dossier", readonly=True, required=True)
    date_planned = fields.Date(
        string="Date de réception prévue",
        required=True,
        default=lambda self: fields.Date.today() + timedelta(days=1),
    )
    note = fields.Char(string="Note (optionnel)")

    # Champs info (readonly, pour contexte dans le wizard)
    partner_id = fields.Many2one(related="dossier_id.partner_id", readonly=True)
    # v19.0.29.0.61 (2026-05-20) : drop du champ `motor_model_id`. En
    # pratique le commercial ne connaît pas le variant exact à la planif.
    # Il sera saisi au scan du moteur dans le wizard de réception physique
    # (engine.unified.reception.wizard) et écrasera le dossier à ce
    # moment-là. Cf v19.0.29.0.40 pour l'historique.
    motor_serie_id = fields.Many2one(
        related="dossier_id.motor_serie_id", readonly=True,
    )
    type_OF = fields.Selection(related="dossier_id.type_OF", readonly=True)
    # D-OWNER passation 2026-05-06 soir : affiche le propriétaire saisi par
    # le commercial sur le dossier. Posé sur le picking à la confirmation.
    owner_id = fields.Many2one(
        "res.partner",
        related="dossier_id.owner_id",
        readonly=True,
        string="Propriétaire moteur",
    )
    # v19.0.33.0.87 (Augustin 2026-05-25) — pour USINAGE, le commercial voit
    # les pièces déjà saisies sur le dossier (onglet « Pièces à usiner ») au
    # moment de planifier la réception. Affichage readonly via la vue.
    piece_ids = fields.One2many(
        related="dossier_id.piece_ids",
        string="Pièces attendues",
        readonly=True,
    )

    def action_confirm(self):
        """Crée le picking de réception en attente et planifie la date.

        v19.0.33.0.82 (2026-05-25, Augustin) — dispatch par type_OF :
        - MATCHING / ES / GARANTIE → picking REC-MOT (1 move moteur entier)
        - USINAGE → picking REC-PIE-USI (N moves, 1 par engine.dossier.piece)

        Dans les deux cas, post-création picking : la MO + WO sont créés
        en draft via _ensure_diagnostic_production, et _notify_to_plan
        crée l'activité « À planifier » pour le dir prod.
        """
        self.ensure_one()
        dossier = self.dossier_id

        if not dossier.type_OF:
            raise UserError(_("Le type d'OF du dossier n'est pas défini."))

        # v19.0.29.0.61 : drop de la propagation motor_model_id wizard →
        # dossier. Le variant est désormais posé exclusivement au wizard
        # de réception physique (engine.unified.reception.wizard).
        company = dossier.company_id or self.env.company
        if not company.engine_workshop_enabled:
            raise UserError(_(
                "Le dossier est affecté à la société '%(c)s' dont l'atelier "
                "moteur n'est pas activé. Réaffecter le dossier à une société "
                "atelier (ex : Flat Experts SAS) ou activer 'CHECK ENGINE "
                "activé' dans Configuration > Sociétés.",
                c=company.name,
            ))

        sale_order = dossier.sale_order_ids.filtered(
            lambda o: o.state in ("sale", "done")
        )[:1]
        if not sale_order:
            sale_order = dossier.sale_order_ids[:1]

        origin = dossier.ref
        if self.note:
            origin = f"{origin} — {self.note}"

        owner = dossier.owner_id or dossier.partner_id

        if dossier.type_OF == "USINAGE":
            # v19.0.33.0.82 — branche USINAGE : crée picking REC-PIE-USI
            # avec 1 move par engine.dossier.piece. Code aligné avec
            # action_launch_usinage_reception (préservé pour rétro mais
            # désormais doublonné — bouton dédié caché v33.0.82).
            if not dossier.piece_ids:
                raise UserError(_(
                    "Aucune pièce attendue sur le dossier USINAGE. Saisis "
                    "d'abord les pièces dans l'onglet « Pièces à usiner ».",
                ))
            if not dossier.motor_model_id:
                raise UserError(_(
                    "Le modèle de moteur doit être renseigné sur le dossier "
                    "USINAGE (cible des pièces) avant la planification.",
                ))
            picking_type = self.env.ref(
                "octavize_check_engine.picking_type_reception_pieces_usinage",
                raise_if_not_found=False,
            )
            if not picking_type:
                raise UserError(_(
                    "Le type d'opération « Réception pièces Usinage » "
                    "n'est pas configuré.",
                ))
            customers_loc = self.env["stock.location"].search(
                [("usage", "=", "customer")], limit=1,
            )
            if not customers_loc:
                raise UserError(_("Aucune location 'customer' trouvée."))
            dest_location = picking_type.default_location_dest_id
            if not dest_location:
                raise UserError(_(
                    "Le type d'opération « Réception pièces Usinage » n'a "
                    "pas de location destination configurée.",
                ))
            picking_vals = {
                "picking_type_id": picking_type.id,
                "location_id": customers_loc.id,
                "location_dest_id": dest_location.id,
                "partner_id": dossier.partner_id.id if dossier.partner_id else False,
                "owner_id": dossier.partner_id.id if dossier.partner_id else False,
                "origin": origin,
                "dossier_id": dossier.id,
                "type_OF": "USINAGE",
                "company_id": company.id,
                "scheduled_date": self.date_planned,
            }
            if sale_order:
                picking_vals["sale_id"] = sale_order.id
            picking = self.env["stock.picking"].with_company(company).create(picking_vals)
            Move = self.env["stock.move"]
            for piece in dossier.piece_ids:
                if not piece.product_id:
                    continue
                Move.with_company(company).create({
                    "product_id": piece.product_id.id,
                    "product_uom_qty": piece.qty or 1.0,
                    "product_uom": piece.product_id.uom_id.id,
                    "location_id": customers_loc.id,
                    "location_dest_id": dest_location.id,
                    "picking_id": picking.id,
                    "company_id": company.id,
                    # v19.0.38.269.0 — idem moteur : sans date sur le move, la
                    # date planifiée du wizard est écrasée par « maintenant ».
                    "date": self.date_planned,
                })
        else:
            picking_type = company._get_engine_reception_picking_type()
            if not picking_type:
                raise UserError(_(
                    "Le type de picking 'Réception moteurs' n'existe pas pour "
                    "la société '%(c)s'. Vérifier la configuration stock "
                    "moteur.",
                    c=company.name,
                ))
            location_dest = company._get_engine_repair_location()
            if not location_dest:
                raise UserError(_("L'emplacement 'Moteurs en réparation' n'existe pas."))
            picking_vals = {
                "is_motor_reception": True,
                "picking_type_id": picking_type.id,
                "location_id": picking_type.default_location_src_id.id,
                "location_dest_id": location_dest.id,
                "motor_model_id": dossier.motor_model_id.id if dossier.motor_model_id else False,
                "motor_serie_id": dossier.motor_serie_id.id if dossier.motor_serie_id else False,
                "dossier_id": dossier.id,
                "type_OF": dossier.type_OF,
                "partner_id": dossier.partner_id.id if dossier.partner_id else False,
                "owner_id": owner.id if owner else False,
                "origin": origin,
                "scheduled_date": self.date_planned,
            }
            if sale_order:
                picking_vals["sale_id"] = sale_order.id

            picking = self.env["stock.picking"].create(picking_vals)

            # Crée un stock.move placeholder pour le moteur attendu. Sans move,
            # le picking reste en draft à perpétuité (Odoo n'a rien à confirmer).
            # Le lot/serial est posé à la réception physique par le wizard
            # engine.unified.reception.wizard.
            product = dossier.motor_model_id or (
                dossier.motor_serie_id.product_variant_ids[:1]
                if dossier.motor_serie_id else False
            )
            if product:
                self.env["stock.move"].create({
                    "picking_id": picking.id,
                    "product_id": product.id,
                    "product_uom_qty": 1.0,
                    "product_uom": product.uom_id.id,
                    "location_id": picking_type.default_location_src_id.id,
                    "location_dest_id": location_dest.id,
                    "company_id": picking.company_id.id,
                    # v19.0.38.269.0 — sans date, le move prend « maintenant »
                    # et le scheduled_date du picking (= min des moves) ÉCRASE
                    # la date planifiée saisie au wizard (vécu E2E nuit).
                    "date": self.date_planned,
                })

        picking.action_confirm()
        # action_confirm crée les move_lines via _action_assign — re-propage
        # explicitement l'owner pour les sécuriser (au cas où le hook
        # _prepare_move_line_vals serait court-circuité par un override natif).
        if owner:
            picking._propagate_owner_to_moves()

        if dossier.state in ("accueil", "devis", "devis_confirme", "acompte", "acompte_paye"):
            dossier.state = "prise_en_charge"

        # v3.11.32 (2026-05-09) : la planification réception déclenche "à
        # planifier" pour le directeur de production.
        # v19.0.38.173.0 (Augustin 2026-06-09) — restreint à USINAGE/ES : ces
        # flux n'ont PAS de gate « accord client » (pièces seules / vente sur
        # stock), la planification se fait dès l'arrivée. Pour MATCHING/GARANTIE
        # (flux diagnostic), l'activité « À planifier » est créée au GO client
        # (engine.dossier.action_validate_pre_of) — c'est là que le scope réel
        # des opérations est figé, donc planifiable.
        if dossier.type_OF in ("USINAGE", "ES"):
            dossier._notify_to_plan()

        # Crée la MO unique du dossier (Valorisation + Sablage + Fabrication
        # + WO Rectif via routing). À ce stade, motor_model_id peut être
        # provisoire (1er variant du template par défaut). À la VALIDATION
        # du picking REC-MOT (scan lot moteur), engine_stock_picking détecte
        # un éventuel mismatch product_id et cancel+recreate la MO avec le
        # bon variant. Cf v19.0.29.0.37.
        dossier.sudo()._ensure_diagnostic_production()
        # v19.0.38.6.0 (R1 drop mrp) — crée AUSSI l'OF de reconditionnement
        # CUSTOM (système propriétaire qui remplace la MO mrp ci-dessus ;
        # la MO legacy sera retirée une fois tous les consommateurs re-pointés).
        dossier.sudo()._ensure_refurbish_order()

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Réception planifiée"),
                "message": _(
                    "Le picking de réception %s a été créé pour le %s. "
                    "Il apparaît dans le dashboard Réception."
                ) % (picking.name, self.date_planned.strftime("%d/%m/%Y")),
                "type": "success",
                "next": {"type": "ir.actions.act_window_close"},
            },
        }
