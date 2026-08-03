# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).
"""v19.0.33.0.8 (2026-05-25 nuit) — REFONTE : merge engine_verdict dans
engine_unified_status.

L'archi précédente exposait 2 fields sur stock.quant :
- `engine_verdict` (figé au CQ Valorisation) → keep / repair / replace
- `engine_unified_status` (compute dérivé) → new / keep / to_repair / repaired / to_replace / replaced

Décision Augustin nuit 25/05 : merger en 1 SEUL field `engine_unified_status`
qui combine tout. Le CQ Valorisation pose directement keep/to_repair/to_replace.
Le WO Rectif complète à 'repaired' au finish. Le scrap à 'replaced'.

DROP : field `engine_verdict` + sa colonne SQL (cf migration 19.0.33.0.8/post-migrate.py).
"""

from odoo import api, fields, models
from odoo.fields import Domain


VERDICT_PRIORITY = {"none": 0, False: 0, "keep": 1, "repair": 2, "replace": 3}


def _worst_verdict(verdicts):
    if not verdicts:
        return "none"
    return max(
        verdicts,
        key=lambda v: VERDICT_PRIORITY.get(v, 0),
    )


class StockQuant(models.Model):
    _inherit = "stock.quant"

    def _get_gather_domain(self, product_id, location_id, lot_id=None,
                           package_id=None, owner_id=None, strict=False):
        """v19.0.38.256.0 — réservation « stock société » via restrict_partner.

        Les moves de fourniture de zone (pièces neuves, supply_new_parts_to_zone)
        portent restrict_partner_id = partner de la SOCIÉTÉ pour cloisonner vs
        les pièces CLIENT présentes sous le même magasin (tampon CHARIOTS,
        child_of). Or le stock société a owner_id=False (sémantique Odoo :
        owner absent = stock de la société) → le domaine natif
        ('owner_id','=',partner_société) ne matchait JAMAIS → les pickings
        « Fournir la zone » restaient confirmed, jamais réservés (vécu E2E
        nuit 2026-06-10, 4 fournitures rectif à 0 réservé malgré stock plein).

        Quand l'owner demandé EST le partner de la société du contexte, on
        matche AUSSI owner vide. Un owner client (≠ partner société) garde le
        comportement natif strict — l'isolation client est préservée.
        """
        company_partner = self.env.company.partner_id
        if (
            not strict and owner_id and company_partner
            and owner_id.id == company_partner.id
        ):
            base = super()._get_gather_domain(
                product_id, location_id, lot_id=lot_id, package_id=package_id,
                owner_id=None, strict=strict,
            )
            return base & Domain("owner_id", "in", [False, owner_id.id])
        return super()._get_gather_domain(
            product_id, location_id, lot_id=lot_id, package_id=package_id,
            owner_id=owner_id, strict=strict,
        )

    # v19.0.33.0.131 (Augustin 2026-05-25) — exposés pour la vue "Détail
    # pièces" du dossier (copie conforme du chariot matching). Permet
    # d'afficher prix achat / coût rectif / coût total par quant directement
    # depuis le path stock.quant sans devoir passer par lot_id.<field>.
    engine_standard_price = fields.Float(
        related="product_id.standard_price",
        string="Prix achat",
        readonly=True,
    )
    engine_rectif_cost = fields.Float(
        related="lot_id.rectif_cost",
        string="Coût rectif",
        readonly=True,
    )
    engine_total_cost = fields.Float(
        related="lot_id.total_cost",
        string="Coût total pièce",
        readonly=True,
    )
    # v19.0.36.100.0 (Augustin 2026-05-31) — STATUT UNIFIÉ de la pièce.
    #
    # On supprime la notion de « verdict » (keep/repair/replace) exposée sur le
    # quant : il n'y a plus qu'UNE notion, le STATUT, lue de façon homogène
    # partout (chariot, dossier, stock) avec le vocabulaire cible repair_state.
    # Le verdict CQ n'est qu'une SAISIE qui alimente le statut.
    #
    # Source du statut, par ordre :
    #   1. Pièce sériée (a un lot) : lot.repair_state directement. Ce sont les
    #      grosses pièces (bloc / culasse / vilo) — les SEULES tracées par lot
    #      (décision Augustin 2026-05-31 : on ne suit par lot/SN que ce qui est
    #      grosse pièce ; les petites pièces vivent par quantité).
    #   2. Pièce always_replace de la BOM moteur → « à remplacer » d'office
    #      (hors CQ : elle est remplacée systématiquement).
    #   3. Petite pièce non sériée (par quantité) : statut dérivé du CQ Valo du
    #      dossier du chariot (1 ligne CQ = 1 exemplaire). Pire cas sur le badge ;
    #      quand les exemplaires ont des statuts mélangés, engine_piece_status_
    #      detail donne le décompte (« 11 à garder · 1 à remplacer ») — c'est ça
    #      le « tant à garder / tant à remplacer », sans pseudo-statut « mixte ».
    # Le SCRAP (au sablage, §34) lit la même source CQ via _engine_is_to_replace.
    engine_piece_status = fields.Selection(
        selection=[
            ("to_keep", "À garder"),
            ("to_repair", "À réparer"),
            ("repaired", "Réparé"),
            ("to_scrap", "À remplacer"),
        ],
        compute="_compute_engine_piece_status",
        string="Statut",
    )
    engine_piece_status_detail = fields.Char(
        compute="_compute_engine_piece_status",
        string="Détail",
        help="Décompte par statut quand une petite pièce non sériée en "
             "plusieurs exemplaires a des statuts différents "
             "(ex : « 11 à garder · 1 à remplacer »). Vide si uniforme.",
    )

    @api.depends("lot_id.repair_state", "package_id", "product_id", "quantity")
    def _compute_engine_piece_status(self):
        # Verdict CQ (saisie) → statut unifié.
        verdict_map = {"keep": "to_keep", "repair": "to_repair",
                       "replace": "to_scrap"}
        # repair_state du lot → statut PIÈCE. On suit le statut d'une pièce
        # UNIQUE, pas d'une opération : pas de « remplacé » (la vieille pièce
        # condamnée = « à remplacer » puis elle dégage au scrap au sablage ; la
        # pièce neuve qui la remplace est une AUTRE pièce). « Vers magasin »
        # (to_extract, ES) = pièce gardée → à garder.
        state_map = {
            "to_keep": "to_keep",
            "to_extract": "to_keep",
            "to_repair": "to_repair",
            "repaired": "repaired",
            "to_scrap": "to_scrap",
            "replaced": "to_scrap",
        }
        # Priorité pire-cas pour le badge d'une pièce non sériée à statuts
        # mélangés.
        prio = {"to_keep": 1, "to_repair": 2, "to_scrap": 3}
        label = {"to_keep": "à garder", "to_repair": "à réparer",
                 "to_scrap": "à remplacer"}
        session_cache = {}  # dossier_id -> {product_id: [verdict par ligne CQ]}
        ar_cache = {}       # dossier_id -> set(product_id always_replace)
        sablage_done_cache = {}  # dossier_id -> bool (sablage terminé = replace scrappés)
        for quant in self:
            quant.engine_piece_status_detail = False
            # 1. Pièce sériée : statut porté par le lot (1 unité = 1 statut).
            st = quant.lot_id.repair_state if quant.lot_id else False
            if st and st != "none":
                quant.engine_piece_status = state_map.get(st, False)
                continue
            # v19.0.38.160.0 (Lot 3b drop chariots) — le dossier d'une pièce NON
            # SÉRIÉE était dérivé du chariot porteur (package_id.dossier_id). Avec le
            # drop des chariots logiciels (isolation par owner natif), ce lien
            # n'existe plus : seules les pièces SÉRIÉES (grosses pièces bloc/culasse/
            # vilo) portent un statut (via lot.repair_state, branche 1 ci-dessus).
            # Le statut des petites pièces non sériées sera recâblé en Inc 4.
            dossier = (
                quant.lot_id.engine_dossier_id
                if quant.lot_id and quant.lot_id.engine_dossier_id else False
            )
            if not (dossier and quant.product_id):
                quant.engine_piece_status = False
                continue
            # 2. always_replace BOM → à remplacer d'office (hors CQ).
            if dossier.id not in ar_cache:
                ar_cache[dossier.id] = self._engine_always_replace_ids(dossier)
            if quant.product_id.id in ar_cache[dossier.id]:
                quant.engine_piece_status = "to_scrap"
                continue
            # 3. Petite pièce non sériée : décompte des verdicts CQ (1 ligne =
            # 1 exemplaire). Vide hors chariot dossier (ex : stock magasin).
            if dossier.id not in session_cache:
                session_cache[dossier.id] = self._engine_cq_verdict_map(dossier)
            verdicts = session_cache[dossier.id].get(quant.product_id.id) or []
            mapped = [verdict_map.get(v) for v in verdicts if v and v != "none"]
            mapped = [m for m in mapped if m]
            # v19.0.38.143.0 — Post-sablage, les exemplaires « à remplacer » ont
            # été mis au rebut (scrap_always_replace_parts). Ils ne sont donc PLUS
            # sur le chariot : le badge ne doit refléter QUE les pièces ENCORE
            # présentes (à garder / à réparer). Sans ce filtre, le verdict
            # historique « replace » faisait afficher « À remplacer » sur les
            # exemplaires GARDÉS restants (fausse alerte « pièce non scrappée »).
            if "to_scrap" in mapped:
                if dossier.id not in sablage_done_cache:
                    sablage_done_cache[dossier.id] = bool(self.env[
                        "engine.refurbish.operation"
                    ].sudo().search_count([
                        ("refurbish_order_id.dossier_id", "=", dossier.id),
                        ("operation_type", "=", "sablage"),
                        ("state", "=", "done"),
                    ]))
                if sablage_done_cache[dossier.id]:
                    mapped = [m for m in mapped if m != "to_scrap"]
            if not mapped:
                quant.engine_piece_status = False
                continue
            if len(set(mapped)) == 1:
                quant.engine_piece_status = mapped[0]
            else:
                # Statuts mélangés : badge = pire cas, détail = décompte.
                quant.engine_piece_status = max(
                    mapped, key=lambda m: prio.get(m, 0))
                counts = {}
                for m in mapped:
                    counts[m] = counts.get(m, 0) + 1
                order = ["to_scrap", "to_repair", "to_keep"]
                parts = ["%s %s" % (counts[k], label[k])
                         for k in order if counts.get(k)]
                quant.engine_piece_status_detail = " · ".join(parts)

    @api.model
    def _engine_always_replace_ids(self, dossier):
        """v19.0.36.100.0 — set des product_id always_replace de la BOM moteur
        du dossier (pièces remplacées systématiquement, scrappées au sablage).
        Vide si pas de moteur/BOM. Source unique réutilisée par le statut et le
        scrap (_engine_is_to_replace)."""
        lot = dossier.lot_id
        if not (lot and lot.motor_model_id):
            return set()
        company = dossier.company_id or self.env.company
        bom_map = self.env["engine.bom"]._bom_find(
            lot.motor_model_id, company_id=company.id)
        bom = bom_map.get(lot.motor_model_id) if isinstance(bom_map, dict) else False
        if not bom:
            return set()
        try:
            return set(bom._get_replaceable_lines().mapped("product_id.id"))
        except Exception:  # noqa: BLE001
            return set()

    @api.model
    def _engine_cq_verdict_map(self, dossier):
        """v19.0.36.101.1 — Construit {product_id: [verdict PAR PIÈCE]} depuis la
        session CQ Valorisation du dossier (verdict_on_lines=True).

        Le décompte est PAR PIÈCE physique, pas par ligne de contrôle. Une pièce
        peut porter plusieurs contrôles (ex : 1 AAC = 2 contrôles) ET un produit
        peut être en plusieurs exemplaires (ex : 12 guides soupape). On regroupe
        donc les lignes par (produit, piece_index) = 1 pièce, on prend le verdict
        PIRE-CAS de ses contrôles, puis on liste 1 verdict par pièce. Ainsi :
          - 12 guides (1 contrôle chacun) → 12 verdicts → décompte juste ;
          - 1 AAC (2 contrôles) → 1 seul verdict → pas de faux « 1 + 1 ».
        Vide si pas de session.
        """
        session = self.env["engine.control.session"].search([
            ("dossier_id", "=", dossier.id),
            ("control_type_id.verdict_on_lines", "=", True),
            ("state", "in", ("in_progress", "complete", "validated")),
        ], limit=1, order="validation_date desc, id desc")
        if not session:
            return {}
        vprio = {"keep": 1, "repair": 2, "replace": 3}
        # 1 entrée par pièce physique = (produit, piece_index).
        by_piece = {}
        for line in session.line_ids:
            if line.display_type or not line.product_id:
                continue
            key = (line.product_id.id, line.piece_index or 1)
            by_piece.setdefault(key, []).append(line.verdict)
        # Verdict pire-cas par pièce, puis regroupé par produit.
        by_product = {}
        for (pid, _idx), verdicts in by_piece.items():
            worst = max(
                (v for v in verdicts if v),
                key=lambda v: vprio.get(v, 0), default="none",
            )
            by_product.setdefault(pid, []).append(worst)
        return by_product


    def _engine_is_to_replace(self, exclude_always_replace=False):
        """v19.0.36.29.0 (S9) — Remplaçant non-stocké du filtre
        `engine_unified_status == 'to_replace'` pour le drop du champ.

        Retourne True si le quant est une pièce DÉMONTÉE du moteur avec
        verdict REPLACE (always_replace BOM OU session CQ verdict=replace),
        ENCORE physiquement présente (quantity > 0). Reproduit la logique du
        compute `_compute_engine_unified_status` (branche verdict=='replace'
        avec qty>0) sans dépendre du champ stocké.

        exclude_always_replace : si True, ignore les pièces always_replace de
        la BOM (cas GARANTIE — on ne scrap que les verdicts manuels CQ).
        """
        self.ensure_one()
        q = self
        # v19.0.38.160.0 (Lot 3b drop chariots) — le dossier d'un quant était
        # résolu via le chariot porteur (package_id.dossier_id) en priorité, sinon
        # via le lot. Les chariots logiciels sont droppés : seul subsiste le lien
        # par lot sérié (lot.engine_dossier_id). Les pièces NON sériées (joints/vis
        # always_replace posées après sablage) n'ont plus de rattachement dossier
        # via le chariot → la branche dédiée disparaît (elles n'ont ni lot ni
        # chariot, donc plus de dossier). Le scrap des stabilots reste piloté par
        # les grosses pièces sériées, conforme à la politique de traçabilité.
        dossier = q.lot_id.engine_dossier_id if q.lot_id else False
        if not (dossier and q.product_id) or q.quantity <= 0:
            return False

        # always_replace de la BOM moteur du dossier.
        ar_product_ids = set()
        lot = dossier.lot_id
        if lot and lot.motor_model_id:
            company = dossier.company_id or self.env.company
            bom_map = self.env["engine.bom"]._bom_find(
                lot.motor_model_id, company_id=company.id,
            )
            bom = bom_map.get(lot.motor_model_id) if isinstance(bom_map, dict) else False
            if bom:
                try:
                    ar_product_ids = set(
                        bom._get_replaceable_lines().mapped("product_id.id")
                    )
                except Exception:  # noqa: BLE001
                    ar_product_ids = set()

        # is_from_dismantling : pièce d'origine du moteur démonté (lot sérié du
        # dossier). Les pièces non sériées sont déjà exclues (dossier=False ci-dessus).
        if not (q.lot_id and q.lot_id.engine_dossier_id == dossier):
            return False

        # verdict REPLACE : always_replace BOM OU session CQ verdict=replace.
        if q.product_id.id in ar_product_ids:
            if exclude_always_replace:
                return False
            return True
        session = self.env["engine.control.session"].search([
            ("dossier_id", "=", dossier.id),
            ("control_type_id.verdict_on_lines", "=", True),
            ("state", "in", ("in_progress", "complete", "validated")),
        ], limit=1, order="validation_date desc, id desc")
        if not session:
            return False
        lines = session.line_ids.filtered(
            lambda l: l.product_id.id == q.product_id.id and not l.display_type
        )
        if not lines:
            return False
        return _worst_verdict(lines.mapped("verdict")) == "replace"
