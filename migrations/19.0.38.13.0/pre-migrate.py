"""v19.0.38.13.0 (drop mrp — correctif doublons workcenter) — purge des 6 postes
legacy engine.workcenter.

En 38.10.0 j'avais re-pointé data/engine_mrp_data.xml (6 postes mrp.workcenter)
vers engine.workcenter en gardant les xmlid. ERREUR : (1) ils étaient sur
company_id=base.main_company = Flat Experts SAS (company 1, HORS scope CHKEN) ;
(2) ils DOUBLONNAIENT les vrais postes refurbish CHKEN (DEM/SABL/RECT/ASSY, créés
lazy par res.company._get_engine_workcenter). engine_mrp_data.xml est retiré du
manifest ; cette migration purge les 6 doublons (records + resource + xmlid) après
avoir NULLé les FK qui les référencent. Les postes CHKEN refurbish restent la
seule source (lazy, configurables en UI pour le costing).
"""

_WC_XMLIDS = (
    "workcenter_diagnostic_moteur",
    "workcenter_motor_sanding",
    "workcenter_usinage_moteur",
    "workcenter_rectification_moteur",
    "workcenter_montage_moteur",
    "workcenter_livraison",
)
# FK pouvant référencer un engine.workcenter (NULL ceux pointant vers les 6 legacy).
_FK = (
    ("engine_control_type", "workcenter_id"),
    ("engine_scan_step", "target_workcenter_id"),
    ("engine_scan_step", "next_workcenter_id"),
    ("engine_state_history", "poste_id"),
    ("engine_bom_operation", "workcenter_id"),
    ("engine_refurbish_operation", "workcenter_id"),
    ("engine_usinage_process_config_line", "rectif_workcenter_id"),
)


def _col(cr, table, column):
    cr.execute(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name = %s AND column_name = %s",
        (table, column),
    )
    return bool(cr.fetchone())


def migrate(cr, version):
    cr.execute(
        "SELECT res_id FROM ir_model_data "
        "WHERE module = 'octavize_check_engine' AND model = 'engine.workcenter' "
        "AND name IN %s",
        (_WC_XMLIDS,),
    )
    ids = tuple(r[0] for r in cr.fetchall())
    if not ids:
        return
    for table, col in _FK:
        if _col(cr, table, col):
            cr.execute(
                'UPDATE "%s" SET "%s" = NULL WHERE "%s" IN %%s' % (table, col, col),
                (ids,),
            )
    cr.execute("SELECT resource_id FROM engine_workcenter WHERE id IN %s", (ids,))
    res_ids = tuple(r[0] for r in cr.fetchall() if r[0])
    cr.execute("DELETE FROM engine_workcenter WHERE id IN %s", (ids,))
    if res_ids:
        cr.execute("DELETE FROM resource_resource WHERE id IN %s", (res_ids,))
    cr.execute(
        "DELETE FROM ir_model_data "
        "WHERE module = 'octavize_check_engine' AND model = 'engine.workcenter' "
        "AND name IN %s",
        (_WC_XMLIDS,),
    )
