# Part of Octavize CHECK ENGINE.
"""v19.0.33.0.78 — Wizard logistique de validation d'une réception USINAGE.

Workflow Augustin 2026-05-25 :
1. Commercial : saisit pièces attendues sur le dossier (filtré BOM).
2. Commercial clique "Lancer la réception" → crée stock.picking incoming
   (type REC-PIE-USI/, dest = Zone valorisation/réception).
3. Logistique ouvre ce wizard depuis le picking. Le wizard liste les
   moves prévus. La logistique peut :
   - **Ajouter** une ligne si plus de pièces que prévu (filtre BOM).
   - **Supprimer** une ligne si moins.
   - Pour chaque pièce reçue : **prendre une photo OBLIGATOIRE** et la
     joindre à la ligne.
   - Le SN est **auto-généré** par le système (séquence catégorie :
     BL/CU/VL/IM/PI ou AC fallback) — pas de saisie manuelle.
4. Au validate :
   - Crée 1 stock.lot serial par ligne (name = SN auto via séquence
     catégorie, image_1920 = photo réception, engine_dossier_id).
   - Assigne lot_id sur le move_line correspondant.
   - Valide le picking via button_validate.
   - Bascule les pieces du dossier 'expected' → 'received' + lie lot_id.
   - Renvoie une action ir.actions.report stock.action_report_lot_label
     pour imprimer les étiquettes PDF des SN créés.
"""

import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


# v19.0.38.x — Mapping catégorie produit → préfixe séquence barcode, par XMLID
# (robuste aux renommages FR/EN). AVANT : mapping par NOM anglais (« Engine Block »…)
# qui ne matchait JAMAIS les catégories FR seedées (« Bloc & bas-moteur »…) → le
# préfixe SN USINAGE retombait TOUJOURS sur le fallback « AC » au lieu de BL/CU/VL/IM/PI.
# On matche désormais par xmlid de catégorie (comme engine_stock_flow.py), en
# remontant la hiérarchie. Cf audit catégories 2026-06-10.
CATEGORY_XMLID_TO_PREFIX = {
    "octavize_check_engine.category_engine_block": "BL",
    "octavize_check_engine.category_engine_head": "CU",
    "octavize_check_engine.category_engine_crankshaft": "VL",
    "octavize_check_engine.category_engine_ims": "IM",
    "octavize_check_engine.category_engine_piston": "PI",
}
PREFIX_TO_SEQUENCE = {
    "BL": "engine.bloc.barcode",
    "CU": "engine.culasse.barcode",
    "VL": "engine.vilebrequin.barcode",
    "IM": "engine.ims.barcode",
    "PI": "engine.piston.barcode",
}
# Fallback pour les pièces hors catégories ci-dessus (Autre).
FALLBACK_SEQUENCE_CODE = "engine.accessoire.barcode"


class EngineUsinageReceptionWizard(models.TransientModel):
    _name = "engine.usinage.reception.wizard"
    _description = "Validation logistique réception USINAGE"

    picking_id = fields.Many2one(
        "stock.picking",
        string="Transfert de réception",
        required=True,
        domain="[('dossier_id.type_OF', '=', 'USINAGE'),"
               " ('state', 'in', ('draft', 'confirmed', 'assigned'))]",
    )
    dossier_id = fields.Many2one(
        related="picking_id.dossier_id",
        readonly=True,
    )
    motor_model_id = fields.Many2one(
        related="dossier_id.motor_model_id",
        readonly=True,
    )
    bom_component_ids = fields.Many2many(
        "product.product",
        related="dossier_id.bom_component_ids",
        readonly=True,
    )
    line_ids = fields.One2many(
        "engine.usinage.reception.wizard.line",
        "wizard_id",
        string="Pièces reçues",
    )
    notes = fields.Text(string="Notes réception")

    # ──────────────────────────────────────────────────────────────────
    # Helpers
    # ──────────────────────────────────────────────────────────────────

    @api.model
    def _resolve_category_prefix(self, product):
        """Remonte la chaîne de catégories pour trouver le préfixe SN, par XMLID
        (robuste aux renommages). Construit {categ.id: préfixe} depuis les xmlids
        cœur, puis remonte categ → parent jusqu'à match."""
        id_to_prefix = {}
        for xmlid, prefix in CATEGORY_XMLID_TO_PREFIX.items():
            categ = self.env.ref(xmlid, raise_if_not_found=False)
            if categ:
                id_to_prefix[categ.id] = prefix
        categ = product.categ_id
        while categ:
            if categ.id in id_to_prefix:
                return id_to_prefix[categ.id]
            categ = categ.parent_id
        return ""  # fallback → séquence accessoire (AC)

    @api.model
    def _next_serial_for_product(self, product):
        """Génère un SN auto via la séquence catégorie ou le fallback
        engine.accessoire.barcode (AC)."""
        prefix = self._resolve_category_prefix(product)
        seq_code = PREFIX_TO_SEQUENCE.get(prefix) or FALLBACK_SEQUENCE_CODE
        return self.env["ir.sequence"].next_by_code(seq_code)

    # ──────────────────────────────────────────────────────────────────
    # default_get : auto-remplit les lignes depuis le picking
    # ──────────────────────────────────────────────────────────────────

    @api.model
    def default_get(self, fields_list):
        defaults = super().default_get(fields_list)
        active_model = self.env.context.get("active_model")
        active_id = self.env.context.get("active_id")
        picking_id = defaults.get("picking_id")
        if not picking_id and active_model == "stock.picking" and active_id:
            picking_id = active_id
            defaults["picking_id"] = picking_id
        if not picking_id and active_model == "engine.dossier" and active_id:
            picking = self.env["stock.picking"].search([
                ("dossier_id", "=", active_id),
                ("picking_type_id.code", "=", "incoming"),
                ("state", "in", ("draft", "confirmed", "assigned")),
            ], limit=1)
            if picking:
                picking_id = picking.id
                defaults["picking_id"] = picking_id
        if picking_id:
            picking = self.env["stock.picking"].browse(picking_id)
            defaults["line_ids"] = [
                (0, 0, {
                    "product_id": move.product_id.id,
                    "qty": move.product_uom_qty,
                    "move_id": move.id,
                })
                for move in picking.move_ids
                if move.state not in ("done", "cancel") and move.product_id
            ]
        return defaults

    # ──────────────────────────────────────────────────────────────────
    # Validation
    # ──────────────────────────────────────────────────────────────────

    def action_validate(self):
        """v19.0.33.0.78 :
        1. Pré-checks (photo obligatoire par ligne).
        2. Crée/cancel les moves selon les lignes ajoutées/supprimées.
        3. Pour chaque ligne : génère SN auto, crée stock.lot + image,
           assigne move_line.lot_id.
        4. Valide le picking.
        5. Bascule pieces dossier expected → received + lie lot_id.
        6. Renvoie action report PDF étiquettes lots.
        """
        self.ensure_one()
        picking = self.picking_id
        if not picking:
            raise UserError(_("Aucun transfert de réception lié."))
        if not self.line_ids:
            raise UserError(_("Saisis au moins une pièce reçue."))
        # Photo obligatoire par ligne.
        missing_photo = self.line_ids.filtered(lambda l: not l.reception_photo)
        if missing_photo:
            raise UserError(_(
                "Photo de réception obligatoire pour : %(p)s.",
            ) % {
                "p": ", ".join(missing_photo.mapped("product_id.display_name")),
            })
        company = picking.company_id or self.env.company
        Lot = self.env["stock.lot"]
        Move = self.env["stock.move"]
        ML = self.env["stock.move.line"]
        # Phase 1 : créer / mettre à jour les moves selon les lignes.
        moves_to_keep = self.env["stock.move"]
        for line in self.line_ids:
            move = line.move_id
            if not move:
                move = Move.with_company(company).create({
                    "product_id": line.product_id.id,
                    "product_uom_qty": line.qty or 1.0,
                    "product_uom": line.product_id.uom_id.id,
                    "location_id": picking.location_id.id,
                    "location_dest_id": picking.location_dest_id.id,
                    "picking_id": picking.id,
                    "company_id": company.id,
                })
                move._action_confirm()
                line.move_id = move.id
            else:
                if move.product_uom_qty != (line.qty or 1.0):
                    move.product_uom_qty = line.qty or 1.0
            moves_to_keep |= move
        # Phase 2 : annule les moves orphelins.
        for move in picking.move_ids:
            if move.state in ("done", "cancel"):
                continue
            if move not in moves_to_keep:
                move._action_cancel()
        # Phase 3 : crée stock.lot par ligne avec SN auto + photo +
        # assigne sur le move_line.
        # v19.0.38.201.0 (Inc L) — owner=client posé sur le move_line : la pièce
        # reçue porte owner=client (comme un moteur matching). Indispensable pour
        # qu'elle circule dans les zones (le helper lot-scopé filtre+stampe owner)
        # et que la livraison la consomme (sinon quant fantôme négatif owner=False).
        owner = picking.dossier_id.owner_id if picking.dossier_id else False
        created_lots = self.env["stock.lot"]
        for line in self.line_ids:
            move = line.move_id
            if not move or move.state == "cancel":
                continue
            product = line.product_id
            # Force tracking serial si pas déjà.
            if product.tracking != "serial":
                product.tracking = "serial"
            sn = self._next_serial_for_product(product)
            if not sn:
                raise UserError(_(
                    "Impossible de générer un SN pour %(p)s (séquence "
                    "engine.<categ>.barcode introuvable).",
                ) % {"p": product.display_name})
            lot_vals = {
                "name": sn,
                "product_id": product.id,
                "company_id": company.id,
            }
            if "engine_dossier_id" in Lot._fields:
                lot_vals["engine_dossier_id"] = picking.dossier_id.id
            if "image_1920" in Lot._fields:
                lot_vals["image_1920"] = line.reception_photo
            lot = Lot.create(lot_vals)
            created_lots |= lot
            # Assign sur le move_line.
            move._action_assign()
            ml = move.move_line_ids[:1]
            if not ml:
                ml = ML.create({
                    "move_id": move.id,
                    "product_id": product.id,
                    "product_uom_id": product.uom_id.id,
                    "location_id": picking.location_id.id,
                    "location_dest_id": picking.location_dest_id.id,
                    "quantity": line.qty or 1.0,
                    "picking_id": picking.id,
                    "company_id": company.id,
                    "owner_id": owner.id if owner else False,
                })
            ml.write({
                "lot_id": lot.id,
                "quantity": line.qty or 1.0,
                "picked": True,
                "owner_id": owner.id if owner else False,
            })
        if self.notes:
            picking.dossier_id.message_post(
                body=_("Notes réception USINAGE : %s") % self.notes,
                subtype_xmlid="mail.mt_note",
            )
        # Phase 4 : valide le picking.
        try:
            picking.with_context(
                skip_backorder=True,
                picking_ids_not_to_backorder=picking.ids,
            ).button_validate()
        except Exception as exc:  # noqa: BLE001
            raise UserError(_(
                "Échec validation du picking %(p)s : %(e)s",
            ) % {"p": picking.name, "e": exc})
        # Phase 5 : bascule pieces dossier expected → received.
        dossier = picking.dossier_id
        if dossier:
            consumed_piece_ids = set()
            line_to_lot = {}
            # Re-match : pour chaque ligne, on a déjà créé son lot dans
            # Phase 3. On retrouve le lot via move_line.
            for line in self.line_ids:
                if not line.move_id or line.move_id.state == "cancel":
                    continue
                lot = line.move_id.move_line_ids[:1].lot_id
                if lot:
                    line_to_lot[line.id] = lot
            for line in self.line_ids:
                lot = line_to_lot.get(line.id)
                if not lot:
                    continue
                piece = dossier.piece_ids.filtered(
                    lambda p: p.product_id == line.product_id
                    and p.state == "expected"
                    and p.id not in consumed_piece_ids
                )[:1]
                if not piece:
                    continue
                consumed_piece_ids.add(piece.id)
                piece.write({"state": "received", "lot_id": lot.id})
            if dossier.state in (
                "prise_en_charge", "acompte_paye", "acompte", "devis_confirme",
            ):
                dossier.state = "reception_faite"
            # v19.0.38.201.0 (Inc L) — crée les OF usinage MAINTENANT que chaque
            # pièce a son lot (sérié) : seul point où piece.lot_id est garanti posé.
            # Les WO (diag/sablage/rectif) typés zone permettent la circulation +
            # le verrou rectif. Idempotent (skip pièce avec OF actif). Non bloquant.
            try:
                dossier.sudo()._ensure_usinage_production()
            except Exception:  # noqa: BLE001
                _logger.exception(
                    "[Inc L USINAGE] Échec création OF usinage dossier %s",
                    dossier.id,
                )
            # v19.0.33.0.81 — Génère la "Fiche réception pièces Usinage"
            # PDF + attache au folder Documents du dossier (pattern Matching).
            try:
                dossier._ensure_usinage_reception_document()
            except Exception:  # noqa: BLE001
                pass  # Non bloquant — le PDF est régénérable manuellement.
        # Phase 6 : impression du PDF CONDENSÉ de réception (fiche pièce +
        # languette code-barres à découper/coller + fiche OF) — v19.0.38.234.0,
        # même document que les autres flux (généralisation). Une fiche par pièce
        # reçue (le titre devient « Fiche de réception pièce » pour l'usinage).
        if created_lots:
            report = self.env.ref(
                "octavize_check_engine.action_report_engine_reception_bundle",
                raise_if_not_found=False,
            )
            if report:
                return report.report_action(created_lots)
        return {
            "type": "ir.actions.act_window",
            "name": _("Picking %s") % picking.name,
            "res_model": "stock.picking",
            "res_id": picking.id,
            "view_mode": "form",
            "target": "current",
        }


class EngineUsinageReceptionWizardLine(models.TransientModel):
    _name = "engine.usinage.reception.wizard.line"
    _description = "Ligne wizard validation réception USINAGE"

    wizard_id = fields.Many2one(
        "engine.usinage.reception.wizard",
        ondelete="cascade",
        required=True,
    )
    move_id = fields.Many2one(
        "stock.move",
        ondelete="set null",
        help="Mouvement de stock d'origine du transfert. Vide si la ligne a été "
             "ajoutée à la main pendant la validation.",
    )
    product_id = fields.Many2one(
        "product.product",
        string="Pièce BOM",
        required=True,
        domain="[('id', 'in', parent.bom_component_ids)]",
    )
    qty = fields.Float(
        string="Quantité",
        default=1.0,
        required=True,
    )
    # v19.0.33.0.78 — photo réception obligatoire (preuve état pièce
    # à l'arrivée + traçabilité litige client). Stockée sur stock.lot.
    reception_photo = fields.Binary(
        string="Photo réception",
        attachment=True,
        help="Photo prise à la réception physique, conservée sur le lot créé "
             "pour cette pièce (preuve d'état en cas de litige).",
    )
    reception_photo_filename = fields.Char()
