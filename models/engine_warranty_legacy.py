# -*- coding: utf-8 -*-
"""v19.0.36.3.1 (2026-05-29) — Sprint 2 GAR-A1 + GAR-L1 (champs additifs).

Fichier inherit séparé (et non édition des gros modèles engine_dossier.py /
stock_lot.py / sale_order_line.py) pour limiter le risque : ces champs sont
purement additifs.

GAR-A1 — moteur garantie hors DB : un moteur livré avant la mise en service
du module (ou dont le lot a été perdu) peut revenir sous garantie sans
stock.lot existant. On ouvre alors le dossier en mode "legacy" avec saisie
manuelle (VIN / modèle / date), et la réception crée un stock.lot rétroactif
marqué engine_legacy_lot=True pour l'audit.

GAR-L1 — under_warranty : devient un computed (price_unit == 0). Toutes les
lignes de devis GARANTIE arrivent à 0 € ; le commercial monte le prix des
lignes hors couverture. Une ligne à 0 € = couverte. Sert au reporting par tier
(décision 2026-05-29, cf [[feedback_matrice_m9_aide_decision]]).
"""
from odoo import api, fields, models


class EngineDossierWarrantyLegacy(models.Model):
    _inherit = "engine.dossier"

    # GAR-A1 — fallback moteur hors DB
    engine_motor_not_in_db = fields.Boolean(
        string="Moteur absent de la base (legacy)",
        default=False,
        help="À cocher quand le moteur en garantie n'existe pas en base (livré "
             "avant le module). Débloque la saisie manuelle VIN/modèle/date et "
             "crée un lot rétroactif à la réception.",
    )
    engine_legacy_motor_vin = fields.Char(
        string="VIN moteur (legacy)",
        help="VIN saisi à la main quand le moteur n'est pas en base.",
    )
    engine_legacy_motor_model = fields.Char(
        string="Modèle moteur (legacy)",
        help="Modèle/série du moteur saisi à la main quand il n'est pas en base.",
    )
    engine_legacy_motor_date = fields.Date(
        string="Date livraison estimée (legacy)",
        help="Date de livraison d'origine estimée, pour évaluer l'éligibilité "
             "garantie quand le moteur n'est pas en base.",
    )
    # GAR-B1 — traçabilité dossier-à-dossier explicite (en plus de
    # original_dossier_id natif au module). Pointe le dossier d'origine
    # quand le retour garantie est rattaché via stock.return.picking.
    engine_warranty_origin_dossier_id = fields.Many2one(
        "engine.dossier",
        string="Dossier garantie — origine",
        index="btree_not_null",
        help="Dossier d'origine du moteur revenu sous garantie (traçabilité). "
             "Renseigné automatiquement au lancement de la réception garantie.",
    )

    # GAR-A2 (décision Augustin E2, v19.0.36.21.0) — palier de garantie du
    # dossier, hérité du dossier d'origine + override manuel possible.
    warranty_tier_id = fields.Many2one(
        "engine.warranty.tier",
        string="Palier de garantie",
        compute="_compute_warranty_tier_id",
        store=True,
        readonly=False,
        help="Palier M9 (Start / Power / …) du dossier garantie. Hérité du "
             "dossier d'origine, modifiable, et repris par défaut sur le "
             "certificat de garantie.",
    )

    # v19.0.38.273.2 — dépendre aussi du PALIER de l'origine : le commercial
    # le saisit au devis, souvent APRÈS que le dossier garantie existe (champ
    # Commerce ▸ Garantie ajouté v38.271) ; sans ça l'héritage ne se déclenche
    # jamais et le wizard certificat part vide.
    @api.depends(
        "engine_warranty_origin_dossier_id",
        "engine_warranty_origin_dossier_id.warranty_tier_id",
        "original_dossier_id",
        "original_dossier_id.warranty_tier_id",
    )
    def _compute_warranty_tier_id(self):
        for dossier in self:
            # Ne pas écraser un choix manuel déjà posé.
            if dossier.warranty_tier_id:
                continue
            origin = (
                dossier.engine_warranty_origin_dossier_id
                or dossier.original_dossier_id
            )
            tier = origin.warranty_tier_id if origin else False
            dossier.warranty_tier_id = tier.id if tier else False


class StockLotWarrantyLegacy(models.Model):
    _inherit = "stock.lot"

    engine_legacy_lot = fields.Boolean(
        string="Lot legacy (créé rétroactivement)",
        default=False,
        help="Lot créé rétroactivement pour un moteur en garantie absent de la "
             "base. Marque d'audit : ne correspond à aucune fabrication tracée.",
    )


class SaleOrderLineWarranty(models.Model):
    _inherit = "sale.order.line"

    # GAR-L1 — under_warranty computed (price_unit == 0). store=True pour le
    # reporting/costing par tier. Une ligne à 0 € = prise en charge garantie.
    engine_under_warranty = fields.Boolean(
        string="Sous garantie (couvert)",
        compute="_compute_engine_under_warranty",
        store=True,
        help="Vrai quand le prix unitaire est à 0 € : la ligne est prise en "
             "charge par la garantie. Mettre un prix la passe hors garantie. "
             "Sert au reporting par palier.",
    )

    @api.depends("price_unit")
    def _compute_engine_under_warranty(self):
        for line in self:
            line.engine_under_warranty = (line.price_unit or 0.0) == 0.0
