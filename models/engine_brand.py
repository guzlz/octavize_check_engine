# Part of Octavize CHECK ENGINE.
"""v19.0.38.81.0 (Augustin) — Référentiel MARQUE moteur.

La marque (Porsche, Maserati, Jaguar…) est portée par un champ dédié sur le
produit (product.template.marque_moteur_id) + le nom, PAS par une catégorie
(éviterait de répliquer l'arbre par marque) ni par un attribut (créerait des
variantes inutiles). Référentiel géré par l'admin (Catalogue > Marques moteur) :
ajouter une marque = créer un enregistrement ici, zéro code.

À NE PAS confondre avec le fournisseur (res.partner, onglet Achats).
"""
from odoo import fields, models


class EngineBrand(models.Model):
    _name = "engine.brand"
    _description = "Marque moteur"
    _order = "sequence, name"

    name = fields.Char(string="Marque", required=True, translate=False)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)

    _sql_constraints = [
        ("name_uniq", "unique(name)", "Cette marque existe déjà."),
    ]
