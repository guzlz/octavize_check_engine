"""v19.0.38.10.0 (drop mrp — étape D, cluster workcenter) — bascule des postes
de travail mrp.workcenter → engine.workcenter (modèle propriétaire).

1. Libère les 6 xmlid de postes (workcenter_*) côté mrp.workcenter pour que le
   data file engine_mrp_data.xml les recrée en engine.workcenter (mêmes xmlid →
   tous les refs control_type_data / scan_step_data / dossier / dashboard
   résolvent sans changement).
2. NULL les colonnes FK re-pointées (mrp.workcenter → engine.workcenter) AVANT le
   rebuild du registre : sinon la recréation de la contrainte FK valide les
   anciennes valeurs (ids mrp.workcenter) contre la table engine_workcenter et
   plante. Ces liens postes (control.type / scan.step) sont de la config — le
   flux refurbish n'en dépend pas (CQ ouvert par xmlid control_type_valorisation,
   template matché par bom_id). Reconstruits en F si besoin.
"""

WORKCENTER_XMLIDS = (
    "workcenter_diagnostic_moteur",
    "workcenter_motor_sanding",
    "workcenter_usinage_moteur",
    "workcenter_rectification_moteur",
    "workcenter_montage_moteur",
    "workcenter_livraison",
)

# (table, colonne) des FK re-pointées mrp.workcenter -> engine.workcenter.
_REPOINTED_FK = (
    ("engine_control_type", "workcenter_id"),
    ("engine_state_history", "poste_id"),
    ("engine_scan_step", "target_workcenter_id"),
    ("engine_scan_step", "next_workcenter_id"),
)


def migrate(cr, version):
    # 1. Libère les xmlid mrp.workcenter (le data file les recrée en engine.workcenter).
    cr.execute(
        """
        DELETE FROM ir_model_data
         WHERE module = 'octavize_check_engine'
           AND model = 'mrp.workcenter'
           AND name IN %s
        """,
        (WORKCENTER_XMLIDS,),
    )
    # 2. NULL les FK re-pointées (évite l'échec de validation de la contrainte FK
    #    au passage mrp.workcenter -> engine.workcenter).
    for table, column in _REPOINTED_FK:
        cr.execute(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name = %s AND column_name = %s",
            (table, column),
        )
        if cr.fetchone():
            cr.execute('UPDATE "%s" SET "%s" = NULL' % (table, column))
