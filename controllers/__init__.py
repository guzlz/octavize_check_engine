from . import product_configurator
# v19.0.38.200.0 — contrôleur stock_barcode SUPPRIMÉ : on abandonne l'app Barcode
# native (Enterprise) comme point d'entrée de scan. Le scan vit désormais dans
# l'app CHECK ENGINE (dashboard) — système indépendant. Dépendance `stock_barcode`
# retirée du manifest (on garde `barcodes` pour la nomenclature/le parsing).
