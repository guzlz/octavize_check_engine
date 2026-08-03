# -*- coding: utf-8 -*-
"""v19.0.36.18.0 (2026-05-29) — Sprint 4 ES-B3 : picking ES dormant + blocage
validation tant que l'acompte n'est pas payé.

Décision Augustin 2026-05-29 (arbitrage C1/ES-B3) : un picking de livraison ES
peut être créé avant le paiement (raccourci commercial action_launch_es_delivery
ou flux B2). Tant que la facture acompte du dossier n'est pas payée, on bloque
le button_validate + on affiche un message rouge. Le paiement débloque
automatiquement (le champ computed se recalcule au flip de payment_state, déjà
déclenché par _invoice_paid_hook).

ADDITIF (fichier inherit séparé) :
- stock.picking.engine_blocking_message (Char computed) : non vide = bloqué.
- override button_validate : raise si bloqué.
- le dashboard Logistique peut filtrer engine_blocking_message=False pour
  masquer les pickings non payés au préparateur de colis.

Pas de rework du flux existant : _create_es_early_delivery continue de créer le
picking comme avant ; on ajoute seulement la garde au validate.
"""
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

_PAID_STATES = ("paid", "in_payment", "reversed")


class StockPickingEsBlock(models.Model):
    _inherit = "stock.picking"

    engine_blocking_message = fields.Char(
        string="Blocage livraison",
        compute="_compute_engine_blocking_message",
        help="Renseigné quand la livraison est bloquée (ex. ES dont l'acompte "
             "n'est pas payé) : la validation est refusée et le préparateur ne "
             "voit pas le colis. Le paiement débloque automatiquement.",
    )

    @api.depends(
        "state", "picking_type_code", "type_OF",
        "sale_id", "sale_id.invoice_ids.payment_state",
        "dossier_id.type_OF",
    )
    def _compute_engine_blocking_message(self):
        for picking in self:
            picking.engine_blocking_message = (
                picking._engine_es_blocking_reason()
            )

    def _engine_es_blocking_reason(self):
        """Retourne le message de blocage ES (str) ou '' si non bloqué."""
        self.ensure_one()
        if self.state in ("done", "cancel"):
            return ""
        if self.picking_type_code != "outgoing":
            return ""
        type_of = self._resolve_type_of()
        if type_of != "ES":
            return ""
        sale = self.sale_id
        if not sale:
            return ""
        invoices = sale.invoice_ids.filtered(
            lambda m: m.move_type == "out_invoice" and m.state == "posted"
        )
        if not invoices:
            return _(
                "Ne pas envoyer — aucune facture acompte postée. "
                "Le paiement débloque automatiquement la livraison."
            )
        # Bloqué tant qu'au moins une facture n'est pas (au moins) payée.
        if any(inv.payment_state not in _PAID_STATES for inv in invoices):
            return _(
                "Ne pas envoyer — facture acompte impayée. "
                "Le paiement débloque automatiquement la livraison."
            )
        return ""

    def button_validate(self):
        for picking in self:
            reason = picking._engine_es_blocking_reason()
            if reason:
                raise UserError(_(
                    "Livraison ES bloquée (%(picking)s) : %(reason)s",
                    picking=picking.name or picking.display_name,
                    reason=reason,
                ))
        return super().button_validate()
