# -*- coding: utf-8 -*-
"""v38.141 — Consolidation des réglages dashboard sur une page unique.

Drop des colonnes fantômes (délais client par type d'OF sur res.company, jamais
lus) et du champ mort delivery_weeks sur engine.delay.config. Le délai client
vit désormais uniquement dans engine.delay.config.sla_days.
"""


def migrate(cr, version):
    # 4 champs fantômes res.company : alimentés par l'ancien drawer, lus par
    # personne. La vraie source est engine.delay.config.
    cr.execute(
        """
        ALTER TABLE res_company
            DROP COLUMN IF EXISTS engine_delai_matching_jours,
            DROP COLUMN IF EXISTS engine_delai_es_jours,
            DROP COLUMN IF EXISTS engine_delai_usinage_jours,
            DROP COLUMN IF EXISTS engine_delai_garantie_jours
        """
    )
    # delivery_weeks : mort depuis v3.12.34 (date de livraison saisie à la main).
    cr.execute(
        "ALTER TABLE engine_delay_config DROP COLUMN IF EXISTS delivery_weeks"
    )
