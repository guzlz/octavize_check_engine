# v3.27.11.18 : test_engine_motor désactivé (modèle engine.motor supprimé,
# fusion → stock.lot). À refactorer post-stabilisation refacto.
# from . import test_engine_motor
from . import test_v3_3_planning_dates
from . import test_engine_control_v23
from . import test_engine_locations
from . import test_engine_constructibility
from . import test_engine_is_to_replace  # v19.0.36.33.0 S9 helper guard
from . import test_native_invariants  # v19.0.36.102.0 refonte Codex — garde-fous natifs
# v19.0.38.38.0 (Phase B — finir le drop mrp) : filet de verrouillage.
from . import test_zero_mrp_runtime
from . import test_refurbish_operation_gate
# v19.0.38.193.0 (Inc I) — test_chariot_transfer SUPPRIMÉ (modèle chariot-colis droppé).
from . import test_nogo_refurbish
# v19.0.38.39.0 — réécrit en engine.* (drop des asserts mrp.*).
from . import test_refactor_2026_models
# LOT G (v19.0.38.169.0) — tests d'acceptation des invariants cœur de la refonte
# (isolation owner, gate cascade sous-OF, garde-fou ES anti sur-facturation).
from . import test_acceptance_lot_g
# Retirés au drop mrp (Phase D) :
#   test_inter_wo_pickings           — fichier inexistant (pickings inter-WO abandonnés)
#   test_shopfloor_engine_integration — supprimé (méthodes mrp.workorder shopfloor disparues)
