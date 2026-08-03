# -*- coding: utf-8 -*-
"""v19.0.38.161.0 (2026-06-08, Inc 2c) — Découplage poste ↔ emplacement.

Le poste (engine.workcenter) est une RESSOURCE (modèle MRP natif), pas un
emplacement. Le champ `engine.workcenter.location_id` est SUPPRIMÉ côté Python
(le décompose/reassemble du flux owner/WIP produit à l'Atelier / Stock par OWNER,
plus aux sous-zones de poste ; le transfert chariot qui lisait cette zone est
retiré au Lot 3a). Voir post-migrate pour l'archivage des sous-zones + DROP COLUMN.

Ce pre-migrate purge DÉFENSIVEMENT les VUES STALE en DB qui référenceraient encore
le champ `location_id` SUR LE MODÈLE engine.workcenter, pour éviter qu'une vue
résiduelle ne casse la validation combinée à l'upgrade (piège récurrent, cf
[[feedback_odoo19_drop_field_stale_view]]).

⚠ ATTENTION — `location_id` est un champ NATIF ULTRA-COURANT (stock.location,
stock.move, stock.quant, stock.picking.type…). On NE purge donc PAS toutes les
vues contenant « location_id » : on cible UNIQUEMENT les vues dont
`model = 'engine.workcenter'` (colonne ir_ui_view.model), portant le token.
Pur SQL idempotent, DELETE défensifs (suppriment 0 ligne si déjà absent).
"""
import logging

_logger = logging.getLogger(__name__)

MODULE = "octavize_check_engine"
TARGET_MODEL = "engine.workcenter"
TOKEN = "location_id"


def migrate(cr, version):
    like = "%" + TOKEN + "%"
    # Vues du modèle engine.workcenter (et SEULEMENT lui) portant `location_id` :
    # ce sont nos vues custom (form / search) devenues stale après suppression du
    # champ. Filtre par ir_ui_view.model = 'engine.workcenter' → aucun faux-match
    # sur le champ natif location_id d'un autre modèle. Double-borne via
    # ir_model_data (vues du module) par cohérence avec 38.159, mais le filtre
    # model='engine.workcenter' est ce qui rend la cible sûre.
    cr.execute(
        """
        SELECT v.id FROM ir_ui_view v
         WHERE v.model = %s
           AND v.arch_db::text LIKE %s
           AND v.id IN (
               SELECT res_id FROM ir_model_data
                WHERE module = %s AND model = 'ir.ui.view'
           )
        """,
        (TARGET_MODEL, like, MODULE),
    )
    ids = tuple(r[0] for r in cr.fetchall())
    if not ids:
        _logger.info(
            "[38.161] purge vues stale « %s » sur %s : 0 ligne(s).",
            TOKEN, TARGET_MODEL,
        )
        return
    # ir_model_data d'abord (référence générique res_id, pas de FK), puis la vue
    # (inherit_id ondelete=cascade gère les enfants stale éventuels). `-u` recrée
    # les vues propres (sans location_id) depuis le fichier views.
    cr.execute(
        "DELETE FROM ir_model_data WHERE model = 'ir.ui.view' AND res_id IN %s",
        (ids,),
    )
    cr.execute("DELETE FROM ir_ui_view WHERE id IN %s", (ids,))
    _logger.info(
        "[38.161] purge vues stale « %s » sur %s : %s vue(s) %s.",
        TOKEN, TARGET_MODEL, len(ids), list(ids),
    )
