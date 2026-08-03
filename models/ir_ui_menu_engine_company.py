# Part of Octavize CHECK ENGINE.
"""v19.0.33.0.54 — Cache le menu app CHECK ENGINE quand la company
courante n'est pas engine-enabled (Flat Experts SAS, GmbH…).

Sans ce filtre, un user multi-company logged sur Flat Experts voyait
l'app CHECK ENGINE dans la palette d'apps mais toutes les actions
plantaient avec MultiCompanyAccessError sur stock.location et co. car
les records (locations, dossiers, MO…) appartiennent à la company
CHKEN et l'env.company ne donne pas l'accès cross-company.

Approche : override `_load_menus_blacklist()` natif pour pousser le
menu_engine_root + ses descendants dans la liste exclue quand
`env.company.engine_workshop_enabled == False`.

`load_menus` natif est ormcache'd sur (uid, debug, lang). Le switch
de company sans full reload de session ne réinvalide pas ce cache →
le client garde les anciens menus. On invalide manuellement le cache
parent au moment où `_load_menus_blacklist` est appelé sur une
company différente de la précédente (tracking par registry attr).
"""

from odoo import api, models


class IrUiMenu(models.Model):
    _inherit = "ir.ui.menu"

    def _load_menus_blacklist(self):
        """Liste des menu_ids à exclure pour l'utilisateur courant.

        Retourne l'arbre complet (menu root engine + tous descendants)
        si la company courante n'est pas engine-enabled.
        """
        blacklist = list(super()._load_menus_blacklist())
        company = self.env.company
        is_engine = (
            "engine_workshop_enabled" in company._fields
            and company.engine_workshop_enabled
        )
        if is_engine:
            return blacklist
        root = self.env.ref(
            "octavize_check_engine.menu_engine_root",
            raise_if_not_found=False,
        )
        if not root:
            return blacklist
        descendants = self.sudo().search([("id", "child_of", root.id)])
        return blacklist + descendants.ids

    @api.model
    def _engine_clear_load_menus_cache_if_needed(self):
        """v19.0.33.0.54 — invalide le cache ormcache natif de
        `load_menus` si la company courante diffère de celle stockée
        au précédent appel (tracking par attribut sur le registry).

        Le cache natif est keyé sur (uid, debug, lang) sans company →
        si l'user multi-company switch sans reload, on remet le menu
        d'avant. Cette invalidation force le re-compute.
        """
        registry = self.env.registry
        cache_key_attr = f"_engine_last_company_uid_{self.env.uid}"
        current = self.env.company.id
        previous = getattr(registry, cache_key_attr, None)
        if previous is not None and previous != current:
            registry.clear_cache()
        setattr(registry, cache_key_attr, current)

    @api.model
    def load_menus(self, debug):
        self._engine_clear_load_menus_cache_if_needed()
        return super().load_menus(debug)
