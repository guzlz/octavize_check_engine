# Part of Octavize CHECK ENGINE.
"""v19.0.34.0.5 (Augustin 2026-05-26) — Filtrage owner_id sur la vue
"Prévision de stock" native Odoo (stock.forecasted_product_product).

PROBLÈME :
Le rapport natif `stock.forecasted_product_product._move_confirmed_domain`
ne filtre PAS les moves par `restrict_partner_id`. Donc même si un move
appartient à un client (cycle MATCHING/GARANTIE/USINAGE), il apparaît dans
la prévision du stock entreprise — bruit visuel + confusion.

FIX :
Override `_move_confirmed_domain` et `_move_draft_domain` pour ajouter
le filtre `restrict_partner_id IN [False, company.partner_id]` quand on
est sur une engine company.

v19.0.38.133.0 (2026-06-07) — Filtrage owner_id sur les QUANTS du rapport.
Le commentaire ci-dessous était FAUX : la ligne "Disponible en stock" du
rapport ne passe PAS par `_compute_quantities_dict` (qui, lui, est bien
filtré par owner via engine_product.py v32.0.14). Elle lit `stock.quant`
en direct via `_get_quant_domain` (stock_forecasted.py natif), SANS filtre
owner → une unité appartenant à un client (owner_id = partner client, ex.
pièce sur un chariot Matching) était comptée comme stock dispo CHKEN.
Symptôme : fiche produit = 1 dispo, Prévision = 2.
FIX : override `_get_quant_domain` pour ajouter le même filtre owner que la
fiche produit (`owner_id IN [False, company.partner_id]`) sur engine company.
"""

from odoo import models


class StockForecastedProductProduct(models.AbstractModel):
    _inherit = "stock.forecasted_product_product"

    def _move_confirmed_domain(self, product_template_ids, product_ids, wh_location_ids):
        in_domain, out_domain = super()._move_confirmed_domain(
            product_template_ids, product_ids, wh_location_ids,
        )
        owner_filter = self._engine_restrict_partner_filter()
        if owner_filter:
            in_domain = in_domain + owner_filter
            out_domain = out_domain + owner_filter
        return in_domain, out_domain

    def _move_draft_domain(self, product_template_ids, product_ids, wh_location_ids):
        in_domain, out_domain = super()._move_draft_domain(
            product_template_ids, product_ids, wh_location_ids,
        )
        owner_filter = self._engine_restrict_partner_filter()
        if owner_filter:
            in_domain = in_domain + owner_filter
            out_domain = out_domain + owner_filter
        return in_domain, out_domain

    def _get_quant_domain(self, location_ids, products):
        """Ligne "Disponible en stock" du rapport = lecture directe des
        quants (natif). On y ajoute le filtre owner pour ne pas mélanger le
        stock appartenant à un client (cycle Matching/Garantie/Usinage) avec
        le stock dispo CHKEN — cohérent avec qty_available (engine_product).
        """
        domain = super()._get_quant_domain(location_ids, products)
        owner_filter = self._engine_restrict_owner_filter()
        if owner_filter:
            domain = domain + owner_filter
        return domain

    def _engine_restrict_owner_filter(self):
        """Domain filter sur `owner_id` des quants (engine companies) :
        propriétaire vide (= entreprise) ou égal au partner_id de la company.
        Aucun filtre sinon.
        """
        company = self._engine_filtered_company()
        if not company:
            return []
        return [
            "|",
            ("owner_id", "=", False),
            ("owner_id", "=", company.partner_id.id),
        ]

    def _engine_restrict_partner_filter(self):
        """Retourne le domain filter sur restrict_partner_id (engine
        companies). Aucun filtre sinon.
        """
        company = self._engine_filtered_company()
        if not company:
            return []
        # Moves dont restrict_partner_id est False (= entreprise) ou égal
        # au partner_id de la company (cas edge).
        return [
            "|",
            ("restrict_partner_id", "=", False),
            ("restrict_partner_id", "=", company.partner_id.id),
        ]

    def _engine_filtered_company(self):
        """La company courante si c'est une engine company avec partner_id,
        sinon False (pas de filtrage = natif intact).
        """
        company = self.env.company
        if "engine_workshop_enabled" not in company._fields:
            return False
        if not company.engine_workshop_enabled:
            return False
        if not company.partner_id:
            return False
        return company
