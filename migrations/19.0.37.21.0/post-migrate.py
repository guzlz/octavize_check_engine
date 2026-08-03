# -*- coding: utf-8 -*-
"""v19.0.37.21.0 (refonte page blanche, Inc 6) — chemises : PAS de seed auto.

Décision Augustin 2026-06-02 : les chemises NE SONT PAS universelles (chaque
moteur a les siennes). La « demande de pièce » chemises ne doit donc PAS être
seedée automatiquement sur les templates CQ Valorisation — c'est une ligne que
l'admin ajoute MANUELLEMENT sur le formulaire de CHAQUE modèle de contrôle Valo
(onglet « Décisions / demandes de pièce »), en choisissant le bon produit chemise
pour ce moteur.

Le modèle (`engine.control.template.operation.decision` type 'part_request' +
product_id + part_target) et la vue sont livrés par le module ; cette migration
ne seede rien (no-op). Conservée pour l'historique de version.
"""


def migrate(cr, version):
    # No-op volontaire : la demande de pièce chemises est configurée à la main
    # par moteur (cf docstring). cf migration 37.22.0 qui retire l'éventuel
    # enregistrement auto-seedé par une version antérieure de ce fichier.
    return
