# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).

import logging

from odoo import _, fields, models


_logger = logging.getLogger(__name__)


class StockLocationMagasin(models.Model):
    """Plan 06 Magasin - Job 1 : flag emplacement 'Pieces neuves a controler'.

    Cet emplacement intermediaire accueille les receptions fournisseur des
    pieces flaggees needs_reception_check=True (Plan 06 Job 5). Une fois
    le controle fait par le chef d'orchestre, les pieces basculent vers
    l'etagere "Pret a livrer".
    """

    _inherit = "stock.location"

    is_engine_reception_check_location = fields.Boolean(
        string="Engine Reception Check Location",
        default=False,
        help="Marque l'emplacement où atterrissent les pièces fournisseur à contrôler avant rangement. Sert à le retrouver automatiquement.",
    )


class ResCompanyMagasin(models.Model):
    """Plan 06 Magasin - Job 1 : champs societe magasin.

    Ajoute :
      - engine_location_reception_check_id : emplacement 'Pieces neuves
        a controler' utilise par le routage des receptions (Job 5).

    Le _create_engine_stock_config() est etendu pour creer/lier cet
    emplacement de maniere idempotente.
    """

    _inherit = "res.company"

    engine_location_reception_check_id = fields.Many2one(
        "stock.location",
        string="Reception Check Location",
        domain=[("usage", "=", "internal")],
        help="Emplacement intermédiaire « Pièces neuves à contrôler » : les réceptions "
             "fournisseur des pièces à contrôler y atterrissent, en attente de contrôle "
             "avant rangement au magasin.",
    )

    def _get_engine_reception_check_location(self):
        """Retourne l'emplacement 'Pieces neuves a controler' de la societe.

        Idempotent : tente de creer la configuration si rien n'est trouve.
        """
        self.ensure_one()
        if self.engine_location_reception_check_id:
            return self.engine_location_reception_check_id

        Location = self.env["stock.location"]
        location = Location.search(
            [
                ("company_id", "=", self.id),
                ("usage", "=", "internal"),
                ("is_engine_reception_check_location", "=", True),
            ],
            limit=1,
        )
        if location:
            self.engine_location_reception_check_id = location.id
            return location

        # Pas de creation auto ici : cet emplacement reste optionnel.
        # Le post_init hook _post_init_engine_magasin() le cree si besoin.
        return Location

    def _create_engine_magasin_config(self):
        """Plan 06 Magasin - Job 1 : cree l'emplacement reception check.

        Idempotent. Appele par le post_init hook du module.
        """
        Location = self.env["stock.location"]
        for company in self:
            # R4 multi-company : NE configurer que les sociétés atelier moteur
            # (CHKEN). Sans cette garde, le post_init (qui itère sur toutes les
            # sociétés) et le backfill créaient l'emplacement aussi chez Flat
            # Experts SAS/GmbH (hors scope) — fuite cross-company.
            if not company._is_engine_company():
                continue
            if company.engine_location_reception_check_id:
                continue

            existing = Location.search(
                [
                    ("company_id", "=", company.id),
                    ("usage", "=", "internal"),
                    ("is_engine_reception_check_location", "=", True),
                ],
                limit=1,
            )
            if existing:
                company.engine_location_reception_check_id = existing.id
                continue

            warehouse = self.env["stock.warehouse"].search(
                [("company_id", "=", company.id)],
                limit=1,
            )
            if not warehouse:
                _logger.warning(
                    "Engine magasin config: no warehouse for company %s, "
                    "skipping reception check location.",
                    company.name,
                )
                continue

            location = Location.create({
                "name": _("Pièces neuves à contrôler"),
                "usage": "internal",
                "location_id": warehouse.lot_stock_id.id,
                "company_id": company.id,
                "active": True,
                "is_engine_reception_check_location": True,
            })
            company.engine_location_reception_check_id = location.id
            _logger.info(
                "Engine magasin config: created reception check location "
                "%s for company %s.",
                location.complete_name,
                company.name,
            )
