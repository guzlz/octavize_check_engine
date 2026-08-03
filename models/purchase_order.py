# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).

import logging

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)

_MAT12_SUMMARY = "Confirmer la demande d'achat pièces (dossier moteur)"


class PurchaseOrder(models.Model):
    """Sprint 14 P0 Phase B (Augustin 2026-04-30) — workflow RFQ moteur natif.

    Ancien workflow `engine_rfq_state` custom supprimé : doublon avec
    `purchase.order.state` natif Odoo (draft → sent → purchase → done).
    Le magasin valide nativement, dashboard adapté pour filtrer sur `state`.

    Seul ajout custom : `dossier_id` M2O pour traçabilité PO ↔ dossier
    quand le RFQ est déclenché par un Fail démontage (procurement.group.run).

    v19.0.36.16.0 (Sprint 1 MAT-12) : à la création d'un RFQ lié à un dossier
    moteur (déclenché au Go client via la chaîne procurement), planifie une
    mail.activity pour le magasinier afin qu'il confirme la demande d'achat.
    Décision Augustin 2026-05-29 : notifier le magasinier, pas le commercial
    achat ; déclencher au Go client (parallélisation 300→800 moteurs/an).
    """

    _inherit = "purchase.order"

    dossier_id = fields.Many2one(
        "engine.dossier",
        string="Dossier atelier",
        index=True,
        copy=False,
        help=(
            "Dossier moteur à l'origine de la demande d'achat. Assure la "
            "traçabilité achat ↔ dossier dans le tableau de bord magasin."
        ),
    )

    @api.model
    def _get_picking_type(self, company_id):
        """v19.0.38.43.0 — Type de réception par défaut des achats fournisseurs.

        Le natif (_get_picking_type, purchase_stock) prend le PREMIER type
        entrant par séquence. Or CHKEN possède plusieurs types entrants CUSTOM
        de séquence basse pour les flux moteur (« Réception moteurs » seq 1,
        « Réception dossier Usinage » seq 2, « Réc. Garantie »…) → une RFQ
        fournisseur tombait par défaut sur « Réception moteurs » (dest
        CHKEN/Réception) au lieu de la réception fournisseur (dest CHKEN/Stock).

        On honore plutôt le type de réception déclaré sur l'entrepôt
        (warehouse.in_type_id = « Réception Fournisseur ») pour les sociétés
        moteur. R3 : override justifié — le natif ignore warehouse.in_type_id et
        se fie à la séquence, inadapté à notre multiplicité de types entrants.
        """
        company = self.env["res.company"].browse(company_id)
        if company and company._is_engine_company():
            warehouse = self.env["stock.warehouse"].search(
                [("company_id", "=", company_id)], limit=1,
            )
            if warehouse.in_type_id:
                return warehouse.in_type_id
        return super()._get_picking_type(company_id)

    def _mat12_resolve_dossier(self):
        """Dossier lié à ce RFQ.

        En Odoo 19 le dossier est posé DIRECTEMENT sur purchase.order.dossier_id
        à la création de la RFQ (cf engine.dashboard ~l.5684 po_vals['dossier_id']
        au déclenchement MAT-12 verdict Fail démontage). L'ancien fallback via
        purchase.order.group_id a été RETIRÉ (v19.0.37.0.8) : ce champ N'EXISTE
        PLUS sur purchase.order en Odoo 19 (legacy ≤v16) et levait une
        AttributeError à chaque create de PO sans dossier (catchée dans create()
        → spam de logs + activité MAT-12 jamais planifiée pour ce cas).
        """
        self.ensure_one()
        return self.dossier_id or self.env["engine.dossier"]

    def _mat12_schedule_magasin_activity(self):
        """Planifie l'activité de confirmation RFQ pour le magasinier
        (group_engine_magasin_manager). Idempotent."""
        self.ensure_one()
        dossier = self._mat12_resolve_dossier()
        if not dossier:
            return
        # Lien de traçabilité si pas encore posé.
        if not self.dossier_id:
            self.dossier_id = dossier.id
        group = self.env.ref(
            "octavize_check_engine.group_engine_magasin_manager",
            raise_if_not_found=False,
        )
        # Odoo 19 : res.groups expose `user_ids` (pas `users`, refonte groups).
        magasin_user = group.user_ids[:1] if group and group.user_ids else False
        Activity = self.env["mail.activity"]
        model_id = self.env["ir.model"]._get_id("purchase.order")
        if Activity.search_count([
            ("res_model_id", "=", model_id),
            ("res_id", "=", self.id),
            ("summary", "=", _MAT12_SUMMARY),
        ]):
            return
        act_values = {}
        if magasin_user:
            act_values["user_id"] = magasin_user.id
        self.activity_schedule(
            "mail.mail_activity_data_todo",
            summary=_(_MAT12_SUMMARY),
            note=_(
                "Demande d'achat de pièces générée pour le dossier %s. "
                "Vérifier les quantités/fournisseurs et confirmer le bon de "
                "commande pour lancer l'approvisionnement."
            ) % (dossier.ref or dossier.name or dossier.id),
            **act_values,
        )

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        for order in orders:
            try:
                order._mat12_schedule_magasin_activity()
            except Exception:  # noqa: BLE001
                _logger.exception(
                    "[MAT-12] planification activité magasinier a échoué "
                    "pour PO %s.", order.id,
                )
        return orders
