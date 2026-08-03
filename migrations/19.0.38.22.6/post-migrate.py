"""v19.0.38.22.6 — purge de la valeur d'opération morte « transfer ».

`operation_type='transfer'` était le vestige du pattern abandonné « transfert
inter-WO / le chariot se déplace vers le magasin » (chariot immobile désormais,
cf history_archi_v3_v35). Aucun code ne le consomme (ni button_finish, ni le
stock-flow, ni l'orchestrateur). La valeur est retirée de la sélection
(engine.bom.operation + engine.refurbish.operation) ; on supprime ici les
opérations résiduelles qui la portaient (idempotent) — sinon elles injecteraient
des étapes fantômes inertes dans les OF.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    for table in ("engine_bom_operation", "engine_refurbish_operation"):
        cr.execute(
            "DELETE FROM %s WHERE operation_type = 'transfer'" % table
        )
        if cr.rowcount:
            _logger.info(
                "[38.22.6] %s : %s op(s) « transfer » morte(s) supprimée(s).",
                table, cr.rowcount,
            )
