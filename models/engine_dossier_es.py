# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).
"""Plan 02 ES — Job 2 : livraison immediate + notification magasin.

Surcouche `engine.dossier` qui ajoute :
- `action_trigger_es_immediate_delivery` : bouton commercial (etape 3bis du
  plan 02) qui force la livraison du moteur recondit avant reception du
  moteur ancien client. Modal de confirmation.
- `_create_es_delivery_picking` : creation idempotente du picking outgoing
  depuis Reconditioned Motor Stock vers le client + assignation d'un moteur
  recondit dispo en stock (etape 3 du plan).
- `_es_notify_magasin_no_stock` : si pas de moteur dispo, le picking est
  cree quand meme (backorder) et une mail.activity de type warning est
  posee sur le dossier a destination du groupe magasin (etape 3ter).

v19.0.38.159.0 (Inc 3a drop chariots) — `action_dissolve_es_chariot`
(dissolution du chariot ES en fin de flux atelier) SUPPRIME : il n'y a plus
de chariot ES (les pieces sont isolees par owner ; le passage owner
client -> CHKEN se fait au sablage / a l'accord client, hors chariot).

Aucune modification du fichier `engine_dossier.py` historique : tout est
ajoute par heritage Python sur le meme modele.
"""

import logging
from datetime import timedelta

from odoo import _, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class EngineDossierES(models.Model):
    _inherit = "engine.dossier"

    # ─── Actions metier ES ──────────────────────────────────────────
    def action_trigger_es_immediate_delivery(self):
        """Bouton commercial : livraison immediate du moteur recondit.

        Si le moteur ancien n'a pas encore ete receptionne, ouvre un wizard
        de confirmation (override commercial, plan 02 §2 etape 3bis). Sinon
        cree directement le picking outgoing.
        """
        self.ensure_one()
        if self.type_OF != "ES":
            raise UserError(
                _("La livraison immediate ES n'est disponible que pour les "
                  "dossiers de type Echange Standard.")
            )
        if self.state in ("livre", "archive", "refuse"):
            raise UserError(
                _("Le dossier est cloture, livraison impossible.")
            )
        if not self.has_confirmed_downpayment:
            raise UserError(
                _("Aucune facture d'acompte confirmee. "
                  "Confirmer l'acompte avant de declencher la livraison ES.")
            )

        existing = self._es_existing_outgoing_picking()
        if existing:
            return self._action_open_picking(existing)

        if not self._es_old_motor_received():
            return {
                "type": "ir.actions.act_window",
                "name": _("Livrer le moteur immediatement"),
                "res_model": "engine.es.early.delivery.confirm.wizard",
                "view_mode": "form",
                "target": "new",
                "context": {"default_dossier_id": self.id},
            }
        picking = self._create_es_delivery_picking()
        if picking:
            return self._action_open_picking(picking)
        return False

    # v19.0.38.159.0 (Inc 3a drop chariots) — action_dissolve_es_chariot SUPPRIMÉE :
    # plus de chariot ES (stock.package) à dissoudre. Les pièces ES sont isolées par
    # OWNER ; leur rangement individuel en magasin se fait par transfert natif, et le
    # passage de propriété (client → CHKEN) est porté hors chariot (au sablage /
    # accord client). La clôture du dossier ES en 'archive' n'était couplée qu'à
    # l'archivage du package chariot (disparu) → bouton retiré de la vue ES.

    # ─── Helpers ────────────────────────────────────────────────────
    def _es_existing_outgoing_picking(self):
        """Retourne le picking outgoing ES existant pour ce dossier (idempotence).

        Cherche d'abord par `dossier_id` direct, puis via les SO du dossier
        pour rester compatible avec l'override historique
        `account_move._create_es_early_delivery` qui peut avoir cree un
        picking sans dossier_id (chemin legacy).
        """
        self.ensure_one()
        Picking = self.env["stock.picking"]
        picking = Picking.search([
            ("dossier_id", "=", self.id),
            ("picking_type_id.code", "=", "outgoing"),
            ("state", "!=", "cancel"),
        ], limit=1)
        if picking:
            return picking
        if self.sale_order_ids:
            picking = Picking.search([
                ("sale_id", "in", self.sale_order_ids.ids),
                ("picking_type_id.code", "=", "outgoing"),
                ("state", "!=", "cancel"),
            ], limit=1)
        return picking or False

    def _es_old_motor_received(self):
        """Vrai si au moins un picking de reception du moteur ancien est
        a l'etat done pour ce dossier.
        """
        self.ensure_one()
        return any(
            p.state == "done"
            for p in self.picking_ids
            if p.picking_type_id and p.picking_type_id.code == "incoming"
        )

    def _action_open_picking(self, picking):
        return {
            "type": "ir.actions.act_window",
            "name": _("Livraison moteur ES"),
            "res_model": "stock.picking",
            "res_id": picking.id,
            "view_mode": "form",
            "target": "current",
        }

    def _es_get_motor_product(self):
        """Resout le produit moteur a livrer.

        Priorise `motor_model_id` du dossier (toujours rempli pour un ES,
        cf. `_prepare_quotation_context`). Pas de fallback : on prefere
        echouer explicitement si la donnee manque.
        """
        self.ensure_one()
        return self.motor_model_id or False

    def _es_pick_reconditioned_quant(self, product, location):
        """Cherche un quant disponible pour `product` a `location` (lot tracke).

        Retourne le `stock.quant` ou False si aucun stock dispo.
        """
        self.ensure_one()
        return self.env["stock.quant"].search([
            ("product_id", "=", product.id),
            ("location_id", "=", location.id),
            ("quantity", ">", 0),
            ("lot_id", "!=", False),
        ], limit=1)

    def _create_es_delivery_picking(self):
        """Cree le picking outgoing du moteur recondit (idempotent).

        Logique :
        1. Si un picking outgoing existe deja pour le dossier -> no-op.
        2. Resolution du produit moteur, de l'emplacement source
           (`Reconditioned Motor Stock`) et du picking type outgoing.
        3. Creation du picking + move. Si un quant est dispo on tente
           d'attribuer le lot tout de suite, sinon le picking part en
           backorder (state confirmed) et une activite est creee pour le
           magasin.
        Retourne le picking cree (ou existant) ou False si configuration
        incomplete.
        """
        self.ensure_one()
        existing = self._es_existing_outgoing_picking()
        if existing:
            return existing

        company = self.company_id or self.env.company
        reconditioned_location = company._get_engine_reconditioned_location()
        if not reconditioned_location:
            raise UserError(
                _("Emplacement 'Reconditioned Motor Stock' non configure "
                  "pour la societe %s.") % company.display_name
            )

        product = self._es_get_motor_product()
        if not product:
            raise UserError(
                _("Aucun produit moteur n'est defini sur le dossier ou ses "
                  "commandes confirmees.")
            )

        picking_type = company._get_engine_refurbished_delivery_picking_type()
        if not picking_type:
            picking_type = self.env["stock.picking.type"].search([
                ("code", "=", "outgoing"),
                ("warehouse_id.company_id", "=", company.id),
            ], limit=1)
        if not picking_type:
            raise UserError(
                _("Aucun type de picking outgoing trouve pour la societe %s.")
                % company.display_name
            )

        sale_order = self.sale_order_ids.filtered(
            lambda o: o.state in ("sale", "done")
        )[:1]
        if not sale_order:
            sale_order = self.sale_order_ids[:1]

        partner = (
            self.partner_shipping_id
            or self.partner_id
            or (sale_order and sale_order.partner_shipping_id)
            or False
        )

        dest_location = picking_type.default_location_dest_id
        if not dest_location:
            customers = self.env.ref(
                "stock.stock_location_customers", raise_if_not_found=False
            )
            dest_location = customers
        if not dest_location:
            raise UserError(
                _("Emplacement de destination introuvable pour la livraison.")
            )

        quant = self._es_pick_reconditioned_quant(product, reconditioned_location)
        origin = _("ES early delivery - %s") % self.ref

        # v19.0.31.0.50 : pose company_id explicite + with_company() pour
        # garantir la cohérence multi-company (sinon picking hérite de
        # self.env.company qui peut différer du dossier).
        picking_vals = {
            "picking_type_id": picking_type.id,
            "location_id": reconditioned_location.id,
            "location_dest_id": dest_location.id,
            "partner_id": partner.id if partner else False,
            "origin": origin,
            "dossier_id": self.id,
            "type_OF": "ES",
            "move_type": "direct",
            "company_id": company.id,
        }
        if sale_order:
            picking_vals["sale_id"] = sale_order.id

        picking = self.env["stock.picking"].with_company(company).with_context(
            default_move_type="direct",
        ).create(picking_vals)

        move_vals = {
            "product_id": product.id,
            "product_uom": product.uom_id.id,
            "product_uom_qty": 1.0,
            "location_id": reconditioned_location.id,
            "location_dest_id": dest_location.id,
            "picking_id": picking.id,
            "origin": origin,
            "company_id": company.id,
        }
        move = self.env["stock.move"].with_company(company).create(move_vals)

        if quant:
            motor = quant.lot_id
            if motor:
                picking.lot_id = motor.id
            self.env["stock.move.line"].with_company(company).create({
                "move_id": move.id,
                "picking_id": picking.id,
                "product_id": product.id,
                "product_uom_id": product.uom_id.id,
                "quantity": 1.0,
                "lot_id": quant.lot_id.id,
                "location_id": reconditioned_location.id,
                "location_dest_id": dest_location.id,
                "company_id": company.id,
            })
            try:
                picking.action_confirm()
                picking.action_assign()
            except Exception as exc:  # noqa: BLE001 - defensive, never block the dossier flow
                _logger.warning(
                    "ES picking %s: confirm/assign raised %s.",
                    picking.name, exc,
                )
            self.message_post(
                body=_(
                    "Livraison ES creee : %(name)s (moteur %(prod)s, "
                    "lot %(lot)s)."
                ) % {
                    "name": picking.name,
                    "prod": product.display_name,
                    "lot": quant.lot_id.display_name,
                },
                message_type="comment",
                subtype_xmlid="mail.mt_note",
            )
        else:
            try:
                picking.action_confirm()
            except Exception as exc:  # noqa: BLE001
                _logger.warning(
                    "ES picking %s (backorder): confirm raised %s.",
                    picking.name, exc,
                )
            self._es_notify_magasin_no_stock(picking, product)
            self.message_post(
                body=_(
                    "Livraison ES creee en backorder : %(name)s. "
                    "Aucun moteur recondit dispo en stock pour %(prod)s. "
                    "Une activite a ete posee pour le magasin."
                ) % {
                    "name": picking.name,
                    "prod": product.display_name,
                },
                message_type="comment",
                subtype_xmlid="mail.mt_note",
            )

        return picking

    def _es_notify_magasin_no_stock(self, picking, product):
        """Cree une mail.activity de type warning sur le dossier pour le
        groupe magasin (plan 02 §3.6). Deadline : J+2.
        """
        self.ensure_one()
        group = self.env.ref(
            "octavize_check_engine.group_engine_magasin_manager",
            raise_if_not_found=False,
        )
        if not group:
            _logger.warning(
                "ES no-stock notification: group_engine_magasin_manager "
                "not found, skipping activity."
            )
            return False

        activity_type = self.env.ref(
            "mail.mail_activity_data_warning", raise_if_not_found=False,
        ) or self.env.ref(
            "mail.mail_activity_data_todo", raise_if_not_found=False,
        )
        if not activity_type:
            _logger.warning(
                "ES no-stock notification: no warning/todo activity type, "
                "skipping."
            )
            return False

        deadline = fields.Date.context_today(self) + timedelta(days=2)
        summary = _(
            "ES urgent : assemblage moteur reconditionne requis"
        )
        note = _(
            "Stock vide pour <b>%(prod)s</b> - dossier <b>%(ref)s</b> "
            "(client %(partner)s).<br/>"
            "Picking de livraison cree en backorder : <b>%(picking)s</b>.<br/>"
            "Merci de declencher l'assemblage d'un moteur reconditionne en "
            "urgence."
        ) % {
            "prod": product.display_name,
            "ref": self.ref,
            "partner": self.partner_id.display_name if self.partner_id else "",
            "picking": picking.name,
        }

        # v19.0.38.267.0 — Odoo 19 : res.users.groups_id → group_ids (le
        # search avec l'ancien nom = ValueError au chemin « stock vide »).
        users = self.env["res.users"].search([
            ("group_ids", "in", group.ids),
            ("active", "=", True),
        ])
        target_user = users[:1] or self.env.user

        activity = self.env["mail.activity"].create({
            "res_model_id": self.env["ir.model"]._get_id("engine.dossier"),
            "res_id": self.id,
            "activity_type_id": activity_type.id,
            "summary": summary,
            "note": note,
            "date_deadline": deadline,
            "user_id": target_user.id,
        })
        return activity
