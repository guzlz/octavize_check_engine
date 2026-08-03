# -*- coding: utf-8 -*-
"""Post-migrate v19.0.38.68.0 — drop des champs de déclenchement configurables.

Le mapping étape→type de contrôle est désormais HARDCODÉ (règle métier fixe,
cf engine.control.type._code_for_operation). Les champs de config ajoutés en
v38.67.0 (trigger_step, trigger_subassembly) + les anciens flux (for_matching/
es/usinage/garantie) sont retirés du modèle → on droppe leurs colonnes.

Retour Augustin : « ça ne changera jamais, on hardcode » + la sémantique
"aucun coché = tous" était piégeuse. Zéro champ à paramétrer sur le type.
"""

import logging

_logger = logging.getLogger(__name__)

_DEAD_COLUMNS = (
    "trigger_step",
    "trigger_subassembly",
    "for_matching",
    "for_es",
    "for_usinage",
    "for_garantie",
)


def migrate(cr, version):
    for col in _DEAD_COLUMNS:
        cr.execute(
            'ALTER TABLE engine_control_type DROP COLUMN IF EXISTS "%s"' % col
        )
    _logger.info(
        "[v38.68.0] colonnes de déclenchement configurables droppées "
        "(mapping hardcodé) : %s.", ", ".join(_DEAD_COLUMNS),
    )
