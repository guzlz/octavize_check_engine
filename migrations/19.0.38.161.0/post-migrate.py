# -*- coding: utf-8 -*-
"""v19.0.38.161.0 (2026-06-08, Inc 2c) — Découplage poste ↔ emplacement (suite).

Le poste (engine.workcenter) est une RESSOURCE (modèle MRP natif), pas un
emplacement. Cette migration :

  (a) ARCHIVE les 4 sous-zones de poste sous l'Atelier (Diagnostique / Sablage /
      Rectification / Fabrication — anciennement créées par
      res.company._ensure_engine_workcenter_zone, supprimée). Elles deviennent
      des postes (ressources), plus des emplacements. Repérées PAR PROPRIÉTÉ
      (sous l'Atelier, usage='internal', nom canonique, société moteur) — id en
      dur 188-191 en SEUL repli, avec garde IF EXISTS. Archivage uniquement si
      AUCUNE référence bloquante (picking type src/dest, stock_rule, putaway
      rule, champ res.company emplacement) ne pointe la zone ; sinon NO-OP +
      warning (l'opérateur tranche).

  (b) DROP COLUMN IF EXISTS engine_workcenter.location_id (champ Python supprimé).

Idempotent, défensif (to_regclass / information_schema). Aucun crash si le
schéma a déjà été nettoyé.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

ZONE_NAMES = ("Diagnostique", "Sablage", "Rectification", "Fabrication")
# Repli id en dur (état DB vérifié 2026-06-08) — utilisé UNIQUEMENT si la
# détection par propriété ne retrouve pas une zone, et toujours sous garde
# d'existence + des mêmes vérifs de propriété/référence.
FALLBACK_ZONE_IDS = (188, 189, 190, 191)


def _table_exists(cr, table):
    cr.execute("SELECT to_regclass(%s)", ("public." + table,))
    return bool(cr.fetchone()[0])


def _column_exists(cr, table, column):
    cr.execute(
        """
        SELECT 1 FROM information_schema.columns
         WHERE table_name = %s AND column_name = %s
        """,
        (table, column),
    )
    return bool(cr.fetchone())


def _location_fk_columns(cr):
    """[(table, col)] de toutes les colonnes FK -> stock_location.id."""
    cr.execute(
        """
        SELECT tc.table_name, kcu.column_name
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON tc.constraint_name = kcu.constraint_name
        JOIN information_schema.constraint_column_usage ccu
          ON tc.constraint_name = ccu.constraint_name
        WHERE tc.constraint_type = 'FOREIGN KEY'
          AND ccu.table_name = 'stock_location'
          AND ccu.column_name = 'id'
        """
    )
    return cr.fetchall()


# Tables dont une référence vers une zone est BLOQUANTE pour l'archivage
# (config opérationnelle qui « consomme » la zone comme emplacement).
BLOCKING_TABLES = {
    "stock_picking_type",   # default_location_src_id / dest_id
    "stock_rule",           # location_src_id / location_dest_id
    "stock_putaway_rule",   # location_in_id / location_out_id
    "res_company",          # engine_location_* (pointeurs société)
}


def _blocking_refs(cr, fk_cols, loc_id):
    """Liste 'table.col=n' des références BLOQUANTES vers loc_id (>0)."""
    detail = []
    for table, col in fk_cols:
        if table not in BLOCKING_TABLES:
            continue
        if not _table_exists(cr, table) or not _column_exists(cr, table, col):
            continue
        cr.execute(
            'SELECT count(*) FROM "%s" WHERE "%s" = %%s' % (table, col),
            (loc_id,),
        )
        n = cr.fetchone()[0]
        if n:
            detail.append("%s.%s=%s" % (table, col, n))
    return detail


def _resolve_zone_ids(env):
    """Set des ids des 4 sous-zones de poste, par propriété (+ repli id dur).

    Propriété : usage='internal', nom ∈ ZONE_NAMES, société moteur, parent =
    l'Atelier de cette société. Repli FALLBACK_ZONE_IDS uniquement pour des ids
    EXISTANTS dont le nom correspond (garde-fou contre un id réaffecté).
    """
    Company = env["res.company"]
    Location = env["stock.location"].with_context(active_test=False)
    ids = set()

    engine_companies = Company.browse()
    if "engine_workshop_enabled" in Company._fields:
        engine_companies = Company.search([("engine_workshop_enabled", "=", True)])

    for company in engine_companies:
        atelier = company._get_engine_atelier_location()
        if not atelier:
            continue
        zones = Location.search([
            ("company_id", "=", company.id),
            ("usage", "=", "internal"),
            ("name", "in", list(ZONE_NAMES)),
            ("location_id", "=", atelier.id),
        ])
        ids.update(zones.ids)

    # Repli id en dur, sous garde d'existence + nom canonique.
    if not ids:
        fb = Location.search([
            ("id", "in", list(FALLBACK_ZONE_IDS)),
            ("name", "in", list(ZONE_NAMES)),
            ("usage", "=", "internal"),
        ])
        if fb:
            _logger.info(
                "[38.161] zones résolues par REPLI id en dur : %s.", fb.ids)
            ids.update(fb.ids)

    return ids


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    # ── (a) ARCHIVAGE des sous-zones de poste ──────────────────────────────
    zone_ids = _resolve_zone_ids(env)
    if not zone_ids:
        _logger.info("[38.161] Aucune sous-zone de poste à archiver (déjà nettoyé).")
    else:
        fk_cols = _location_fk_columns(cr)
        Location = env["stock.location"].with_context(active_test=False)
        archived, blocked = [], {}
        for zid in sorted(zone_ids):
            loc = Location.browse(zid)
            if not loc.exists():
                continue
            refs = _blocking_refs(cr, fk_cols, zid)
            if refs:
                blocked[zid] = refs
                _logger.warning(
                    "[38.161] Zone %s « %s » NON archivée — référence(s) "
                    "bloquante(s) : %s. À trancher manuellement.",
                    zid, loc.name, refs,
                )
                continue
            if loc.active:
                loc.sudo().write({"active": False})
            archived.append(zid)
        _logger.info(
            "[38.161] Sous-zones de poste archivées : %s -> %s.",
            len(archived), archived,
        )
        if blocked:
            _logger.warning(
                "[38.161] Sous-zones CONSERVÉES (référencées) : %s.", blocked)

    # ── (b) DROP COLUMN engine_workcenter.location_id ──────────────────────
    if _table_exists(cr, "engine_workcenter") and _column_exists(
        cr, "engine_workcenter", "location_id"
    ):
        cr.execute(
            'ALTER TABLE "engine_workcenter" DROP COLUMN IF EXISTS "location_id"'
        )
        _logger.info("[38.161] Colonne engine_workcenter.location_id supprimée.")
    else:
        _logger.info(
            "[38.161] Colonne engine_workcenter.location_id absente (déjà droppée)."
        )
