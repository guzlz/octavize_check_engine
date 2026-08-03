# Part of Octavize CHECK ENGINE.
"""v19.0.38.80.0 (Augustin) — Protection des catégories produit SEEDÉES.

Beaucoup de comportements métier sont câblés sur les catégories (is_engine_recondit,
is_engine_component, always_replace, emplacements de rangement par catégorie…). Si
un utilisateur supprime une catégorie seedée par le module, le workflow casse
(env.ref introuvable, computes qui retombent à False). On interdit donc la
suppression de TOUTE catégorie seedée (xmlid `octavize_check_engine`) **ET de tout
ancêtre** d'une catégorie seedée.

⚠ Pourquoi l'ancêtre aussi : `product.category.parent_id` est `ondelete='cascade'`
(FK Postgres). Supprimer un parent (ex. la racine native « Matériel »
`product.product_category_goods`, ou « Porsche ») détruisait en cascade SQL les
catégories seedées enfantes SANS repasser par ce `unlink()` → le garde-fou
précédent (qui ne regardait que `self`) était contourné et tout l'arbre partait.
Incident 2026-06-07 : suppression de « Matériel » → 158 produits orphelins de
catégorie. On bloque désormais dès qu'une catégorie seedée se trouve dans
`self`-ou-descendants.

Seules les catégories créées manuellement (sans xmlid module et sans descendant
seedé) restent supprimables. Renommer / réorganiser une catégorie seedée reste
permis ; seule la suppression est interdite.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

ENGINE_ROLE_SELECTION = [
    ("moteur", "Moteur (complet)"),
    ("boite", "Boîte de vitesse"),
    ("piece", "Pièce"),
    ("kit", "Kit"),
]


class ProductCategory(models.Model):
    _inherit = "product.category"

    # v19.0.38.81.0 — Rôle catalogue MULTI-MARQUE (Augustin). Les menus
    # « Type moteur » / « Modèle moteur » et « Catalogue pièces » ne filtrent PAS
    # sur un xmlid Porsche codé en dur (sinon un futur « Maserati / Moteur complet »
    # créé par l'admin n'y apparaîtrait pas). Ils filtrent sur ce rôle, hérité par
    # les sous-catégories. Pour brancher une nouvelle marque : l'admin crée
    # « ‹Marque› / Moteur complet » et y met le rôle « Moteur fini » → ses moteurs
    # remontent dans les catalogues automatiquement, SANS code.
    engine_role = fields.Selection(
        ENGINE_ROLE_SELECTION,
        string="Rôle catalogue atelier",
        help="Range la catégorie (et ses sous-catégories) dans un catalogue atelier : "
             "« Moteur fini » → menus Type/Modèle moteur, « Pièce » → catalogue pièces, "
             "« Kit » → kits. À poser sur la racine d'une marque (ex. « Maserati / Moteur "
             "complet ») ; hérité en dessous. Vide = catégorie purement organisationnelle.",
    )
    effective_engine_role = fields.Selection(
        ENGINE_ROLE_SELECTION,
        string="Rôle effectif",
        compute="_compute_effective_engine_role",
        store=True,
        recursive=True,
        help="Rôle propre de la catégorie ou, à défaut, celui hérité du parent. "
             "C'est ce champ (brand-agnostic) que les catalogues utilisent.",
    )

    @api.depends("engine_role", "parent_id.effective_engine_role")
    def _compute_effective_engine_role(self):
        for cat in self:
            cat.effective_engine_role = (
                cat.engine_role or cat.parent_id.effective_engine_role or False
            )

    def unlink(self):
        # Toutes les catégories seedées par le module (réelles, existantes).
        seeded_ids = self.env["ir.model.data"].sudo().search([
            ("model", "=", "product.category"),
            ("module", "=", "octavize_check_engine"),
        ]).mapped("res_id")
        seeded = self.browse(seeded_ids).exists()
        # On supprimerait une seedée si elle est dans self OU descendante d'un
        # élément de self (la cascade FK l'emporterait). child_of inclut self.
        affected = self.search([("id", "child_of", self.ids)])
        endangered = affected & seeded
        if endangered:
            raise UserError(_(
                "Impossible de supprimer ces catégories : elles sont créées par le "
                "module CHECK ENGINE (ou en sont le parent) et structurent les "
                "automatismes de l'atelier (identification moteur / pièces, règles "
                "de rangement, remplacement…). Les supprimer — y compris via la "
                "suppression d'une catégorie parente, qui cascaderait — casserait le "
                "flux.\n\n%s\n\nVous pouvez les renommer ou les réorganiser, mais "
                "pas les supprimer. Seules les catégories que vous avez créées "
                "manuellement (sans automatisme rattaché) peuvent être supprimées."
            ) % "\n".join("• %s" % c.display_name for c in endangered))
        return super().unlink()
