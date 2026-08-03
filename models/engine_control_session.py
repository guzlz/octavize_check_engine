# -*- coding: utf-8 -*-
# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).
"""Engine control sessions / lines / measures (v3.23).

v3.23 (2026-05-13) : refonte tableaux imbriqués + drop tolerance/category.
  - engine.control.line : drop category_id + tolerance_id (modèle dropé).
    Ajout related store subsection_id / section_id. input_type devient
    field stored copy depuis subsection (ou 'selection' pour catch-all).
    is_catchall flag pour les lignes catch-all auto.
  - engine.control.measure : drop tolerance_id (related). Ajout snapshots
    tolérance (6 fields keep/repair min/max + nominal + unit) figés à la
    création de session — audit historique propre.
  - engine.control.session._apply_business_effects_diag : agrégation SO
    lines par subsection.rectif_operation_id (au lieu de macro catégorie).
"""
import re

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


VERDICT_SELECTION = [
    ("none", "Non renseigne"),
    ("keep", "Garder"),
    ("repair", "Reparer"),
    ("replace", "Remplacer"),
]

_VERDICT_PRIORITY = {"none": 0, "keep": 1, "repair": 2, "replace": 3}


def _worst_verdict(verdicts):
    best = "none"
    best_p = -1
    for v in verdicts:
        p = _VERDICT_PRIORITY.get(v, 0)
        if p > best_p:
            best_p = p
            best = v
    return best


class EngineControlSession(models.Model):
    """Instance d'execution d'un template de controle pour un dossier/WO."""

    _name = "engine.control.session"
    _description = "Engine Control — Session"
    # v3.23-q13 : drop mail.thread + mail.activity.mixin → drop chatter
    # auto sur la form session (le user n'en a pas besoin).
    _order = "id desc"

    name = fields.Char(
        compute="_compute_name", store=True, readonly=False,
    )
    template_id = fields.Many2one(
        "engine.control.template",
        required=True,
        ondelete="restrict",
        index=True,
    )
    # v3.24-l-nonies (2026-05-15) : DROP template_version + template_code
    # (fields code/version supprimés sur engine.control.template).
    company_id = fields.Many2one(
        "res.company",
        related="template_id.company_id",
        store=True,
        index=True,
    )

    dossier_id = fields.Many2one("engine.dossier", ondelete="cascade", index=True)
    production_id = fields.Many2one("engine.refurbish.order", ondelete="set null")
    workorder_id = fields.Many2one("engine.refurbish.operation", ondelete="set null", index=True)
    # v19.0.30.0.12 (2026-05-21) : DROP legacy field `repair_order_id`. La
    # fonctionnalité repair.order est dropée depuis v3.23-t (cf
    # project_rectif_workorder_decision.md). Migration SQL pre-migrate
    # supprime la colonne si elle existe encore.
    picking_id = fields.Many2one("stock.picking", ondelete="set null")
    bom_id = fields.Many2one("engine.bom")
    motor_lot_id = fields.Many2one(
        "stock.lot", ondelete="restrict", string="Moteur",
    )
    is_preview = fields.Boolean(default=False, readonly=True, copy=False)
    # v19.0.38.160.0 (Lot 3b drop chariots) — champ package_id (« Chariot dossier »,
    # M2O stock.package) SUPPRIMÉ : pointeur chariot mort (jamais lu ni écrit).
    # v19.0.38.0.0 (INC-1 refonte reconditionnement parallèle) — liens vers le
    # sous-système engine.refurbish.* (flux atelier custom parallèle au mrp
    # legacy). Une session CQ « valorisation » peut être portée par une
    # engine.refurbish.operation (décomposition) au lieu d'un mrp.workorder.
    engine_refurbish_order_id = fields.Many2one(
        "engine.refurbish.order",
        string="OF reconditionnement",
        ondelete="set null",
        index=True,
    )
    engine_refurbish_operation_id = fields.Many2one(
        "engine.refurbish.operation",
        string="Opération reconditionnement",
        ondelete="set null",
        index=True,
    )
    # v3.23-z (2026-05-15) : phase Selection remplacée par M2O control_type_id
    # + control_type_code related store (utilisé en Python/XML pour brancher
    # comportement).
    control_type_id = fields.Many2one(
        "engine.control.type",
        string="Type de contrôle",
        related="template_id.control_type_id",
        store=True,
        readonly=True,
        index=True,
    )
    control_type_code = fields.Char(
        related="template_id.control_type_code",
        store=True,
        readonly=True,
        index=True,
    )
    # v3.24-r (2026-05-15) : related store pour driver l'affichage du bloc
    # "Décisions" (4 badges keep/repair/replace/pending) sur la form session
    # — masqué si verdict_on_lines=False (RT rectif / CQ final / garantie).
    control_type_verdict_on_lines = fields.Boolean(
        related="control_type_id.verdict_on_lines",
        store=True,
        readonly=True,
    )
    # v19.0.36.93.0 (Augustin 2026-05-31) — True quand cette session est un CQ
    # vilebrequin « 1ère partie » parké sur un WO non-rectif (phase valo) : la
    # VALIDATION y est interdite (elle se fait au poste de RECTIFICATION, §17 +
    # garde-fou action_validate). Le widget OWL masque le bouton « Valider »
    # dans ce cas → l'opérateur ne fait que SAISIR (auto-save) la 1ère partie.
    engine_validation_locked = fields.Boolean(
        compute="_compute_engine_validation_locked",
        string="Validation verrouillée (1ère partie vilo)",
    )

    @api.depends("control_type_id", "workorder_id.is_rectif_workorder")
    def _compute_engine_validation_locked(self):
        for s in self:
            s.engine_validation_locked = bool(
                s.control_type_id.code == "rectif_vilebrequin"
                and s.workorder_id
                and not s.workorder_id.is_rectif_workorder
            )

    state = fields.Selection(
        selection=[
            ("draft", "Brouillon"),
            ("in_progress", "En cours"),
            ("complete", "Complet"),
            ("validated", "Validée"),
            ("cancelled", "Annulé"),
        ],
        default="draft",
        required=True,
    )
    validator_id = fields.Many2one("res.users", string="Validé par", readonly=True)
    validation_date = fields.Datetime(string="Date de validation", readonly=True)

    line_ids = fields.One2many("engine.control.line", "session_id", string="Lignes")
    line_count = fields.Integer(compute="_compute_progress")
    line_complete_count = fields.Integer(compute="_compute_progress")
    progress = fields.Float(compute="_compute_progress", digits=(5, 2))
    # v3.23-o (2026-05-13) : drop session.final_verdict/final_score (verdict
    # est par pièce, pas par moteur). Remplacement par stats counts agrégés.
    line_count_keep = fields.Integer(compute="_compute_progress")
    line_count_repair = fields.Integer(compute="_compute_progress")
    line_count_replace = fields.Integer(compute="_compute_progress")
    line_count_pending = fields.Integer(compute="_compute_progress")

    # v3.23-h : structure imbriquée pour rendu "tableaux empilés" dans la
    # form session. Computed M2M des sections actives (qui ont au moins 1
    # ligne dans cette session) + même pour subsections. Permet d'itérer
    # dans le XML avec un widget list group-by visuel.
    active_section_ids = fields.Many2many(
        "engine.control.template.section",
        compute="_compute_active_structure",
        string="Tableaux (sections actives)",
    )
    active_subsection_ids = fields.Many2many(
        "engine.control.template.subsection",
        compute="_compute_active_structure",
        string="Sous-tableaux actifs",
    )

    @api.depends("line_ids", "line_ids.section_id", "line_ids.subsection_id")
    def _compute_active_structure(self):
        for s in self:
            s.active_section_ids = s.line_ids.section_id
            s.active_subsection_ids = s.line_ids.subsection_id

    @api.depends("template_id", "dossier_id", "motor_lot_id")
    def _compute_name(self):
        # v3.24-l-nonies (2026-05-15) : drop template.code + template_version
        # (fields supprimés). Préfixe désormais via template.name.
        for s in self:
            tpl = s.template_id.name or _("CTL")
            dos = s.dossier_id.name or _("DOSSIER")
            lot = s.motor_lot_id.name or "?"
            s.name = f"{tpl} — {dos} — {lot}"

    @api.depends(
        "line_ids", "line_ids.is_complete", "line_ids.display_type",
        "line_ids.verdict",
    )
    def _compute_progress(self):
        for s in self:
            real_lines = s.line_ids.filtered(lambda l: not l.display_type)
            total = len(real_lines)
            done = sum(1 for l in real_lines if l.is_complete)
            s.line_count = total
            s.line_complete_count = done
            s.progress = (100.0 * done / total) if total else 0.0
            s.line_count_keep = sum(1 for l in real_lines if l.verdict == "keep")
            s.line_count_repair = sum(1 for l in real_lines if l.verdict == "repair")
            s.line_count_replace = sum(1 for l in real_lines if l.verdict == "replace")
            s.line_count_pending = sum(
                1 for l in real_lines if l.verdict in (False, "none")
            )

    def action_start(self):
        for s in self:
            if s.state == "draft":
                s.state = "in_progress"

    def action_mark_complete(self):
        # v3.24-t (2026-05-15) : filtre via required_min > 0 (drop bool required).
        for s in self:
            incomplete = s.line_ids.filtered(
                lambda l: not l.display_type and not l.is_complete
                and (l.required_min or 0) > 0
            )
            if incomplete:
                raise UserError(_(
                    "%(n)s ligne(s) requises non saisies.",
                    n=len(incomplete),
                ))
            s.state = "complete"

    def action_check_required_lines(self):
        """Public — retourne la liste des IDs des lignes requises mais non saisies.

        v19.0.31.0.19 (2026-05-22) : utilisé par le composant OWL
        EngineControlSessionStructure pour highlight les lignes manquantes
        en rouge AVANT de tenter la validation finale via action_validate.

        Le check applique le même filtre que action_validate (parité
        complète) : ligne réelle (pas display_type), is_complete=False,
        required_min > 0.

        Retour : {"incomplete_line_ids": [int, ...]}
        Liste vide si tout est OK.
        """
        self.ensure_one()
        incomplete = self.line_ids.filtered(
            lambda l: not l.display_type and not l.is_complete
            and (l.required_min or 0) > 0
        )
        return {"incomplete_line_ids": incomplete.ids}

    def action_validate(self):
        """Valide la session.

        v3.23 : phase=diagnostic → agrégation SO lines par
        subsection.rectif_operation_id (au lieu de macro catégorie).

        v19.0.36.102.0 — si la validation crée la session CQ vilebrequin
        « 1ère partie » (verdict réparer sur le vilo), on retourne une action
        fenêtre MODALE pour la saisir en POPUP (remplace l'onglet inline).
        """
        vilo_popup_session = self.env["engine.control.session"]
        for s in self:
            if s.is_preview:
                raise UserError(_(
                    "Cette session est un aperçu du modèle."
                ))
            if s.state in ("validated", "cancelled"):
                continue
            # v19.0.36.91.0 (Augustin 2026-05-31) — Le CQ vilebrequin se
            # complète en 2 temps : 1ère partie en VALORISATION (saisie
            # partielle, NON validée), complétion + validation au poste de
            # RECTIFICATION uniquement (§17). On bloque donc la validation tant
            # que la session est parkée sur un WO qui n'est pas un poste rectif.
            # C'est le SEUL blocage voulu (cf correction Augustin 2026-05-31).
            if (s.control_type_id.code == "rectif_vilebrequin"
                    and s.workorder_id
                    and not s.workorder_id.is_rectif_workorder):
                raise UserError(_(
                    "Le contrôle vilebrequin se valide uniquement au poste de "
                    "rectification. En valorisation, saisis la 1ère partie puis "
                    "« Enregistre » — la validation se fera à la rectif du "
                    "vilebrequin."
                ))
            # v3.24-t (2026-05-15) : filtre via required_min > 0.
            incomplete = s.line_ids.filtered(
                lambda l: not l.display_type and not l.is_complete
                and (l.required_min or 0) > 0
            )
            if incomplete:
                raise UserError(_(
                    "Impossible de valider : %(n)s ligne(s) requises non saisies.",
                    n=len(incomplete),
                ))
            s.state = "validated"
            s.validator_id = self.env.user.id
            s.validation_date = fields.Datetime.now()
            # v3.24-h (2026-05-15) : bascule du hardcode `valorisation` vers
            # le toggle `verdict_on_lines` du type. Tout type avec verdict
            # produits sur les lignes déclenche : ajout SO lines (sections
            # Remplacement + Réparation) ET cancel des WO Rectif des
            # produits verdict=keep.
            if s.control_type_id.verdict_on_lines:
                try:
                    s._apply_business_effects_diag()
                except (UserError, ValidationError):
                    # v19.0.38.166.0 (A1) — Les erreurs métier user-facing
                    # (ex. forfait ES non calculable, BOM moteur manquante)
                    # DOIVENT remonter à l'utilisateur et ABORTER la
                    # validation, sinon le devis ES part sur-facturé en
                    # silence. On ne swallow QUE les erreurs techniques
                    # inattendues ci-dessous.
                    raise
                except Exception:  # noqa: BLE001
                    import logging
                    logging.getLogger(__name__).exception(
                        "v3.24-h: échec _apply_business_effects_diag sur session %s",
                        s.display_name,
                    )
                # v19.0.30.0.12 (2026-05-21) : drop _cancel_rectif_workorders_for_keep
                # (redondant avec action_cancel_if_empty post-dispatch — un WO
                # Rectif sans pièce à rectifier = verdict consolidé keep).
                # v3.25-ii (2026-05-16) : crée 1 stock.lot par pièce keep/repair/
                # replace pour traçabilité et impression code-barres ZPL. Le SN
                # est généré via les sequences existantes (engine.bloc.barcode,
                # engine.culasse.barcode, ...) selon la catégorie produit.
                try:
                    s._create_serial_lots_for_diag_parts()
                except Exception:  # noqa: BLE001
                    import logging
                    logging.getLogger(__name__).exception(
                        "v3.25-ii: échec _create_serial_lots_for_diag_parts "
                        "sur session %s", s.display_name,
                    )
                # v19.0.31.0.0 (2026-05-21) : dispatch des verdicts=repair
                # vers les mrp.workorder Rectif du dossier (anciennement
                # engine.rectif.operation). Doit tourner APRÈS
                # _create_serial_lots_for_diag_parts (qui pose
                # repair_state='to_repair' sur les lots). Cf plan
                # serene-forging-metcalfe.md Phase B.
                try:
                    # v19.0.38.3.0 (INC-2c) — flux refurbish (engine.refurbish.order)
                    # : dispatch sur les opérations rectif custom au lieu des WO
                    # mrp. Détecté par engine_refurbish_order_id sur la session.
                    if s.engine_refurbish_order_id:
                        s.engine_refurbish_order_id._engine_dispatch_repair_verdicts()
                    else:
                        s._dispatch_repair_verdicts_to_workorders()
                except Exception:  # noqa: BLE001
                    import logging
                    logging.getLogger(__name__).exception(
                        "dispatch verdicts repair échec sur session %s",
                        s.display_name,
                    )
            # v3.25-a (2026-05-15) : déclenche la génération auto du rapport
            # CQ (engine.document.template avec trigger_event=
            # control_session_validated). Le PDF est rangé dans le folder
            # Documents du dossier moteur parent via savepoint isolé —
            # n'abortera pas la validation si rendu échoue.
            Generator = s.env.get("engine.document.generator")
            if Generator is not None:
                Generator.sudo().trigger("control_session_validated", s)

            # v19.0.29.0.42 (2026-05-19) : auto-close du WO lié à la validation.
            # Remplace le bouton manuel "Confirmer démontage" (dropé sur MO) :
            # valider le contrôle = finir le WO. S'applique à tous les types CQ
            # ayant require_validated_to_finish_wo (Valorisation, Sablage, Rectif
            # Vilo/Culasse/Bloc, CQ Final).
            wo = s.workorder_id
            if wo and wo.state in ("ready", "progress"):
                # v19.0.36.91.0 (Augustin 2026-05-31) — Workflow vilebrequin
                # CORRIGÉ. Si CQ Valo + verdict 'rectifier' sur ≥1 pièce
                # vilebrequin : on CRÉE la session CQ vilebrequin « 1ère partie »
                # (affichée via l'onglet inline dédié de l'OF, saisie partielle
                # par l'opérateur valo). Mais on NE bloque PAS la fin du WO
                # Démontage et on N'OUVRE PAS d'action plein écran (§17 + gate
                # engine_require_qc_to_finish qui ignore cette session hors
                # poste rectif). La validation du CQ vilo se fait en rectif.
                vilo_fp = s._engine_maybe_create_vilo_first_part_session(wo)
                if vilo_fp:
                    vilo_popup_session = vilo_fp
                try:
                    if wo.state == "ready":
                        wo.button_start()
                    wo.button_finish()
                except Exception:  # noqa: BLE001
                    import logging
                    logging.getLogger(__name__).exception(
                        "v42: button_finish WO %s échoué (session %s)",
                        wo.id, s.display_name,
                    )
            # v19.0.38.3.0 (INC-2c) → v19.0.38.96.0 (Augustin) — flux refurbish :
            # valider un CQ imbriqué dans un OF TERMINE l'opération à laquelle il
            # est lié, QUEL QUE SOIT son type (démontage, sablage, rectif,
            # fabrication). Avant : restreint à `decompose` → le CQ post-sablage
            # (et rectif/final) ne clôturait pas l'opération, l'opérateur devait
            # cliquer « Terminer » à la main. Règle uniforme : 1 CQ validé ⇒ son
            # opération est terminée (button_finish applique les effets métier par
            # type + arrête le chrono ; son propre gate « CQ validé » est déjà
            # satisfait puisque s.state vient de passer à 'validated').
            ref_op = s.engine_refurbish_operation_id
            if ref_op and ref_op.state == "progress":
                try:
                    ref_op.button_finish()
                except Exception:  # noqa: BLE001
                    import logging
                    logging.getLogger(__name__).exception(
                        "v38.96: button_finish op %s (type %s) échec (session %s)",
                        ref_op.id, ref_op.operation_type, s.display_name,
                    )
            # Transition dossier.state → attente_client pour la phase
            # diagnostic/valorisation uniquement (cf legacy
            # mrp_production.action_confirm_disassembly).
            if s.control_type_id.verdict_on_lines and s.dossier_id:
                if s.dossier_id.state not in (
                    "attente_client", "livre", "archive", "refuse",
                ):
                    s.dossier_id.write({"state": "attente_client"})

        if vilo_popup_session:
            return vilo_popup_session._engine_vilo_first_part_dialog_action()
        return True

    def _engine_vilo_first_part_dialog_action(self):
        """v19.0.36.102.0 — Action fenêtre MODALE (target=new) pour saisir le
        CQ vilebrequin « 1ère partie » en POPUP (saisie pré-rectif libre,
        auto-enregistrée ; bouton Fermer ; validation au poste rectif). Ouverte
        automatiquement à la validation du CQ Valo, ET par le bouton de
        ré-ouverture sur l'OF (si l'opérateur a fermé la popup)."""
        self.ensure_one()
        view = self.env.ref(
            "octavize_check_engine."
            "view_engine_control_session_vilo_first_part_dialog")
        return {
            "type": "ir.actions.act_window",
            "name": _("Vilebrequin — 1ère partie (valorisation)"),
            "res_model": "engine.control.session",
            "res_id": self.id,
            "view_mode": "form",
            "views": [(view.id, "form")],
            "target": "new",
        }

    def _engine_maybe_create_vilo_first_part_session(self, wo_valo):
        """v19.0.36.91.0 — Si CQ Valo validé avec verdict 'rectifier' sur au
        moins une pièce VILEBREQUIN, CRÉE (si absente) la session CQ Rectif
        Vilebrequin « 1ère partie » (mesures pré-rectif) et la retourne. Ne
        bloque PAS la fin du WO Démontage et N'OUVRE PAS d'action plein écran :
        la session s'affiche via l'onglet inline dédié de l'OF
        (engine_control_session_vilo_first_part_id) où l'opérateur valo saisit
        la 1ère partie. Complétion + validation au poste de RECTIFICATION
        uniquement. cf §17 MATCHING / §14ter ES / B3 + correction Augustin
        2026-05-31.

        REFONTE multi-OF (le trigger v35 était cassé, jamais exercé E2E) :
        - Le déclencheur n'est PLUS « un WO Rectif Vilo avec repair_lot_ids
          existe sur la MO ». En archi multi-OF ce WO est créé bien plus tard
          (au Go client, par le wizard launch) → il n'existe pas encore à la
          validation du CQ Valo. Le vrai signal métier = « une pièce
          vilebrequin a reçu verdict réparer », lisible sur le lot
          (repair_state='to_repair' + product.engine_rectif_mode=
          'vilebrequin', posé par _create_serial_lots_for_diag_parts juste
          avant).
        - L'ancien code créait la session « nue » (control_type_id sans
          template_id) ; or control_type_id est related sur template_id →
          session sans template ni lignes. On résout désormais le template de
          la VARIANTE vilo (V1/V2/.../AUTRES) via le produit du lot et on
          peuple la structure (réutilise le builder rectif).

        Returns: engine.control.session (créée/existante) ou False.
        """
        self.ensure_one()
        if self.control_type_id.code != "valorisation":
            return False
        dossier = self.dossier_id
        # v19.0.38.256.0 — fallback = carrier (pas le dernier sous-OF, id desc).
        production = self.production_id or (
            dossier._engine_carrier_ofs()[:1] if dossier else False
        )
        if not dossier or not production:
            return False
        # Pièce(s) vilebrequin avec verdict=repair (lot to_repair). Le mode
        # 'vilebrequin' est porté par le produit vilo lui-même (variante nue).
        vilo_lot = self.env["stock.lot"].search([
            ("engine_dossier_id", "=", dossier.id),
            ("repair_state", "=", "to_repair"),
            ("product_id.engine_rectif_mode", "=", "vilebrequin"),
        ], limit=1)
        if not vilo_lot:
            return False
        ctype = self.env.ref(
            "octavize_check_engine.control_type_rectif_vilebrequin",
            raise_if_not_found=False,
        )
        if not ctype:
            return False
        # Template de la variante vilo (product_id = variante Vilebrequin
        # Porsche, cf _match_for_rectif_workorder niveau 1.5). Fallback :
        # template universel (sans product_id) du même type de contrôle.
        Template = self.env["engine.control.template"]
        vilo_tpl = Template.search([
            ("state", "=", "active"),
            ("control_type_id", "=", ctype.id),
            ("product_id", "=", vilo_lot.product_id.id),
        ], order="id desc", limit=1) or Template.search([
            ("state", "=", "active"),
            ("control_type_id", "=", ctype.id),
            ("product_id", "=", False),
        ], order="id desc", limit=1)
        if not vilo_tpl:
            return False
        # Idempotent : rouvre la session vilo existante (même template + WO
        # Valo, non validée) au lieu d'en recréer une.
        Session = self.env["engine.control.session"]
        new_session = Session.search([
            ("template_id", "=", vilo_tpl.id),
            ("workorder_id", "=", wo_valo.id),
            ("is_preview", "=", False),
            ("state", "in", ("draft", "in_progress", "complete")),
        ], limit=1)
        if not new_session:
            new_session = Session.create({
                "template_id": vilo_tpl.id,
                "workorder_id": wo_valo.id,
                "dossier_id": dossier.id,
                "production_id": production.id,
                "motor_lot_id": dossier.lot_id.id if dossier.lot_id else False,
                "state": "in_progress",
            })
            # Peuple la structure du template vilo, keyed sur le lot vilo
            # (pièce nue, pas de cascade BOM moteur).
            vilo_tpl._create_session_lines_for_rectif_workorder(
                new_session, wo_valo, primary_lot=vilo_lot,
            )
        return new_session

    def _apply_business_effects_diag(self):
        """v3.24-o (2026-05-15) — agrégation SO lines en 2 sections SIMPLIFIÉE.

        Verdict consolidé par produit = pire-cas des verdicts de toutes les
        lignes contrôlant ce produit (visuel + métrologie + GO/NO-GO).

        Pour chaque produit verdict=replace :
          → 1 SO line avec la MÊME ref produit que la pièce contrôlée
            (qty=1), groupées dans une section "Remplacement".

        Pour chaque produit verdict=repair :
          → 1 SO line avec le service UNIQUE configuré sur le type de
            contrôle de cette session (engine.control.type.
            repair_service_product_id, typiquement "Rectification"), qty=1,
            name = "Rectification {nom de la pièce}". Groupées dans une
            section "Réparation".
          → Pas de mapping bloc/culasse/vilo : 1 produit unique pour TOUTES
            les pièces, la description identifie la pièce. Plus simple sur
            le devis, pas de mapping fragile.

        Si le type de contrôle n'a pas repair_service_product_id renseigné,
        les produits verdict=repair sont silencieusement skippés (le user
        peut configurer le service plus tard et revalider).
        """
        self.ensure_one()
        dossier = self.dossier_id
        if not dossier:
            return
        so = dossier.sale_order_ids.filtered(
            lambda o: o.state not in ("cancel",)
        )[:1]
        if not so:
            so = dossier.sale_order_ids[:1]
        if not so:
            return

        # Consolide verdicts par produit.
        by_product = {}
        for line in self.line_ids:
            if line.display_type or not line.product_id:
                continue
            entry = by_product.setdefault(line.product_id.id, {
                "product": line.product_id,
                "verdicts": [],
            })
            entry["verdicts"].append(line.verdict)

        replace_products = []
        repair_products = []
        for entry in by_product.values():
            consolidated = _worst_verdict(entry["verdicts"])
            if consolidated == "replace":
                replace_products.append(entry["product"])
            elif consolidated == "repair":
                repair_products.append(entry["product"])

        # v19.0.36.19.0 (ES-D1, décision Augustin A1) — sur un dossier ES, les
        # pièces prises en charge par CHKEN dans le forfait Échange Standard
        # (bom_line.included_in_es=True, ex culasses M97.01) ne remontent PAS au
        # devis client même si verdict=replace. Seules les pièces décochées
        # (Bloc / Vilo / autres) remontent. Miroir du pattern MATCHING
        # included_in_matching.
        if dossier.type_OF == "ES" and replace_products:
            included_es_product_ids = self._es_included_product_ids(dossier)
            if included_es_product_ids:
                replace_products = [
                    p for p in replace_products
                    if p.id not in included_es_product_ids
                ]

        if not replace_products and not repair_products:
            return

        SOLine = self.env["sale.order.line"]
        created_lines = self.env["sale.order.line"]
        max_seq = max(so.order_line.mapped("sequence") or [0]) + 10

        # v28.0.13 (2026-05-16) : on garde la référence du produit stockable
        # (pour les analyses de vente + facture lisible) mais on tagge la
        # ligne avec is_engine_replacement=True qui désactive le procurement
        # côté sale.order.line._action_launch_stock_rule. Pas de picking
        # sortant créé : les pièces sont consommées en interne par le WO
        # Fabrication via le chariot matching.
        if replace_products:
            section = SOLine.create({
                "order_id": so.id,
                "display_type": "line_section",
                "name": _("Remplacement"),
                "sequence": max_seq,
            })
            created_lines |= section
            max_seq += 1
            for product in replace_products:
                line = SOLine.create({
                    "order_id": so.id,
                    "product_id": product.id,
                    "product_uom_qty": 1.0,
                    "sequence": max_seq,
                    "is_engine_replacement": True,
                })
                created_lines |= line
                max_seq += 1

        repair_service = self.control_type_id.repair_service_product_id
        if repair_products and repair_service:
            section = SOLine.create({
                "order_id": so.id,
                "display_type": "line_section",
                "name": _("Réparation"),
                "sequence": max_seq,
            })
            created_lines |= section
            max_seq += 1
            for product in repair_products:
                line = SOLine.create({
                    "order_id": so.id,
                    "product_id": repair_service.id,
                    "name": _("Rectification %(name)s",
                              name=product.display_name),
                    "product_uom_qty": 1.0,
                    "sequence": max_seq,
                })
                created_lines |= line
                max_seq += 1

        if created_lines:
            so.message_post(body=_(
                "Session de contrôle %(name)s validée : %(replace)s pièce(s) "
                "à remplacer + %(repair)s pièce(s) à rectifier ajoutées au "
                "devis.",
                name=self.display_name,
                replace=len(replace_products),
                repair=len(repair_products) if repair_service else 0,
            ))
            # v19.0.33.0.158 (Augustin 2026-05-26) — activité commerciale.
            # Quand les lignes post-valorisation sont ajoutées au devis sur
            # MATCHING / ES / GARANTIE, le vendeur du dossier doit revoir
            # le devis et le renvoyer au client (acceptation pre-OF). Sur
            # USINAGE pas de matrice diagnostic → pas d'activité.
            if dossier.type_OF in ("MATCHING", "ES", "GARANTIE"):
                self._schedule_vendor_activity_post_valo(so)

    def _es_included_product_ids(self, dossier):
        """v19.0.36.19.0 (ES-D1) — IDs des produits couverts par le forfait ES
        (bom_line.included_in_es=True) dans la BOM moteur du dossier, BOM
        explosée (traverse les phantom). Retourne un set d'IDs product.product.

        Sert à exclure ces pièces de la remontée devis verdict=replace en ES.

        v19.0.38.166.0 (A1) — CHEMIN D'APPEL : appelée UNIQUEMENT depuis
        _apply_business_effects_diag (validation CQ), et seulement quand
        dossier.type_OF == "ES" ET qu'il y a des pièces verdict=replace. Il
        n'existe AUCUN compute d'affichage qui la lit (grep vérifié). On peut
        donc lever ici sans risquer de planter un écran.

        ANTI SUR-FACTURATION : si le modèle moteur ou la BOM racine manque, on
        ne peut PAS savoir quelles pièces sont incluses au forfait ES → l'ancien
        comportement (return set()) faisait remonter TOUTES les pièces au devis
        = sur-facturation silencieuse. On lève désormais une ValidationError
        claire pour novice, qui aborte la validation (cf re-raise ciblé dans
        action_validate). L'explosion technique impossible reste défensive
        (set vide loggé) : c'est un cas dégradé rare, pas un trou de facturation
        prévisible comme le modèle/BOM manquant.
        """
        self.ensure_one()
        Bom = self.env["engine.bom"]
        motor_serie = dossier.motor_serie_id
        motor_model = dossier.motor_model_id
        root_bom = False
        if motor_model:
            bom_map = Bom._bom_find(motor_model)
            root_bom = (
                bom_map.get(motor_model) if isinstance(bom_map, dict) else bom_map
            )
        if not root_bom and motor_serie and hasattr(Bom, "_get_motor_root_bom"):
            try:
                root_bom = Bom._get_motor_root_bom(motor_serie)
            except Exception:  # noqa: BLE001
                root_bom = False
        if not root_bom or not motor_model:
            raise ValidationError(_(
                "Impossible de calculer les pièces incluses au forfait Échange "
                "Standard : le modèle moteur du dossier est manquant ou sa "
                "nomenclature est introuvable.\n\n"
                "Renseignez le modèle moteur (et vérifiez qu'il possède bien une "
                "nomenclature) sur le dossier avant de valider le contrôle, "
                "sinon toutes les pièces seraient facturées au client par erreur."
            ))
        included = set()
        try:
            _boms, lines = root_bom.explode(motor_model, 1.0)
        except Exception:  # noqa: BLE001
            import logging
            logging.getLogger(__name__).exception(
                "[ES-D1] explode BOM moteur a échoué (dossier %s)", dossier.id)
            return set()
        for line, _vals in lines:
            if getattr(line, "included_in_es", False) and line.product_id:
                included.add(line.product_id.id)
        return included

    def _schedule_vendor_activity_post_valo(self, sale_order):
        """v19.0.33.0.158 (Augustin 2026-05-26) — Quand des lignes post-
        valorisation sont ajoutées au devis (MATCHING/ES/GARANTIE), créer
        une activité sur le SO pour le vendeur du dossier : il doit
        vérifier le devis et le renvoyer au client.

        Idempotent : skip si une activité avec le même summary est déjà
        ouverte sur ce SO (évite les doublons si la session est revalidée).
        """
        self.ensure_one()
        if not sale_order:
            return
        # Vendeur du SO (sale.order.user_id) en priorité, fallback
        # responsable commercial du dossier (engine.dossier.user_id).
        vendor = sale_order.user_id or (
            sale_order.dossier_id.user_id if sale_order.dossier_id else False
        )
        if not vendor:
            return
        summary = _("Vérifier le devis/commande et renvoyer au client")
        Activity = self.env["mail.activity"]
        # Skip si activité déjà ouverte avec ce summary sur ce SO
        existing = Activity.search([
            ("res_model", "=", "sale.order"),
            ("res_id", "=", sale_order.id),
            ("summary", "=", summary),
        ], limit=1)
        if existing:
            return
        todo_type = self.env.ref(
            "mail.mail_activity_data_todo", raise_if_not_found=False,
        )
        sale_model = self.env["ir.model"]._get_id("sale.order")
        Activity.create({
            "res_model_id": sale_model,
            "res_id": sale_order.id,
            "activity_type_id": todo_type.id if todo_type else False,
            "summary": summary,
            "note": _(
                "Les lignes post-valorisation (remplacement / réparation) "
                "viennent d'être ajoutées au devis suite à la validation "
                "du contrôle qualité Valorisation. Relis-le puis renvoie-le "
                "au client pour accord."
            ),
            "user_id": vendor.id,
            "date_deadline": fields.Date.today(),
        })

    # v19.0.30.0.12 (2026-05-21) : DROP de _cancel_rectif_workorders_for_keep.
    # Consolidation double-cancel : un WO Rectif sans pièce à rectifier dans
    # son kit a forcément un verdict consolidé == keep — l'auto-cancel post-
    # dispatch (`engine.rectif.operation.action_cancel_if_empty`, déclenché
    # depuis `_dispatch_repair_verdicts_to_rectif_operations`) suffit donc à
    # couvrir tous les cas. La méthode verdict-driven présentait en plus un
    # angle mort sur les WO Rectif portant un produit racine (kit) jamais
    # contrôlé directement, alors que le dispatch empty-lot-driven est
    # invariant kit/feuille.

    def _create_serial_lots_for_diag_parts(self):
        """v28.0.8 (2026-05-16) — update repair_state des stock.lot existants
        selon le verdict consolidé du contrôle Démontage/Valorisation.

        Refonte : les lots SONT déjà créés à l'unbuild (cf
        mrp.unbuild._engine_create_lots_for_dossier — 1 lot par produit
        avec repair_state='none' par défaut). Cette méthode fait juste la
        mise à jour de repair_state selon le verdict consolidé pire-cas
        (keep → to_keep, repair → to_repair, replace → replaced).

        Les pièces always_replace de la BOM sont mises à to_scrap (jetées
        au sablage).

        Idempotent. Restreint au flux MATCHING.
        """
        self.ensure_one()
        dossier = self.dossier_id
        # v19.0.37.33.0 : étendu à GARANTIE (carrier identique à MATCHING :
        # même moteur démonté/remonté, WO Rectif portés par le carrier).
        # ES-as-carrier skippe le rectif (livraison depuis stock) → non visé.
        if not dossier or dossier.type_OF not in ("MATCHING", "GARANTIE"):
            return

        # Verdict consolidé par produit (worst-case). On garde aussi les
        # lignes contributrices par produit pour bâtir le snapshot d'audit
        # (v19.0.38.170.0 — traçabilité verdict par pièce).
        by_product = {}
        lines_by_product = {}
        for line in self.line_ids:
            if line.display_type or not line.product_id:
                continue
            by_product.setdefault(line.product_id.id, []).append(line.verdict)
            lines_by_product.setdefault(
                line.product_id.id, self.env["engine.control.line"]
            )
            lines_by_product[line.product_id.id] |= line

        verdict_to_state = {
            "keep": "to_keep",
            "repair": "to_repair",
            "replace": "replaced",
        }

        # Always_replace product_ids → forcer to_scrap
        always_replace_product_ids = set()
        if dossier.lot_id and dossier.lot_id.motor_model_id:
            company = dossier.company_id or self.env.company
            bom_map = self.env["engine.bom"]._bom_find(
                dossier.lot_id.motor_model_id, company_id=company.id,
            )
            bom = bom_map.get(dossier.lot_id.motor_model_id) if isinstance(bom_map, dict) else False
            if bom:
                try:
                    always_replace_product_ids = set(
                        bom._get_replaceable_lines().mapped("product_id.id")
                    )
                except Exception:  # noqa: BLE001
                    pass

        Lot = self.env["stock.lot"]
        # Update repair_state des lots existants (créés à l'unbuild)
        for product_id, verdicts in by_product.items():
            consolidated = _worst_verdict(verdicts)
            if product_id in always_replace_product_ids:
                target_state = "to_scrap"
            else:
                target_state = verdict_to_state.get(consolidated)
            if not target_state:
                continue
            lots = Lot.search([
                ("engine_dossier_id", "=", dossier.id),
                ("product_id", "=", product_id),
            ])
            if lots:
                lots.write({"repair_state": target_state})
                # v19.0.38.170.0 — traçabilité verdict par pièce : on fige
                # un snapshot d'audit (mesures/tolérances/override/session)
                # sur chaque lot. Défensif : ne JAMAIS bloquer la validation
                # CQ sur une erreur de sérialisation/build du snapshot.
                try:
                    self._engine_write_verdict_snapshot(
                        lots,
                        consolidated,
                        target_state,
                        lines_by_product.get(
                            product_id, self.env["engine.control.line"]
                        ),
                    )
                except Exception:  # noqa: BLE001
                    import logging
                    logging.getLogger(__name__).exception(
                        "v38.170: échec snapshot verdict pour produit %s "
                        "(session %s)", product_id, self.display_name,
                    )

    def _engine_write_verdict_snapshot(self, lots, verdict, repair_state, lines):
        """v19.0.38.170.0 — Construit et APPEND une entrée de snapshot
        d'audit du verdict sur chaque lot de `lots`, à partir des lignes CQ
        `lines` (et de leurs mesures) qui ont contribué au verdict consolidé
        de ce produit.

        Snapshot FIGÉ (copie des mesures/tolérances au moment T) — c'est un
        audit historique, pas un related live. APPEND (cf
        stock.lot._engine_append_verdict_snapshot) pour conserver l'historique
        valo → rectif → final.
        """
        if not lots:
            return
        # Ligne représentative pour le lien d'audit : celle qui porte le pire
        # verdict (la plus aggravante), à défaut la première ligne réelle.
        repr_line = self.env["engine.control.line"]
        for line in lines:
            if line.verdict == verdict:
                repr_line = line
                break
        if not repr_line and lines:
            repr_line = lines[:1]

        measures_payload = self._engine_build_measures_payload(lines)
        override_line = lines.filtered(lambda l: l.is_manual_override)[:1]
        entry = {
            "control_session_id": self.id,
            "control_session_name": self.name or "",
            "control_type": self.control_type_id.code or "",
            "control_type_label": self.control_type_id.name or "",
            "verdict": verdict,
            "repair_state": repair_state,
            "is_manual_override": bool(override_line),
            "override_reason": (
                override_line.manual_verdict_reason or False
            ) if override_line else False,
            "measures": measures_payload,
            "date": fields.Datetime.to_string(
                self.validation_date or fields.Datetime.now()
            ),
            "user_id": self.env.user.id,
            "user": self.env.user.name or "",
        }
        lots._engine_append_verdict_snapshot(
            entry, control_line=repr_line or None,
        )

    @staticmethod
    def _engine_build_measures_payload(lines):
        """Sérialise les mesures des lignes CQ en liste figée pour le
        snapshot. Une position par mesure réellement saisie (verdict !=
        none). Utilise les snapshots de tolérance figés à la création de la
        session (engine.control.measure.snapshot_tolerance_*)."""
        payload = []
        for line in lines:
            input_type = line.input_type
            for m in line.measure_ids:
                if not m.measure_verdict or m.measure_verdict == "none":
                    continue
                value = None
                if input_type == "measure":
                    value = m.value_measure
                elif input_type == "selection":
                    value = m.value_option_id.name if m.value_option_id else None
                elif input_type == "boolean":
                    value = bool(m.value_boolean) if m.is_set else None
                elif input_type == "text":
                    value = m.value_text or None
                keep_min = m.snapshot_tolerance_keep_min
                keep_max = m.snapshot_tolerance_keep_max
                in_tol = None
                if input_type == "measure" and value is not None and (
                    keep_min or keep_max
                ):
                    in_tol = bool(keep_min <= value <= keep_max)
                elif m.measure_verdict == "keep":
                    in_tol = True
                elif m.measure_verdict in ("repair", "replace"):
                    in_tol = False
                payload.append({
                    "name": (
                        line.name or line.product_id.display_name or ""
                    ),
                    "position": m.position_label or m.position or "",
                    "value": value,
                    "min": keep_min if (keep_min or keep_max) else None,
                    "max": keep_max if (keep_min or keep_max) else None,
                    "unit": m.snapshot_tolerance_unit or line.unit or "",
                    "in_tolerance": in_tol,
                    "verdict": m.measure_verdict,
                })
        return payload

    def _dispatch_repair_verdicts_to_workorders(self):
        """LEGACY (ère mrp, plus appelé en nominal) — dispatch des lots
        verdict=repair après validation du CQ Valorisation.

        ⚠ CHEMIN RÉEL EN PRODUCTION : depuis le drop de mrp, le dispatch
        passe par engine.refurbish.order._engine_dispatch_repair_verdicts,
        qui pose les lots `repair_state='to_repair'` dans les
        `repair_lot_ids` des opérations rectif `engine.refurbish.operation`
        (et, pour les culasses B1/B2, dans la rectif des sous-OF
        `engine.refurbish.order` enfants). action_validate aiguille vers ce
        chemin dès que la session porte un `engine_refurbish_order_id`.
        Cette méthode-ci n'est conservée QUE comme fallback historique pour
        d'éventuelles sessions encore rattachées à une `mrp.production`
        (carrier mrp legacy) — il n'en existe normalement plus.

        Principe (identique dans les deux chemins) : pour chaque lot du
        dossier dont `repair_state='to_repair'` (posé juste avant par
        `_create_serial_lots_for_diag_parts`), on remonte la cascade BOM
        pour identifier le kit ancêtre (Bloc / Culasse B1 / Culasse B2 /
        Vilo) via `_build_leaf_to_kit_index`, puis on dispatche le lot vers
        l'opération rectif du sous-ensemble correspondant.

        Auto-cancel : les opérations rectif sans aucun lot à rectifier sont
        annulées après dispatch ; les survivantes passent à `ready`.

        Idempotent : `repair_lot_ids = [(4, lot_id)]` n'ajoute pas de
        doublon. Restreint aux flux MATCHING / GARANTIE (cf
        `_create_serial_lots_for_diag_parts`).
        """
        self.ensure_one()
        dossier = self.dossier_id
        # v19.0.37.33.0 : étendu à GARANTIE (même carrier + WO Rectif que
        # MATCHING). Sans ça, repair_lot_ids restait vide en GARANTIE →
        # button_start WO Rectif raise « Aucune pièce à rectifier ».
        if not dossier or dossier.type_OF not in ("MATCHING", "GARANTIE"):
            return
        # v19.0.38.256.0 — fallback = carrier (pas le dernier sous-OF, id desc).
        production = self.production_id or dossier._engine_carrier_ofs()[:1]
        if not production:
            return

        # v19.0.37.3.0 (Inc 2/10 refonte) — matching via les champs computed WO
        # is_rectif_workorder / engine_rectif_subassembly, qui lisent désormais
        # operation_id EN PRIORITÉ (charnière _compute_engine_rectif_from_step),
        # fallback step. Re-câblage devis-au-verdict sur operation_type acquis
        # transitivement (plus de référence directe à un step/op figé ici).
        rectif_wos = production.operation_ids.filtered(
            lambda w: w.is_rectif_workorder and w.subassembly
        )
        if not rectif_wos:
            return

        # v19.0.37.0.10 (design kits NORMAL) — dispatch PAR KIT PRÉCIS.
        # Avec les kits Culasse B1/B2 / Bloc en BOM NORMAL, chaque feuille interne
        # (Culasse Banc 1 = 1070, Banc 2 = 1071, Bloc = 1075, …) est mappée à SON
        # produit kit (386 / 387 / 954) via _build_leaf_to_kit_index, puis le kit →
        # SON WO via _engine_kit_product_by_wo (role rectif_culasse_b1/_b2/_bloc →
        # code BOM kit). Distingue donc Banc 1 ↔ Banc 2 (fini le muddle 60/0 où
        # tous les lots culasse tombaient sur le 1er WO culasse).
        # Le Vilo reste géré par mode (BOM-VILEBREQUIN phantom, pas de Banc) :
        # fallback _MODE_TO_SUBASSEMBLY sur le 1er WO du subassembly.
        orchestrator = self.env["engine.process.orchestrator"]
        kit_to_wo = orchestrator._engine_kit_product_by_wo(rectif_wos)

        _MODE_TO_SUBASSEMBLY = {
            "bloc": "bloc",
            "culasse": "culasse",
            "vilebrequin": "vilo",
        }
        workorders_by_subassembly = {}
        for wo in rectif_wos:
            sub = wo.subassembly
            workorders_by_subassembly.setdefault(sub, []).append(wo)

        bom = self.bom_id or (production._engine_root_motor_bom() if production else False)
        if not bom:
            return
        try:
            leaf_to_kit = bom._build_leaf_to_kit_index()
        except Exception:  # noqa: BLE001
            import logging
            logging.getLogger(__name__).exception(
                "v19.0.37.0.10 : _build_leaf_to_kit_index échoué pour "
                "BOM %s — skip dispatch.", bom.display_name,
            )
            leaf_to_kit = {}

        Lot = self.env["stock.lot"]
        Product = self.env["product.product"]
        lots_to_dispatch = Lot.search([
            ("engine_dossier_id", "=", dossier.id),
            ("repair_state", "=", "to_repair"),
        ])
        dispatched = 0
        for lot in lots_to_dispatch:
            # 1. Dispatch par KIT précis (culasse B1/B2, bloc).
            kit_pid = leaf_to_kit.get(lot.product_id.id)
            target_wo = kit_to_wo.get(kit_pid) if kit_pid else False
            if target_wo:
                target_wo.write({"repair_lot_ids": [(4, lot.id)]})
                dispatched += 1
                continue
            # 2. Fallback par MODE (vilo / feuille non mappée au kit).
            ancestor_mode = False
            if kit_pid:
                ancestor_mode = Product.browse(kit_pid).product_tmpl_id.engine_rectif_mode
            if not ancestor_mode:
                continue
            target_sub = _MODE_TO_SUBASSEMBLY.get(ancestor_mode)
            wos = workorders_by_subassembly.get(target_sub) if target_sub else False
            if not wos:
                continue
            wos[0].write({"repair_lot_ids": [(4, lot.id)]})
            dispatched += 1

        if dispatched:
            production.message_post(body=_(
                "CQ Valorisation validé : %(n)s pièce(s) verdict=repair "
                "dispatchée(s) dans les WO Rectif.",
                n=dispatched,
            ), subtype_xmlid="mail.mt_note")

        # Auto-cancel des WO Rectif vides (kit dont aucune pièce
        # n'a verdict=repair).
        rectif_wos.action_cancel_if_kit_empty()

    def action_delete_preview(self):
        self.ensure_one()
        if not self.is_preview:
            raise UserError(_("Cette action est reservee aux apercus."))
        tpl_id = self.template_id.id
        self.unlink()
        return {
            "type": "ir.actions.act_window",
            "res_model": "engine.control.template",
            "res_id": tpl_id,
            "view_mode": "form",
            "target": "current",
        }

    @api.constrains("is_preview", "dossier_id", "motor_lot_id")
    def _check_session_required_fields(self):
        for s in self:
            if s.is_preview:
                continue
            if not s.dossier_id:
                raise ValidationError(_("Le dossier est requis."))
            if not s.motor_lot_id:
                raise ValidationError(_("Le lot moteur est requis."))

    def action_cancel(self):
        for s in self:
            s.state = "cancelled"

    def get_bom_qty_by_product(self):
        """v29.0.18 : Retourne {"by_product": {pid: qty_total},
        "by_bom_line": {bom_line_id: qty}} en explodant la BOM phantom.
        Après refonte phantom (v28.0.24), la BOM ROOT ne contient que
        les sub-BOMs (Culasse B1/B2, Bloc, Vilo, IMS, Distribution) —
        les pièces feuilles (Soupape, Vis culasse…) ne sont visibles
        qu'après explode récursif.

        - by_product : qty cumulée toutes sub-BOMs (ex : Soupape ADM = 12 :
          6 sous Culasse B1 + 6 sous Culasse B2)
        - by_bom_line : qty de la bom_line individuelle (ex : bom_line 912
          "Soupape ADM" sous BOM-CULASSE-B1 = 6, bom_line 938 idem sous
          BOM-CULASSE-B2 = 6). Permet au widget de distinguer B1 et B2.

        Consommée par le widget OWL pour afficher le badge ×N à côté de
        chaque produit dans la cellule PRODUIT BOM, prioritairement via
        bom_line_id du PG.
        """
        self.ensure_one()
        bom = self.bom_id or self.template_id.bom_id
        by_product = {}
        by_bom_line = {}
        if not bom:
            return {"by_product": by_product, "by_bom_line": by_bom_line}
        # v19.0.38.173.0 (Augustin 2026-06-09) — FIX qté × N sur le CQ : on
        # n'utilisait que `bom.explode()`, drop-in mrp qui ne descend QUE les
        # sous-BOM PHANTOM. Les pièces feuilles logées sous une sous-BOM NORMALE
        # (Culasse B1/B2, Bloc) n'étaient donc jamais explodées → qté absente du
        # map → le widget tombait sur le fallback × 1 (cf
        # [[feedback_odoo19_nested_normal_bom_descent]]). On descend désormais
        # NORMAL **et** phantom, en cumulant la qté (ex. Rondelle soupape ADM =
        # 6 sous B1 + 6 sous B2 = 12 ; Demi-lune = 48).
        Bom = self.env["engine.bom"]
        company_id = bom.company_id.id if bom.company_id else self.env.company.id

        def _walk(b, qty, seen):
            if b.id in seen:
                return
            seen = seen | {b.id}
            factor = qty / (b.product_qty or 1.0)
            for line in b.bom_line_ids:
                leaf = line.product_id
                if not leaf or line.optional:
                    continue
                line_qty = (line.product_qty or 0.0) * factor
                child = Bom._engine_bom_find(leaf, company_id=company_id)
                if child and child.bom_line_ids:
                    _walk(child, line_qty, seen)
                else:
                    by_product[leaf.id] = (by_product.get(leaf.id) or 0) + line_qty
                    by_bom_line[line.id] = (by_bom_line.get(line.id) or 0) + line_qty

        _walk(bom, 1.0, set())
        return {"by_product": by_product, "by_bom_line": by_bom_line}

    def sync_measures_with_template(self):
        """v3.23-q45 : sync les session lines + measures avec la config
        courante du template.

        Pour chaque template_line :
        - Compte les pièces attendues : si pg.positions_are_separate_parts
          et bom_qty > 1, attend bom_qty session lines (1 par piece_index).
          Sinon 1 seule.
        - Crée les session lines manquantes (clones avec piece_index).
        - Pour chaque session line, crée les measures manquantes pour
          matcher sub.positions_count_fixed (= mesures internes par pièce).

        Idempotent : skip si déjà à jour. Drop les session lines en
        surplus si la config a diminué (préserve les saisies en priorité).
        Skip si état validated / cancelled (figés).
        """
        self.ensure_one()
        if self.state in ("validated", "cancelled"):
            return {"nb_created": 0, "nb_lines_created": 0}
        Line = self.env["engine.control.line"]
        Measure = self.env["engine.control.measure"]
        nb_created = 0
        nb_lines_created = 0
        # Group existing session lines by template_line_id
        by_tl = {}
        for ln in self.line_ids:
            if ln.is_catchall or not ln.template_line_id:
                continue
            by_tl.setdefault(ln.template_line_id.id, []).append(ln)
        # For each template line involved
        for tl_id, lines in by_tl.items():
            tl = self.env["engine.control.template.line"].browse(tl_id)
            pg = tl.subsection_id.product_group_id
            sub = tl.subsection_id
            # Pieces attendues
            target_pieces = 1
            if pg.positions_are_separate_parts and self.bom_id:
                bl = self.env["engine.bom.line"].search([
                    ("bom_id", "=", self.bom_id.id),
                    ("product_id", "=", pg.product_id.id),
                ], limit=1)
                if bl:
                    target_pieces = max(1, int(bl.product_qty or 1))
            current = len(lines)
            # Crée lines manquantes (clones avec piece_index 1..N)
            if current < target_pieces:
                tmpl = sorted(lines, key=lambda l: (l.piece_index, l.id))[0]
                # piece_index utilisés
                used = set(l.piece_index for l in lines)
                next_idx = current + 1
                while current < target_pieces:
                    while next_idx in used:
                        next_idx += 1
                    new_line = tmpl.copy({
                        "piece_index": next_idx,
                        "sequence": tmpl.sequence + next_idx,
                        "verdict": False,
                    })
                    new_line.measure_ids.unlink()
                    used.add(next_idx)
                    nb_lines_created += 1
                    current += 1
                    # Add to lines list pour cycle measure
                    lines.append(new_line)
            # Pour chaque line, assure les measures
            # v19.0.38.185.0 : nb de positions PAR LIGNE (override ligne ou
            # fallback sous-tableau).
            pos_count = tl._effective_position_count()
            label_tpl = sub.position_label_template or "Pos {n}"
            for line in lines:
                existing_m = line.measure_ids
                if len(existing_m) >= pos_count:
                    continue
                next_pos = (max(existing_m.mapped("position") or [0]) + 1
                            if existing_m else 1)
                for p in range(next_pos, pos_count + 1):
                    try:
                        label = label_tpl.format(n=p)
                    except (KeyError, IndexError):
                        label = "Pos %s" % p
                    Measure.create({
                        "line_id": line.id,
                        "position": p,
                        "position_label": label,
                        "snapshot_tolerance_keep_min": tl.tolerance_keep_min,
                        "snapshot_tolerance_keep_max": tl.tolerance_keep_max,
                        "snapshot_tolerance_repair_min": tl.tolerance_repair_min,
                        "snapshot_tolerance_repair_max": tl.tolerance_repair_max,
                        "snapshot_tolerance_nominal": tl.tolerance_nominal,
                        "snapshot_tolerance_unit": tl.tolerance_unit or tl.unit or "",
                    })
                    nb_created += 1
        return {"nb_created": nb_created, "nb_lines_created": nb_lines_created}

    def action_reset_to_draft(self):
        # v3.23-q13 : drop message_post (mail.thread dropé sur ce modèle).
        for s in self:
            s.state = "draft"
            s.validator_id = False
            s.validation_date = False

    # ------------------------------------------------------------------
    # v38.137 — Modèle de rendu PDF « façon widget de saisie ».
    # Reproduit la présentation du widget OWL EngineControlSessionStructure
    # (cf static/src/components/engine_control_session_structure) : 1 ligne
    # par CRITÈRE (template_line), la cellule SAISIE contenant N sous-cellules
    # côte à côte (1 par PIÈCE si « Contrôle par pièce », sinon 1 par POSITION
    # de mesure). Élimine les lignes redondantes (ex. une bielle répétée par
    # pièce) en regroupant exactement comme à l'écran de saisie.
    # ------------------------------------------------------------------
    _REPORT_VERDICT_PRIO = {"none": 0, "keep": 1, "repair": 2, "replace": 3}

    def _report_worst_verdict(self, verdicts):
        best = "none"
        for v in verdicts:
            if self._REPORT_VERDICT_PRIO.get(v or "none", 0) > self._REPORT_VERDICT_PRIO.get(best, 0):
                best = v or "none"
        return best

    def _report_piece_label(self, pg, line, index):
        name = ""
        if pg and pg.product_id:
            name = pg.product_id.display_name or ""
        if not name and line.product_id:
            name = line.product_id.display_name or ""
        name = re.sub(r"^\[[^\]]+\]\s*", "", name or "").strip() or "Pièce"
        return "%s %s" % (name, index)

    def _report_cell(self, line, measure, label=None):
        m = measure[:1] if measure else measure
        cell = {"label": label, "kind": line.input_type, "value": "", "unit": "",
                "norm": "", "verdict": "none", "bool_state": None}
        if not m:
            cell["value"] = "—"
            return cell
        cell["verdict"] = m.measure_verdict or "none"
        t = line.input_type
        if t == "measure":
            cell["value"] = "%g" % m.value_measure
            cell["unit"] = m.snapshot_tolerance_unit or line.unit or ""
            if m.snapshot_tolerance_keep_min or m.snapshot_tolerance_keep_max:
                cell["norm"] = "%g–%g" % (m.snapshot_tolerance_keep_min, m.snapshot_tolerance_keep_max)
            elif m.snapshot_tolerance_nominal:
                cell["norm"] = "nom. %g" % m.snapshot_tolerance_nominal
        elif t == "selection":
            cell["value"] = (m.value_option_id.name or "—") if m.value_option_id else "—"
        elif t == "boolean":
            cell["bool_state"] = bool(m.value_boolean) if m.is_set else None
        elif t == "text":
            cell["value"] = m.value_text or "—"
        elif t == "photo":
            cell["value"] = "%d photo(s)" % len(m.photo_ids)
        return cell

    def _report_render_model(self):
        """Structure de rendu PDF mimant le widget de saisie. Voir docstring
        ci-dessus. Retourne un dict consommé par reports/engine_cq_reports.xml."""
        self.ensure_one()
        real = self.line_ids.filtered(lambda l: not l.display_type and not l.is_catchall)
        out_sections = []
        for sec in real.mapped("section_id").sorted("sequence"):
            sec_lines = real.filtered(lambda l: l.section_id == sec)
            # Regroupement par product_group (fallback subsection si absent)
            groups, order = {}, []
            for line in sec_lines:
                pg = line.product_group_id
                key = ("pg", pg.id) if pg else ("sub", line.subsection_id.id)
                if key not in groups:
                    groups[key] = {"pg": pg, "lines": line}
                    order.append(key)
                else:
                    groups[key]["lines"] |= line
            sec_groups = []
            for key in order:
                pg = groups[key]["pg"]
                glines = groups[key]["lines"]
                if pg and pg.product_id:
                    product = pg.product_id.display_name
                elif glines[:1].product_id:
                    product = glines[:1].product_id.display_name
                else:
                    product = glines[:1].subsection_id.name or ""
                # « Contrôle par pièce » : positions_are_separate_parts du PG
                # si connu, sinon déduit (un critère présent sur >1 ligne).
                # Détermine le verdict : UNIFIÉ par produit (non séparé) vs
                # PAR PIÈCE (séparé) — exactement comme le widget de saisie.
                if pg and "positions_are_separate_parts" in pg._fields:
                    separate = bool(pg.positions_are_separate_parts)
                else:
                    separate = False
                # Critères = template_line (fallback nom + subsection)
                crit, corder = {}, []
                slines = glines.sorted(
                    lambda l: (l.subsection_id.sequence, l.sequence, l.piece_index or 1))
                for line in slines:
                    ckey = ("tl", line.template_line_id.id) if line.template_line_id \
                        else ("n", line.subsection_id.id, line.name)
                    if ckey not in crit:
                        crit[ckey] = self.env["engine.control.line"]
                        corder.append(ckey)
                    crit[ckey] |= line
                if not pg:
                    separate = any(len(crit[c]) > 1 for c in crit)
                grows = []
                for ckey in corder:
                    clines = crit[ckey].sorted(lambda l: l.piece_index or 1)
                    repr_line = clines[:1]
                    cells = []
                    if separate:
                        for line in clines:
                            cells.append(self._report_cell(
                                line, line.measure_ids[:1],
                                label=self._report_piece_label(pg, line, line.piece_index or 1)))
                    else:
                        ms = repr_line.measure_ids
                        if len(ms) > 1:
                            for m in ms:
                                cells.append(self._report_cell(
                                    repr_line, m, label=m.position_label or ("Pos %s" % m.position)))
                        else:
                            cells.append(self._report_cell(repr_line, ms[:1], label=None))
                    grows.append({
                        "control": repr_line.name,
                        "input_type": repr_line.input_type,
                        "cells": cells,
                    })
                # Verdict du GROUPE (porté en rowspan dans le PDF) :
                if separate:
                    # 1 verdict par pièce = pire-cas des verdicts de ligne +
                    # measure_verdict de cette pièce (cf widget pieceVerdicts).
                    pvmap = {}
                    for line in glines:
                        pi = line.piece_index or 1
                        pvmap.setdefault(pi, [])
                        if line.verdict and line.verdict != "none":
                            pvmap[pi].append(line.verdict)
                        for m in line.measure_ids:
                            if m.measure_verdict and m.measure_verdict != "none":
                                pvmap[pi].append(m.measure_verdict)
                    piece_verdicts = [
                        {"idx": pi, "verdict": self._report_worst_verdict(pvmap[pi])}
                        for pi in sorted(pvmap)
                    ]
                    group_verdict = None
                else:
                    # 1 verdict consolidé pour tout le produit (pire-cas).
                    piece_verdicts = None
                    group_verdict = self._report_worst_verdict(glines.mapped("verdict"))
                sec_groups.append({
                    "product": product,
                    "qty": len(set(glines.mapped("piece_index"))) if separate else 0,
                    "separate": separate,
                    "rows": grows,
                    "verdict": group_verdict,
                    "piece_verdicts": piece_verdicts,
                })
            out_sections.append({
                "name": sec.name,
                "level": getattr(sec, "level", 1) or 1,
                "products": len(order),
                "groups": sec_groups,
            })
        cat = self.line_ids.filtered(lambda l: not l.display_type and l.is_catchall)
        catchall = None
        if cat:
            catchall = {
                "total": len(cat),
                "keep": len(cat.filtered(lambda l: l.verdict == "keep")),
                "repair": len(cat.filtered(lambda l: l.verdict == "repair")),
                "replace": len(cat.filtered(lambda l: l.verdict == "replace")),
            }
        return {
            "verdict_on_lines": self.control_type_verdict_on_lines,
            "sections": out_sections,
            "catchall": catchall,
            "counts": {
                "total": len(real),
                "keep": len(real.filtered(lambda l: l.verdict == "keep")),
                "repair": len(real.filtered(lambda l: l.verdict == "repair")),
                "replace": len(real.filtered(lambda l: l.verdict == "replace")),
            },
        }


class EngineControlLine(models.Model):
    """Ligne de contrôle exécutée (v3.23 — refactor sans category/tolerance).

    Liée à un template.line (sauf catch-all auto où template_line_id et
    subsection_id sont null). input_type capturé au create depuis subsection
    (ou 'selection' pour catch-all auto).
    """

    _name = "engine.control.line"
    _description = "Engine Control — Line"
    _order = "session_id, sequence, id"

    session_id = fields.Many2one(
        "engine.control.session",
        required=True,
        ondelete="cascade",
        index=True,
    )
    company_id = fields.Many2one(
        "res.company",
        related="session_id.company_id",
        store=True,
        index=True,
    )
    template_line_id = fields.Many2one(
        "engine.control.template.line",
        ondelete="restrict",
    )
    sequence = fields.Integer(default=10)
    # v3.23-q45 : index 1..N pour distinguer les copies d'une même template
    # line quand le PG porte "Contrôle par pièce" (= bom_qty > 1 et chaque
    # pièce a son propre verdict). Ex: 6 pistons → 6 session lines avec
    # piece_index 1..6 pour 1 seule template line. Default 1 (cas normal).
    piece_index = fields.Integer(
        default=1,
        string="Index de pièce",
        help="En mode pièces séparées, numérote 1..N chaque pièce physique "
             "(ex. 6 pistons = 6 lignes) pour leur donner un verdict propre.",
    )

    # v3.23 : related store via template_line_id.subsection_id, fallback null
    # pour les lignes catch-all auto.
    subsection_id = fields.Many2one(
        "engine.control.template.subsection",
        related="template_line_id.subsection_id",
        store=True,
        index=True,
    )
    # v3.23-p : product_group remontée via subsection (4 niveaux).
    product_group_id = fields.Many2one(
        "engine.control.template.product_group",
        related="subsection_id.product_group_id",
        store=True,
        index=True,
    )
    section_id = fields.Many2one(
        "engine.control.template.section",
        related="subsection_id.section_id",
        store=True,
        index=True,
    )
    # v29.0.11 (2026-05-19) — Pour les lignes catch-all (sans subsection_id),
    # ce champ stocke la section logique de regroupement. Permet au widget
    # de session d'afficher les pièces catch-all DANS leur section au lieu
    # de les regrouper en bas. Posé par _create_session_lines_from_template
    # quand la ligne catch-all est générée pour une section donnée.
    catchall_section_id = fields.Many2one(
        "engine.control.template.section",
        string="Section catchall",
        index=True,
        help="Section sous laquelle afficher les pièces fourre-tout, au lieu "
             "de les regrouper en bas de la session.",
    )
    # v3.23-p : snapshot du type rectif à la création (depuis product_group
    # parent ou catch-all). Permet l'agrégation SO line par type sans devoir
    # traverser la chaîne product_group à la validation.
    # v3.24-n (2026-05-15) : rename rectif_operation_id (M2o
    # engine.workorder.operation dropé) → rectif_control_type_id (M2o
    # engine.control.type, code rectif_bloc/rectif_culasse/rectif_vilebrequin).
    rectif_control_type_id = fields.Many2one(
        "engine.control.type",
        string="Type rectif (snapshot)",
        domain="[('code', 'in', ['rectif_bloc', 'rectif_culasse', 'rectif_vilebrequin'])]",
        readonly=True,
        copy=False,
    )
    is_catchall = fields.Boolean(
        default=False,
        help="Ligne créée automatiquement par le fourre-tout pour une pièce "
             "BOM non couverte par le modèle (sans ligne ni sous-tableau "
             "parent).",
    )
    # v3.23-h : pattern display_type (cf sale.order.line) pour rendu nested
    # dans la liste session sans custom widget. Lignes 'line_section' et
    # 'line_subsection' sont des headers visuels insérés à la création.
    display_type = fields.Selection(
        selection=[
            ("line_section", "Section (tableau)"),
            ("line_subsection", "Sous-tableau"),
        ],
        default=False,
        help="Marque la ligne comme simple titre visuel (section ou "
             "sous-tableau) : ni mesure ni verdict.",
    )

    name = fields.Char(required=True)
    input_type = fields.Selection(
        selection=[
            ("measure", "Mesure de cote (mm/Nm/mbar...)"),
            ("selection", "keep / repair / replace"),
            ("boolean", "Vérification OK/NOK (GO/NO GO)"),
            ("text", "Commentaire libre"),
            ("photo", "Photo (pièce jointe)"),
        ],
        string="Méthode de contrôle",
        help="Type de saisie de la ligne, figé à l'ouverture de la session "
             "(keep/repair/replace par défaut pour les lignes fourre-tout).",
    )
    unit = fields.Char()
    # v3.24-t (2026-05-15) : remplace `required` Boolean par `required_min`
    # Integer snapshoté depuis template_line.required_min à la création.
    #   - 0 = aucune saisie requise (la ligne peut rester vide).
    #   - 1..N = au moins N positions doivent avoir une valeur pour que la
    #     ligne soit considérée complète (is_complete = True).
    required_min = fields.Integer(
        default=0,
        string="Min positions requises",
        help="Positions à renseigner pour que la ligne soit complète, figé à "
             "l'ouverture de la session. 0 = ligne facultative.",
    )
    # Back-compat lecture seule : True si required_min > 0. Permet aux
    # éventuelles vues / rapports legacy qui lisent `required` de continuer
    # à fonctionner sans modification (filtre, badge, etc.).
    required = fields.Boolean(
        compute="_compute_required_from_min",
        store=False,
        string="Requis (legacy)",
    )

    @api.depends("required_min")
    def _compute_required_from_min(self):
        for line in self:
            line.required = bool(line.required_min and line.required_min > 0)

    bom_line_id = fields.Many2one("engine.bom.line")
    product_id = fields.Many2one("product.product")
    # v19.0.38.116.0 — Prix d'achat (coût) de la pièce, pour la liste
    # "Pièces achetées" de la valorisation moteur (dossier). Une pièce
    # remplacée (verdict=replace) est rachetée neuve par CHECK ENGINE →
    # valorisée à son coût catalogue. Non stocké (lecture seule / affichage).
    product_standard_price = fields.Float(
        related="product_id.standard_price",
        string="Prix d'achat",
        digits="Product Price",
        readonly=True,
    )
    lot_id = fields.Many2one("stock.lot")
    move_line_id = fields.Many2one("stock.move.line")

    measure_ids = fields.One2many(
        "engine.control.measure",
        "line_id",
        string="Mesures par position",
    )
    line_verdict_auto = fields.Selection(
        selection=VERDICT_SELECTION,
        compute="_compute_line_verdict",
        store=True,
        default="none",
    )
    is_complete = fields.Boolean(compute="_compute_line_verdict", store=True)

    verdict = fields.Selection(
        selection=VERDICT_SELECTION,
        compute="_compute_verdict",
        store=True,
        readonly=False,
        string="Verdict",
    )
    is_manual_override = fields.Boolean(
        compute="_compute_is_manual_override",
        store=True,
        readonly=True,
        copy=False,
    )
    # v19.0.31.0.56 — Flag stocké explicite : True ssi l'opérateur a posé un
    # verdict manuellement via un clic sur les pills (vs le compute auto qui
    # suit line_verdict_auto). Sans ce flag, _compute_verdict ne pouvait pas
    # distinguer "verdict écrit par compute précédent" de "verdict overridé
    # par opérateur" → bug : un verdict posé par le compute sur une ancienne
    # valeur de line_verdict_auto restait sticky même après changement de la
    # mesure. Posé à True par l'override write quand `verdict` est écrit hors
    # context système ; reset à False par action_reset_verdict_auto.
    verdict_manual_set = fields.Boolean(
        default=False,
        copy=False,
        index=True,
        help=(
            "Indique que l'opérateur a forcé le verdict à la main. Tant "
            "qu'il est faux, le verdict suit automatiquement les mesures."
        ),
    )
    manual_verdict_reason = fields.Char(string="Justification override")

    first_measure_id = fields.Many2one(
        "engine.control.measure",
        compute="_compute_first_measure",
    )
    first_value_measure = fields.Float(
        related="first_measure_id.value_measure",
        readonly=False, string="Cote", digits=(12, 4),
    )
    first_value_boolean = fields.Boolean(
        related="first_measure_id.value_boolean",
        readonly=False, string="OK",
    )
    first_value_text = fields.Char(
        related="first_measure_id.value_text",
        readonly=False, string="Commentaire",
    )
    first_photo_ids = fields.Many2many(
        related="first_measure_id.photo_ids",
        readonly=False, string="Photos",
    )
    measure_count_display = fields.Char(compute="_compute_measure_count_display")

    @api.depends("measure_ids")
    def _compute_first_measure(self):
        for line in self:
            line.first_measure_id = line.measure_ids[:1]

    @api.depends("measure_ids", "measure_ids.measure_verdict")
    def _compute_measure_count_display(self):
        for line in self:
            total = len(line.measure_ids)
            if total <= 1:
                line.measure_count_display = ""
                continue
            saisies = sum(
                1 for m in line.measure_ids
                if m.measure_verdict and m.measure_verdict != "none"
            )
            line.measure_count_display = f"{saisies}/{total} saisies"

    @api.depends(
        "measure_ids", "measure_ids.measure_verdict",
        "measure_ids.value_measure",
        "measure_ids.value_option_id", "measure_ids.value_boolean",
        "measure_ids.value_text",
        "required_min",
    )
    def _compute_line_verdict(self):
        """v3.24-t (2026-05-15) — is_complete piloté par required_min Integer.

        Logique :
          - required_min = 0 → is_complete = True d'office (ligne optionnelle).
          - required_min = N > 0 → is_complete = True si au moins N positions
            saisies (count(measures avec valeur) >= required_min).
        """
        for line in self:
            if not line.measure_ids:
                line.line_verdict_auto = "none"
                # required_min=0 → ligne optionnelle, considérée complète même
                # sans aucune saisie. Sinon il faut N saisies → False ici.
                line.is_complete = (line.required_min or 0) <= 0
                continue

            def has_value(m):
                t = line.input_type
                if t == "measure":
                    return m.value_measure not in (False, None)
                if t == "selection":
                    return bool(m.value_option_id) or m.measure_verdict != "none"
                if t == "boolean":
                    # v28.0.14 : has_value uniquement si l'op a cliqué (is_set).
                    return bool(m.is_set)
                if t == "text":
                    return bool(m.value_text)
                if t == "photo":
                    return bool(m.photo_ids)
                return False
            req_min = line.required_min or 0
            if req_min <= 0:
                # Ligne optionnelle : toujours considérée complète.
                line.is_complete = True
            else:
                complete_count = sum(1 for m in line.measure_ids if has_value(m))
                # v19.0.38.102.0 — on ne peut pas saisir plus de positions qu'il
                # n'en existe : si required_min dépasse le nombre de mesures
                # réellement instanciées (donnée template incohérente, ex.
                # required_min=2 sur une ligne mono-position), la ligne serait à
                # JAMAIS incomplète → validation bloquée. On plafonne le seuil au
                # nombre de mesures. Universel (tous flux / tous contrôles).
                effective_req = min(req_min, len(line.measure_ids))
                line.is_complete = complete_count >= effective_req
            verdicts = line.measure_ids.mapped("measure_verdict") or ["none"]
            line.line_verdict_auto = _worst_verdict(verdicts)

    @api.depends("line_verdict_auto", "is_catchall", "verdict_manual_set")
    def _compute_verdict(self):
        """v19.0.31.0.56 — refonte : le verdict suit line_verdict_auto sauf
        si verdict_manual_set=True (override explicite posé par l'opérateur
        via un clic sur les pills). Catchall : verdict piloté à 100% par
        l'opérateur (le compute ne touche jamais).

        Bug antérieur : on comparait `current != line_verdict_auto` pour
        détecter un override, mais ça incluait les valeurs écrites par le
        compute lui-même sur une ancienne valeur de line_verdict_auto →
        verdict sticky même après changement de la mesure.
        """
        for line in self:
            if line.is_catchall:
                continue
            if line.verdict_manual_set:
                continue
            line.verdict = line.line_verdict_auto or "none"

    @api.depends("verdict", "line_verdict_auto", "is_catchall", "verdict_manual_set")
    def _compute_is_manual_override(self):
        """v19.0.31.0.56 — refonte : True ssi verdict_manual_set=True ET le
        verdict diffère effectivement de line_verdict_auto. Catchall :
        toujours False (pas de verdict auto à comparer).
        """
        for line in self:
            if line.is_catchall or not line.verdict or line.verdict == "none":
                line.is_manual_override = False
                continue
            line.is_manual_override = bool(
                line.verdict_manual_set
                and line.verdict != line.line_verdict_auto
            )

    def action_reset_verdict_auto(self):
        """v19.0.31.0.56 — reset_verdict_auto efface verdict_manual_set
        pour que le verdict suive line_verdict_auto au prochain compute.
        """
        for line in self:
            line.manual_verdict_reason = False
            line.verdict_manual_set = False
            line.verdict = line.line_verdict_auto

    def write(self, vals):
        """v19.0.31.0.56 — Override : si `verdict` est posé par un appel
        externe (ex: clic pill côté widget OWL via orm.write), poser
        automatiquement verdict_manual_set=True (ou False si verdict='none').

        Le compute interne `_compute_verdict` n'utilise pas write pour
        poser le field — il passe par le mécanisme Odoo natif des computed
        editable, qui ne déclenche PAS ce write override. Donc seul un
        write externe pose le flag.

        Bypass via context : `engine_control_skip_manual_flag=True` (pour
        les rares cas où on veut écrire `verdict` sans poser l'override —
        par exemple la migration data).
        """
        if (
            "verdict" in vals
            and "verdict_manual_set" not in vals
            and not self.env.context.get("engine_control_skip_manual_flag")
        ):
            new_verdict = vals["verdict"]
            # 'none' : reset = pas d'override manuel.
            vals["verdict_manual_set"] = bool(new_verdict and new_verdict != "none")
        return super().write(vals)

    def add_one_measure(self):
        """v3.23-q39 : ajouter une saisie supplémentaire à une ligne en mode
        séquentiel (PG.product avec qty BOM > 1, non-catchall, et
        positions_are_separate_parts décoché). Permet à l'opérateur de
        re-saisir la même ligne jusqu'à atteindre la quantité BOM.

        Retourne {ok, new_position, total, max} où :
        - new_position : la position de la measure créée
        - total : nombre de measures sur la ligne après création
        - max : qty BOM (limite supérieure)

        Raise UserError si :
        - line est catchall
        - PG.positions_are_separate_parts == True (mode parallèle, pas séquentiel)
        - count == max (toutes les saisies déjà créées)
        """
        self.ensure_one()
        if self.is_catchall:
            raise UserError(_(
                "Catchall : 1 verdict par lot, pas de saisies multiples."
            ))
        pg = self.product_group_id
        if not pg or not pg.product_id:
            raise UserError(_(
                "Ce contrôle n'est pas associé à un produit BOM."
            ))
        if pg.positions_are_separate_parts:
            raise UserError(_(
                "Mode 'Contrôle par pièce' actif : les N saisies sont déjà créées."
            ))
        bom_qty = 1
        if self.session_id.bom_id:
            bl = self.env["engine.bom.line"].search([
                ("bom_id", "=", self.session_id.bom_id.id),
                ("product_id", "=", pg.product_id.id),
            ], limit=1)
            if bl:
                bom_qty = int(bl.product_qty) or 1
        existing = self.measure_ids
        count = len(existing)
        if count >= bom_qty:
            raise UserError(_(
                "Limite atteinte : %(count)s saisies sur %(max)s pièces en BOM.",
                count=count, max=bom_qty,
            ))
        next_pos = (max(existing.mapped("position") or [0]) + 1) if existing else 1
        new_measure = self.env["engine.control.measure"].create({
            "line_id": self.id,
            "position": next_pos,
            "position_label": _("Pièce %s") % next_pos,
        })
        return {
            "ok": True,
            "new_position": next_pos,
            "new_measure_id": new_measure.id,
            "total": count + 1,
            "max": bom_qty,
        }

    # v28.0.21 (2026-05-17) — DROPPED constraint `_check_override_reason`.
    # Le constraint bloquait tout re-clic sur une case : dès que le verdict
    # consolidé change, `is_manual_override` devient True (verdict !=
    # line_verdict_auto), et le constraint exigeait une justification ->
    # ValidationError à chaque changement d'avis. UX bloquant.
    # La justification reste un champ libre optionnel ; le badge
    # is_manual_override reste comme indicateur lecture seule.


class EngineControlMeasure(models.Model):
    """Mesure unitaire pour une position d'une engine.control.line.

    v3.23 : snapshots tolérance figés à la création (audit historique).
    Si l'admin modifie après-coup les tolérances du template, les sessions
    passées restent figées sur leurs cotes de référence.
    """

    _name = "engine.control.measure"
    _description = "Engine Control — Measure"
    _order = "line_id, position, id"

    line_id = fields.Many2one(
        "engine.control.line",
        required=True,
        ondelete="cascade",
        index=True,
    )
    company_id = fields.Many2one(
        "res.company",
        related="line_id.company_id",
        store=True,
        index=True,
    )
    position = fields.Integer(default=1)
    position_label = fields.Char()

    value_measure = fields.Float(digits=(12, 4))
    value_option_id = fields.Many2one("engine.control.template.option")
    value_boolean = fields.Boolean(default=False)
    # v28.0.14 (2026-05-16) : flag pour distinguer "saisi NO-GO" de
    # "pas encore saisi". Boolean Odoo n'a pas de None natif (default=False).
    # Le widget OWL onMeasureBooleanPick set is_set=True au clic GO ou NO-GO.
    is_set = fields.Boolean(
        default=False,
        copy=False,
        help="Distingue une valeur réellement saisie d'une case vide, pour "
             "éviter un verdict « remplacer » par défaut tant que rien n'est "
             "renseigné.",
    )
    value_text = fields.Char()
    photo_ids = fields.Many2many(
        "ir.attachment",
        "engine_control_measure_photo_rel",
        "measure_id",
        "attachment_id",
        string="Photos",
    )
    # v3.24-a (2026-05-15) : compteur photos pour badge widget OWL session.
    photo_count = fields.Integer(
        compute="_compute_photo_count",
        store=False,
    )
    note = fields.Char()

    @api.depends("photo_ids")
    def _compute_photo_count(self):
        for m in self:
            m.photo_count = len(m.photo_ids)

    # ─── Snapshots tolérances (v3.23 — figés à la création) ────────────
    snapshot_tolerance_keep_min = fields.Float(digits=(12, 4))
    snapshot_tolerance_keep_max = fields.Float(digits=(12, 4))
    snapshot_tolerance_repair_min = fields.Float(digits=(12, 4))
    snapshot_tolerance_repair_max = fields.Float(digits=(12, 4))
    snapshot_tolerance_nominal = fields.Float(digits=(12, 4))
    snapshot_tolerance_unit = fields.Char()

    measure_verdict = fields.Selection(
        selection=VERDICT_SELECTION,
        compute="_compute_measure_verdict",
        store=True,
        default="none",
    )

    @api.depends(
        "value_measure", "value_option_id", "value_boolean", "value_text",
        "is_set", "photo_ids", "line_id.input_type",
        "snapshot_tolerance_keep_min", "snapshot_tolerance_keep_max",
        "snapshot_tolerance_repair_min", "snapshot_tolerance_repair_max",
    )
    def _compute_measure_verdict(self):
        for m in self:
            t = m.line_id.input_type
            if t == "measure":
                v = m.value_measure
                if v in (False, None):
                    m.measure_verdict = "none"
                    continue
                keep_min = m.snapshot_tolerance_keep_min
                keep_max = m.snapshot_tolerance_keep_max
                rep_min = m.snapshot_tolerance_repair_min
                rep_max = m.snapshot_tolerance_repair_max
                if not (keep_min or keep_max or rep_min or rep_max):
                    # Pas de tolérances : opérateur saisit, pas de verdict auto.
                    m.measure_verdict = "none"
                elif keep_min <= v <= keep_max:
                    m.measure_verdict = "keep"
                elif rep_min <= v <= rep_max:
                    m.measure_verdict = "repair"
                else:
                    m.measure_verdict = "replace"
            elif t == "selection":
                opt = m.value_option_id
                m.measure_verdict = opt.verdict_mapping if opt else "none"
            elif t == "boolean":
                # v28.0.14 (2026-05-16) : Boolean Odoo n'a pas de "non saisi"
                # (False par défaut). On regarde is_set pour distinguer
                # "saisi NO-GO" de "pas encore saisi".
                if m.is_set:
                    m.measure_verdict = "keep" if m.value_boolean else "replace"
                else:
                    m.measure_verdict = "none"
            elif t in ("text", "photo"):
                m.measure_verdict = "none"
            else:
                m.measure_verdict = "none"
